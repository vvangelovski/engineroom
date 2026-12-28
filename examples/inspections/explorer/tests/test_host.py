"""The adapter: what goes out, and what a message can't do."""

import json
from dataclasses import replace
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from workorders.access import revoke_grant
from workorders.models import (
    Asset,
    Inspection,
    MaintenanceRequest,
    Membership,
    Receipt,
    WorkOrder,
)
from workorders.tests.base import SENTINEL, leaking

from ..catalog import CATALOG
from ..host import Host
from .base import ExplorerCase

JOBS = [{"key": "jobs", "label": "Your jobs"}]


class HostTestCase(ExplorerCase, TestCase):
    def setUp(self):
        super().setUp()
        self.field = self.host(self.technician)

    def assertNothingSaved(self):
        self.assertEqual(Inspection.objects.count(), 0)
        self.assertEqual(MaintenanceRequest.objects.count(), 0)


class DiscoveryTests(HostTestCase):
    def discover(self, *args, **options):
        return self.ask(self.host(*args, **options), "discover")["resources"]

    def test_an_empty_queue(self):
        self.assertEqual(self.discover(self.technician), JOBS)
        answer = self.ask(self.field, "list", resource="jobs", page=1)
        self.assertEqual(answer["records"], [])
        self.assertEqual((answer["page"], answer["pages"]), (1, 1))
        # Enough to show an empty table.
        self.assertEqual(
            [field["label"] for field in answer["fields"]], ["Asset", "Due", "Status"]
        )

    def test_who_does_not_find_it(self):
        nobody = get_user_model().objects.create_user("nobody")
        left = self.person("lea", self.north, Membership.Role.TECHNICIAN)
        Membership.objects.filter(user=left).delete()
        off = self.person("otto", self.north, Membership.Role.TECHNICIAN)
        type(off).objects.filter(pk=off.pk).update(is_active=False)
        client = self.client_of(self.order.asset)
        for name, options in {
            "no membership": {"actor": nobody},
            "another role": {"actor": self.supervisor},
            "another workspace": {"actor": self.technician, "workspace": self.south},
            "left": {"actor": left},
            "switched off": {"actor": off},
            "a client with the same key": {"actor": client},
        }.items():
            with self.subTest(name):
                self.assertEqual(self.discover(**options), [])
                host = self.host(**options)
                answer = self.ask(host, "list", resource="jobs", page=1)
                self.assertRefused(answer, "unavailable")

    def test_hidden_even_when_there_are_records(self):
        job = self.work_order("Lift", self.technician)
        (jobs,) = [entry for entry in CATALOG if entry.key == "jobs"]
        host = self.host(
            self.technician, catalog=[replace(jobs, may_discover=lambda ctx: False)]
        )
        self.assertEqual(self.ask(host, "discover")["resources"], [])
        for answer in [
            self.ask(host, "list", resource="jobs", page=1),
            self.ask(host, "get", resource="jobs", id=str(job.pk)),
            self.execute(host, job.pk),
        ]:
            self.assertRefused(answer, "unavailable")
        self.assertNothingSaved()

    def test_discovery_permits_nothing(self):
        """Also if it lets in everyone, the exposure and the service look for themselves."""
        job = self.work_order("Lift", self.technician)
        catalog = [replace(e, may_discover=lambda ctx: True) for e in CATALOG]
        for user in [self.other_technician, self.outsider]:
            host = self.host(user, catalog=catalog)
            self.assertIn(*JOBS, self.ask(host, "discover")["resources"])
            listed = self.ask(host, "list", resource="jobs", page=1)
            self.assertEqual(listed["records"], [])
            self.assertRefused(
                self.ask(host, "get", resource="jobs", id=str(job.pk)), "unavailable"
            )
            self.assertRefused(self.execute(host, job.pk), "unavailable")
        self.assertNothingSaved()

    def test_an_unknown_resource_looks_like_a_hidden_one(self):
        hidden = self.ask(self.field, "list", resource="service", page=1)
        unknown = self.ask(self.field, "list", resource="nonsense", page=1)
        self.assertRefused(hidden, "unavailable")
        self.assertEqual(hidden, unknown)

    def test_a_partner_with_a_grant(self):
        acme = self.client_of(self.order.asset)
        given = self.grant(acme, self.supervisor, self.order.asset)
        self.assertEqual(
            self.discover(acme, grant=given),
            [{"key": "service", "label": "Equipment to request service for"}],
        )
        # A client by itself has no resource here.
        self.assertEqual(self.discover(acme), [])
        self.assertEqual(self.discover(acme, grant=given, workspace=self.south), [])
        Membership.objects.filter(user=self.supervisor).delete()
        self.assertEqual(self.discover(acme, grant=given), [])

    def test_a_technician_for_someone_else(self):
        """The app is for their own jobs, whatever they say that they were granted."""
        caller = replace(
            self.field.caller, on_behalf_of=self.ref(self.supervisor), grant_id="g-1"
        )
        self.assertEqual(self.ask(Host(caller, CATALOG), "discover")["resources"], [])

    def test_a_partner_whose_grant_or_contract_ended(self):
        acme = self.client_of(self.order.asset)
        given = self.grant(acme, self.supervisor, self.order.asset)
        expired = self.grant(acme, self.supervisor, self.order.asset, days=-1)
        self.assertEqual(self.discover(acme, grant=expired), [])
        acme.contract_set.update(is_active=False)
        self.assertEqual(self.discover(acme, grant=given), [])
        acme.contract_set.update(is_active=True)
        revoke_grant(given)
        self.assertEqual(self.discover(acme, grant=given), [])


class ReadingTests(HostTestCase):
    def test_a_list(self):
        self.assertEqual(
            self.ask(self.field, "list", resource="jobs", page=1)["records"], []
        )
        self.give(self.order, self.technician)
        answer = self.ask(self.field, "list", resource="jobs", page=1)
        self.assertEqual(
            answer["records"],
            [
                {
                    "id": str(self.order.pk),
                    "revision": "2",
                    "values": {
                        "asset_label": "Boiler",
                        "due_at": "2027-01-05T09:00:00+00:00",
                        "status_label": "Open",
                    },
                    "operations": [
                        {
                            "key": "inspect",
                            "version": 1,
                            "label": "Record an inspection",
                        }
                    ],
                }
            ],
        )

    def test_a_time_to_the_second(self):
        due = self.order.due_at.replace(microsecond=123456)
        self.work_order("Lift", self.technician)
        WorkOrder.objects.update(due_at=due)
        (record,) = self.ask(self.field, "list", resource="jobs", page=1)["records"]
        self.assertEqual(record["values"]["due_at"], "2027-01-05T09:00:00+00:00")

    def test_a_record_has_the_inputs(self):
        self.give(self.order, self.technician)
        answer = self.ask(self.field, "get", resource="jobs", id=str(self.order.pk))
        (operation,) = answer["record"]["operations"]
        self.assertEqual([i["key"] for i in operation["inputs"]], ["result", "notes"])

    def test_pages(self):
        for number in range(3):
            self.work_order(str(number), self.technician)
        answer = self.ask(self.field, "list", resource="jobs", page=2, page_size=2)
        self.assertEqual((answer["page"], answer["pages"]), (2, 2))
        self.assertEqual(len(answer["records"]), 1)
        for change, code in [
            ({"page": 3}, "invalid_page"),
            ({"page": 0}, "invalid_page"),
            ({"page_size": 101}, "invalid_page_size"),
        ]:
            with self.subTest(change):
                message = {"resource": "jobs", "page": 1, **change}
                self.assertRefused(self.ask(self.field, "list", **message), code)

    def test_workspaces_and_people_in_turn(self):
        """Nothing is kept between two calls, whoever makes them."""
        south = self.person("theo", self.south, Membership.Role.TECHNICIAN)
        mine = self.work_order("Lift", self.technician)
        theirs = self.work_order("Crane", south, self.south)
        hosts = {
            "Lift": (self.field, mine, theirs),
            "Crane": (self.host(south, workspace=self.south), theirs, mine),
        }
        for label, (host, own, other) in list(hosts.items()) * 2:
            with self.subTest(label):
                (record,) = self.ask(host, "list", resource="jobs", page=1)["records"]
                self.assertEqual(record["values"]["asset_label"], label)
                got = self.ask(host, "get", resource="jobs", id=str(own.pk))
                self.assertEqual(got["record"]["id"], str(own.pk))
                self.assertRefused(
                    self.ask(host, "get", resource="jobs", id=str(other.pk)),
                    "unavailable",
                )
                self.assertRefused(self.execute(host, other.pk), "unavailable")
        self.assertNothingSaved()

    def test_as_many_queries_for_fifty(self):
        payloads = {}
        assets = Asset.objects.bulk_create(
            Asset(workspace=self.north, label=f"Lift {n}") for n in range(50)
        )
        for number in [1, 10, 50]:
            WorkOrder.objects.filter(assigned_to=self.technician).delete()
            WorkOrder.objects.bulk_create(
                WorkOrder(
                    workspace=self.north,
                    asset=asset,
                    due_at=self.order.due_at,
                    assigned_to=self.technician,
                )
                for asset in assets[:number]
            )
            with self.subTest(number), self.assertNumQueries(3):
                # Discovery, count and page.
                answer = self.ask(
                    self.field, "list", resource="jobs", page=1, page_size=50
                )
                self.assertEqual(len(answer["records"]), number)
                payloads[number] = json.dumps(answer)
                self.assertNotIn("inputs", payloads[number])


class ExecuteTests(HostTestCase):
    def setUp(self):
        super().setUp()
        self.job = self.work_order("Lift", self.technician)

    def assertUntouched(self):
        self.assertNothingSaved()
        self.assertEqual(WorkOrder.objects.get(pk=self.job.pk).revision, 1)

    def test_an_inspection(self):
        answer = self.execute(self.field, self.job.pk)
        inspection = Inspection.objects.get()
        self.assertEqual(
            answer,
            {
                "format": 1,
                "status": "ok",
                "result": [
                    {"label": "Inspection", "value": str(inspection.pk)},
                    {"label": "Result", "value": "Pass"},
                ],
            },
        )
        self.assertEqual(WorkOrder.objects.get(pk=self.job.pk).revision, 2)

    def test_errors_of_fields(self):
        answer = self.execute(
            self.field, self.job.pk, answers={"result": "repair", "notes": ""}
        )
        self.assertRefused(answer, "invalid")
        self.assertEqual(
            answer["errors"],
            {"notes": [{"message": "Describe the repair.", "code": "required"}]},
        )
        self.assertUntouched()

    def test_what_changed_since_it_was_shown(self):
        def role(role):
            Membership.objects.filter(user=self.technician).update(role=role)

        for name, change, code in [
            ("closed", lambda: self.change(status="closed", revision=2), "stale"),
            ("changed", lambda: self.change(revision=2), "stale"),
            ("not open", lambda: self.change(status="closed"), "forbidden"),
            (
                "someone else's",
                lambda: self.give(self.job, self.contractor),
                "unavailable",
            ),
            ("another role", lambda: role(Membership.Role.DISPATCHER), "unavailable"),
            (
                "left",
                lambda: Membership.objects.filter(user=self.technician).delete(),
                "unavailable",
            ),
        ]:
            with self.subTest(name):
                self.job = self.work_order(name, self.technician)
                change()
                self.assertRefused(self.execute(self.field, self.job.pk), code)
                self.assertNothingSaved()

    def change(self, **values):
        WorkOrder.objects.filter(pk=self.job.pk).update(**values)

    def test_a_message_that_was_edited(self):
        theirs = self.work_order("Crane", self.outsider, self.south)
        for name, change, code in [
            ("another record", {"id": str(self.order.pk)}, "unavailable"),
            ("another workspace", {"id": str(theirs.pk)}, "unavailable"),
            ("no such record", {"id": "nonsense"}, "unavailable"),
            ("another resource", {"resource": "service"}, "unavailable"),
            ("another exposure", {"resource": "staff"}, "unavailable"),
            ("another operation", {"operation": "assign"}, "unavailable"),
            ("another's operation", {"operation": "report_fault"}, "unavailable"),
            ("another version", {"version": 2}, "unsupported_version"),
            ("no version", {"version": 0}, "unsupported_version"),
            ("the workspace", {"workspace": "south"}, "invalid_message"),
            ("the actor", {"actor": "1"}, "invalid_message"),
            ("no revision", {"revision": None}, "stale"),
            (
                "an identity in the answers",
                {"answers": {"result": "pass", "inspected_by": "1"}},
                "invalid",
            ),
        ]:
            with self.subTest(name):
                answer = self.execute(self.field, self.job.pk, **change)
                self.assertRefused(answer, code)
                self.assertUntouched()

    def test_an_operation_that_is_exposed_and_not_allowed(self):
        """The office sees all assets of the grant, and this grant is for something else."""
        acme = self.client_of(self.order.asset)
        reading = self.grant(
            acme, self.supervisor, self.order.asset, operations=["read_status"]
        )
        host = self.host(acme, grant=reading)
        listed = self.ask(host, "list", resource="service", page=1)
        self.assertEqual([r["operations"] for r in listed["records"]], [[]])
        answer = self.request(host)
        self.assertRefused(answer, "forbidden")
        self.assertNothingSaved()

    def request(self, host, **changes):
        return self.execute(
            host,
            self.order.asset.pk,
            **{
                "resource": "service",
                "operation": "request_service",
                "revision": None,
                "answers": {"summary": "It leaks"},
                **changes,
            },
        )

    def test_two_kinds_of_conflict(self):
        """One is about the record, and the other about the command: seeing it again won't help."""
        self.assertRefused(self.execute(self.field, self.job.pk, revision="7"), "stale")
        acme = self.client_of(self.order.asset)
        host = self.host(
            acme, grant=self.grant(acme, self.supervisor, self.order.asset)
        )
        first = self.request(host)
        self.assertEqual(first["status"], "ok")
        self.assertEqual(self.request(host), first)
        self.assertEqual(Receipt.objects.count(), 1)
        answer = self.request(host, answers={"summary": "Something else"})
        self.assertRefused(answer, "command_reused")
        self.assertEqual(MaintenanceRequest.objects.count(), 1)

    def test_messages_that_make_no_sense(self):
        def raw(text):
            return json.loads(self.field.handle(text))

        for text in ["", "nonsense", "[]", "null", '"x"', "[" * 100_000]:
            self.assertRefused(raw(text), "malformed")
        for text in ["{}", '{"format": 2, "action": "discover"}', '{"format": true}']:
            self.assertRefused(raw(text), "unsupported_format")
        self.assertRefused(self.ask(self.field, "erase"), "unsupported_action")
        for change in [
            {"id": 7},
            {"id": "\0"},
            {"version": "1"},
            {"version": True},
            {"revision": 1},
            {"command_id": ""},
            {"answers": []},
        ]:
            with self.subTest(change):
                answer = self.execute(self.field, self.job.pk, **change)
                self.assertRefused(answer, "invalid_message")
        self.assertRefused(
            self.ask(self.field, "get", resource="jobs"), "invalid_message"
        )
        self.assertUntouched()

    def test_answers_that_are_no_scalars(self):
        for value in [["pass"], {"a": 1}, 1.5, "\ud800", "\0"]:
            with self.subTest(repr(value)):
                answer = self.execute(
                    self.field, self.job.pk, answers={"result": "pass", "notes": value}
                )
                self.assertRefused(answer, "invalid")
                self.assertEqual(list(answer["errors"]), ["notes"])
                self.assertUntouched()

    def test_nothing_private_gets_out(self):
        private = {"notes": f"Behind the panel: {SENTINEL}"}
        with (
            self.assertLogs(level="DEBUG") as logs,
            mock.patch(
                "workorders.operations.record_inspection",
                leaking(self.service()),
            ),
        ):
            answer = self.execute(
                self.field, self.job.pk, answers={"result": "repair", **private}
            )
        self.assertEqual(answer["status"], "ok")
        self.assertIn(SENTINEL, Inspection.objects.get().notes)
        self.assertNotIn(SENTINEL, json.dumps(answer))
        self.assertNotIn(SENTINEL, "\n".join(logs.output))

    def service(self):
        from workorders.services import record_inspection

        return record_inspection

    def test_an_operation_that_nobody_wrote_words_for(self):
        """It works, and its result stays here."""
        catalog = [replace(entry, operations={}) for entry in CATALOG]
        host = self.host(self.technician, catalog=catalog)
        (record,) = self.ask(host, "list", resource="jobs", page=1)["records"]
        self.assertEqual(record["operations"][0]["label"], "Inspect")
        self.assertEqual(
            self.execute(host, self.job.pk), {"format": 1, "status": "ok", "result": []}
        )

    def test_words_that_would_give_away_the_model(self):
        words = replace(CATALOG[0].operations["inspect"], acknowledge=self.everything)
        catalog = [replace(CATALOG[0], operations={"inspect": words})]
        with self.assertLogs("explorer.host", "ERROR"):
            answer = self.execute(
                self.host(self.technician, catalog=catalog), self.job.pk
            )
        self.assertRefused(answer, "internal_error")
        self.assertEqual(sorted(answer), ["code", "format", "reference", "status"])

    def everything(self, inspection):
        return {"All of it": inspection}

    def test_nothing_is_read_after_the_write(self):
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(self.execute(self.field, self.job.pk)["status"], "ok")
        statements = [q["sql"] for q in queries if "SAVEPOINT" not in q["sql"]]
        self.assertTrue(statements[-1].startswith("UPDATE"), statements[-1])

    def test_a_crash(self):
        with (
            mock.patch(
                "workorders.operations.record_inspection",
                side_effect=RuntimeError("bug"),
            ),
            self.assertLogs("explorer.host", "ERROR") as logs,
        ):
            answer = self.execute(self.field, self.job.pk)
        self.assertRefused(answer, "internal_error")
        self.assertNotIn("bug", json.dumps(answer))
        self.assertIn(answer["reference"], logs.output[0])

    def test_as_many_queries_as_without_discovery_and_one_more(self):
        with CaptureQueriesContext(connection) as queries:
            self.ask(self.field, "get", resource="jobs", id=str(self.job.pk))
        self.assertEqual(len(queries), 2)
