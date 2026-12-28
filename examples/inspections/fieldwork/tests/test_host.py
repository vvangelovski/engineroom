"""The consumer with the real django-fieldroom, by way of Django's test client."""

import json
from datetime import timedelta
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from explorer.tests.base import ExplorerCase
from fieldroom.models import Receipt
from workorders.models import (
    Asset,
    Inspection,
    InspectionReceipt,
    Membership,
    WorkOrder,
)
from workorders.operations import technician
from workorders.services import record_inspection, review
from workorders.tests.base import SENTINEL

from engineroom import Status

from ..consumer import NotUnderstood, Refused, Uncertain
from ..fieldroom import MyJobs
from .base import FieldCase, command, inspect_path, sender
from .definitions import third_result
from .translate import explorer_example, translate_input

Role = Membership.Role


class EmptyQueueTests(FieldCase, TestCase):
    def test_a_technician_without_jobs(self):
        with CaptureQueriesContext(connection) as queries:
            _, manifest = self.ask(self.technician, "GET", "v1/manifest")
        self.assertFalse([q for q in queries if "workorders_workorder" in q["sql"]])
        (jobs,) = manifest["resources"]
        (action,) = jobs["actions"]
        self.assertEqual((action["key"], action["version"]), ("inspect", 1))
        self.assertIs(action["offline"], False)
        status, snapshot = self.ask(self.technician, "GET", "v1/resources/jobs")
        self.assertEqual((status, snapshot["records"]), (200, []))

    def test_the_form_is_the_one_that_the_explorer_gets(self):
        _, manifest = self.ask(self.technician, "GET", "v1/manifest")
        (action,) = manifest["resources"][0]["actions"]
        (operation,) = explorer_example("get")["record"]["operations"]
        self.assertEqual(
            action["fields"], [translate_input(i) for i in operation["inputs"]]
        )
        self.assertEqual(action["label"], operation["label"])

    def test_the_form_is_the_one_that_the_exposure_describes(self):
        """The adapter names the form and the version again, so this would find a difference."""
        order = self.work_order("Lift", self.technician)
        (operation,) = technician.get(
            self.context(self.technician), order.pk
        ).operations
        _, manifest = self.ask(self.technician, "GET", "v1/manifest")
        (action,) = manifest["resources"][0]["actions"]
        self.assertEqual(
            (action["key"], action["version"], action["fields"]),
            (
                operation["key"],
                operation["version"],
                [translate_input(i) for i in operation["inputs"]],
            ),
        )

    def test_forbidden_is_not_empty(self):
        visitor = type(self.technician).objects.create_user("vera")
        self.give(self.order, self.supervisor)
        for user in [visitor, self.outsider, self.contractor, self.supervisor]:
            for method, path, body in [
                ("GET", "v1/manifest", None),
                ("GET", "v1/resources/jobs", None),
                ("POST", inspect_path(self.order), command(base_revision="2")),
                ("GET", f"v1/commands/{command()['command_id']}", None),
            ]:
                with self.subTest(user=user.username, path=path):
                    answer = self.ask(user, method, path, body)
                    self.assertEqual(self.assertCode(answer, "not_allowed"), 403)
        self.assertOrder(self.order, inspections=0, revision=2)

    def test_nobody(self):
        token = self.token(self.technician)
        with self.settings(FIELDWORK_WORKSPACES={}):
            unplaced = sender(token)("GET", "v1/manifest")
        for status, text in [
            sender(None)("GET", "v1/manifest"),
            sender("development-made-up")("GET", "v1/manifest"),
            unplaced,
        ]:
            self.assertEqual(status, 401)
            self.assertNotIn("jobs", text)

    def test_the_token_decides_the_workspace(self):
        Membership.objects.create(
            user=self.technician, workspace=self.south, role=Role.TECHNICIAN
        )
        self.work_order("Crane", self.technician, workspace=self.south)
        for workspace, number in [(self.north, 0), (self.south, 1)]:
            _, snapshot = self.ask(
                self.technician, "GET", "v1/resources/jobs", workspace=workspace
            )
            self.assertEqual(snapshot["workspace"], workspace.slug)
            self.assertEqual(len(snapshot["records"]), number)
        for member in ["workspace", "account", "actor"]:
            job = self.work_order("Lift", self.technician)
            answer = self.ask(
                self.technician, "POST", inspect_path(job), command(**{member: "south"})
            )
            self.assertEqual(self.assertCode(answer, "malformed_request"), 400)


class RecordTests(FieldCase, TestCase):
    def test_a_job_that_was_assigned(self):
        order = self.work_order("Lift", reference=SENTINEL)
        consumer = self.consumer(self.technician)
        self.assertEqual(consumer.records("jobs"), [])
        self.give(order, self.technician)
        consumer.sync()
        (record,) = consumer.records("jobs")
        self.assertEqual(
            record,
            {
                "id": str(order.pk),
                "revision": "2",
                "values": {"due_at": "2027-01-05T09:00:00Z", "status": "open"},
                "actions": ["inspect"],
            },
        )

    def test_nothing_private_gets_out(self):
        order = self.work_order("Lift", self.technician, reference=SENTINEL)
        record_inspection(
            context=self.context(self.technician),
            work_order=order,
            expected_revision=1,
            result="repair",
            notes=SENTINEL,
        )
        review(
            context=self.context(self.supervisor),
            work_order=order,
            expected_revision=2,
            approve=False,
        )
        theirs = self.work_order("Pump", self.other_technician)
        send = self.sender(self.technician)
        for path in ["v1/manifest", "v1/resources/jobs"]:
            _, text = send("GET", path)
            for private in [SENTINEL, "Pump", self.other_technician.username, "cora"]:
                self.assertNotIn(private, text)
        records = json.loads(text)["records"]
        self.assertEqual([r["id"] for r in records], [str(order.pk)])
        answer = self.ask(self.technician, "POST", inspect_path(theirs), command())
        missing = self.ask(
            self.technician,
            "POST",
            "v1/resources/jobs/999999/actions/inspect",
            command(),
        )
        self.assertEqual(answer, missing)
        self.assertCode(answer, "not_found")

    def test_only_what_the_exposure_shows(self):
        order = self.work_order("Lift", self.technician)
        shown = technician.get(self.context(self.technician), order.pk).fields
        self.assertLessEqual(set(MyJobs.fields), set(shown))

    def test_the_same_jobs_as_the_exposure(self):
        for user in [self.technician, self.other_technician, self.supervisor, None]:
            order = self.work_order("Lift", user)
        # The last one is due first.
        sooner = self.work_order("Pump", self.technician)
        sooner.due_at = order.due_at - timedelta(days=1)
        sooner.save()
        self.work_order("Crane", self.technician, workspace=self.south)
        for user in [self.technician, self.other_technician, self.supervisor]:
            request = mock.Mock(call=self.context(user))
            found = MyJobs().get_queryset(request)
            self.assertEqual(
                [str(order.pk) for order in found],
                [record.id for record in technician.list(request.call)],
            )

    def test_an_action_of_one_job_only(self):
        free = self.work_order("Lift", self.technician)
        done = self.work_order("Pump", self.technician, status="awaiting_review")
        consumer = self.consumer(self.technician)
        self.assertEqual(
            {r["id"]: r["actions"] for r in consumer.records("jobs")},
            {str(free.pk): ["inspect"], str(done.pk): []},
        )
        with self.assertRaises(LookupError):
            consumer.open("jobs", str(done.pk), "inspect")
        answer = self.ask(self.technician, "POST", inspect_path(done), command())
        self.assertEqual(self.assertCode(answer, "not_allowed"), 403)
        self.assertOrder(done, inspections=0, revision=1)

    def test_an_action_without_a_policy_is_not_offered(self):
        request = mock.Mock(call=self.context(self.technician))
        order = self.work_order("Lift", self.technician)
        self.assertFalse(
            MyJobs().has_action_permission(request, order, mock.Mock(key="other"))
        )


class WritingTests(FieldCase, TestCase):
    def setUp(self):
        super().setUp()
        self.job = self.work_order("Lift", self.technician)

    def test_saved_once_by_the_service(self):
        consumer, draft = self.draft(
            self.technician, self.job, {"Result": "Needs repair", "Notes": "New belt"}
        )
        with self.assertLogs("engineroom", "INFO") as logs:
            receipt = consumer.submit(draft)
        self.assertEqual((receipt["outcome"], receipt["revision"]), ("accepted", "2"))
        self.assertIn("jobs.inspect version 1", logs.output[0])
        inspection = Inspection.objects.get()
        self.assertEqual(
            (inspection.result, inspection.notes, inspection.inspected_by),
            ("repair", "New belt", self.technician),
        )
        self.assertOrder(self.job, inspections=1, revision=2)
        self.assertEqual(InspectionReceipt.objects.count(), 0)

    def test_repair_requires_notes(self):
        consumer, draft = self.draft(
            self.technician, self.job, {"Result": "Needs repair", "Notes": " "}
        )
        with self.assertRaises(Refused):
            consumer.submit(draft)
        self.assertEqual(draft.errors, {"notes": ["Describe the repair."]})
        self.assertEqual(draft.answers["result"], "repair")
        self.assertOrder(self.job, inspections=0, revision=1)
        self.assertEqual(Receipt.objects.count(), 0)
        draft.fill({"Notes": "New belt"}.get)
        consumer.submit(draft)
        self.assertOrder(self.job, inspections=1, revision=2)

    def test_what_only_the_service_finds(self):
        """After both have checked the form. Its codes and places get to the client."""
        problem = ValidationError("Not on a Sunday.", code="sunday")
        for error, fields, general in [
            (problem, {}, ["sunday"]),
            (ValidationError({"notes": problem}), {"notes": ["sunday"]}, []),
            (ValidationError({"elsewhere": problem}), {}, ["sunday"]),
        ]:
            with (
                self.subTest(str(error)),
                mock.patch(
                    "workorders.operations.record_inspection", side_effect=error
                ),
            ):
                answer = self.ask(
                    self.technician, "POST", inspect_path(self.job), command()
                )
                self.assertEqual(self.assertCode(answer, "invalid_answers"), 422)
                found = answer[1]["error"]
                codes = {k: [e["code"] for e in v] for k, v in found["fields"].items()}
                self.assertEqual(codes, fields)
                self.assertEqual([e["code"] for e in found["form"]], general)

    def test_a_third_choice_reaches_both_clients(self):
        consumer, draft = self.draft(self.technician, self.job)
        with third_result():
            before = consumer.manifest["revision"]
            consumer.sync()
            self.assertNotEqual(consumer.manifest["revision"], before)
            draft = consumer.reopen(draft)
            self.assertEqual(draft.action["version"], 1)
            draft.fill({"Result": "Unable to access"}.get)
            with self.assertRaises(Refused):
                consumer.submit(draft)
            self.assertEqual(draft.errors, {"notes": ["Explain what was in the way."]})
            draft.fill({"Notes": "Locked gate"}.get)
            consumer.submit(draft)
            other = self.work_order("Pump", self.technician)
            explorer = ExplorerCase()
            explorer.north = self.north
            answer = explorer.ask(
                explorer.host(self.technician), "get", resource="jobs", id=str(other.pk)
            )
            (operation,) = answer["record"]["operations"]
            self.assertIn(
                "Unable to access",
                [choice["label"] for choice in operation["inputs"][0]["choices"]],
            )
        self.assertEqual(Inspection.objects.get().result, "no_access")

    def test_an_answer_that_the_old_form_took(self):
        with third_result():
            consumer, draft = self.draft(
                self.technician,
                self.job,
                {"Result": "Unable to access", "Notes": "Locked gate"},
            )
        with self.assertRaises(Refused) as caught:
            consumer.submit(draft)
        self.assertEqual(caught.exception.code, "invalid_answers")
        self.assertIn("result", draft.errors)
        consumer.sync()
        self.assertEqual(
            consumer.reopen(draft).answers, {"result": None, "notes": "Locked gate"}
        )
        self.assertOrder(self.job, inspections=0, revision=1)

    def test_another_version(self):
        consumer, draft = self.draft(self.technician, self.job)
        (action,) = MyJobs.get_actions()
        with mock.patch.object(action, "version", 2):
            with self.assertRaises(Refused) as caught:
                consumer.submit(draft)
            self.assertEqual(caught.exception.code, "unsupported_action_version")
            self.assertEqual(caught.exception.details["supported"], 2)
            consumer.sync()
            newer = consumer.reopen(draft)
            self.assertEqual(newer.action["version"], 2)
            self.assertEqual(newer.answers["result"], "pass")
            # Engineroom has no version 2, so the adapter's own mistake saves nothing.
            with (
                self.assertRaisesMessage(RuntimeError, "unsupported_version"),
                self.assertLogs("django.request"),
            ):
                consumer.submit(newer)
        self.assertOrder(self.job, inspections=0, revision=1)

    def test_a_job_that_changed(self):
        consumer, draft = self.draft(self.technician, self.job)
        self.give(self.job, self.technician)
        with self.assertRaises(Refused) as caught:
            consumer.submit(draft)
        self.assertEqual(caught.exception.code, "stale_revision")
        self.assertOrder(self.job, inspections=0, revision=2)
        consumer.sync()
        newer = consumer.reopen(draft)
        self.assertEqual(newer.record["revision"], "2")
        consumer.submit(newer)
        self.assertOrder(self.job, inspections=1, revision=3)

    def test_the_job_goes_to_someone_else(self):
        consumer, draft = self.draft(self.technician, self.job)
        self.give(self.job, self.other_technician)
        with self.assertRaises(Refused) as caught:
            consumer.submit(draft)
        self.assertEqual(caught.exception.code, "not_found")
        self.assertNotIn("tom", str(caught.exception.details))
        consumer.sync()
        self.assertIsNone(consumer.reopen(draft))
        self.assertOrder(self.job, inspections=0, revision=2)

    def test_the_membership_ends(self):
        changes = {
            "membership": lambda: Membership.objects.filter(
                user=self.technician
            ).delete(),
            "role": lambda: Membership.objects.filter(user=self.technician).update(
                role=Role.CONTRACTOR
            ),
        }
        for name in ["role", "membership"]:
            with self.subTest(name):
                Membership.objects.filter(user=self.technician).update(
                    role=Role.TECHNICIAN
                )
                consumer, draft = self.draft(self.technician, self.job)
                changes[name]()
                with self.assertRaises(Refused) as caught:
                    consumer.submit(draft)
                self.assertEqual(caught.exception.code, "not_allowed")
                with self.assertRaises(Refused):
                    consumer.sync()
                self.assertEqual(consumer.resources, [])
                self.assertOrder(self.job, inspections=0, revision=1)

    def test_only_the_role_is_no_rule_of_the_domain(self):
        """The app is for technicians. The operation itself is for whoever has the job."""
        Membership.objects.filter(user=self.technician).update(role=Role.CONTRACTOR)
        answer = self.ask(self.technician, "POST", inspect_path(self.job), command())
        self.assertCode(answer, "not_allowed")
        outcome = technician.execute(
            self.context(self.technician),
            self.job.pk,
            operation="inspect",
            version=1,
            expected_revision="1",
            data={"result": "pass"},
        )
        self.assertIs(outcome.status, Status.OK)


class ReceiptTests(FieldCase, TestCase):
    """The receipts are Fieldroom's. Engineroom has none, and the example's own stay unused."""

    def setUp(self):
        super().setUp()
        self.job = self.work_order("Lift", self.technician)

    def lose_the_answer(self):
        """The server does it, and nobody hears that."""
        consumer, draft = self.draft(self.technician, self.job)
        send = consumer._send

        def lost(*args):
            send(*args)
            raise ConnectionResetError

        consumer._send = lost
        with self.assertRaises(Uncertain):
            consumer.submit(draft)
        consumer._send = send
        self.assertOrder(self.job, inspections=1, revision=2)
        return consumer, draft

    def test_the_same_command_again(self):
        consumer, draft = self.lose_the_answer()
        command_id = draft.command_id
        receipt = consumer.submit(draft)
        self.assertEqual(
            receipt,
            {"command_id": command_id, "outcome": "accepted", "revision": "2"},
        )
        self.assertEqual(consumer.receipt(draft), receipt)
        self.assertOrder(self.job, inspections=1, revision=2)
        self.assertEqual(Receipt.objects.count(), 1)

    def test_a_new_command_says_nothing_about_the_first(self):
        self.lose_the_answer()
        other = command("00000000-0000-4000-8000-000000000001")
        answer = self.ask(self.technician, "POST", inspect_path(self.job), other)
        # The policy is asked before the revision, and there's nothing left to inspect.
        self.assertCode(answer, "not_allowed")
        self.assertOrder(self.job, inspections=1, revision=2)

    def test_the_job_is_open_again_before_anyone_hears_of_the_first(self):
        """With a new command for the new revision, this would be a second inspection."""
        consumer, draft = self.lose_the_answer()
        review(
            context=self.context(self.supervisor),
            work_order=self.job,
            expected_revision=2,
            approve=False,
        )
        consumer.sync()
        self.assertEqual(consumer.records("jobs")[0]["actions"], ["inspect"])
        with self.assertRaises(ValueError):
            consumer.submit(consumer.reopen(draft))
        self.assertEqual(consumer.submit(draft)["revision"], "2")
        self.assertOrder(self.job, inspections=1, revision=3)

    def test_someone_else_with_the_same_client(self):
        """Both see the same job, one after the other."""
        consumer, draft = self.draft(
            self.technician, self.job, {"Result": "Pass", "Notes": SENTINEL}
        )
        self.give(self.job, self.other_technician)
        consumer._send = self.sender(self.other_technician)
        consumer.sync()
        for use in [consumer.reopen, consumer.submit]:
            with self.assertRaises(NotUnderstood):
                use(draft)
        own = consumer.open("jobs", str(self.job.pk), "inspect")
        self.assertEqual(own.answers, {"result": None, "notes": None})
        self.assertOrder(self.job, inspections=0, revision=2)

    def test_the_id_with_something_else(self):
        _, draft = self.lose_the_answer()
        for change in [
            {"answers": {"result": "pass", "notes": "x"}},
            {"base_revision": "2"},
        ]:
            changed = command(draft.command_id, **change)
            answer = self.ask(self.technician, "POST", inspect_path(self.job), changed)
            self.assertCode(answer, "command_id_reused")
        self.assertOrder(self.job, inspections=1, revision=2)

    def test_after_the_job_went_to_someone_else(self):
        consumer, draft = self.lose_the_answer()
        review(
            context=self.context(self.supervisor),
            work_order=self.job,
            expected_revision=2,
            approve=False,
        )
        self.give(self.job, self.other_technician)
        receipt = consumer.receipt(draft)
        self.assertEqual(receipt["revision"], "2")
        self.assertEqual(consumer.submit(draft), receipt)
        self.assertEqual(receipt.keys(), {"command_id", "outcome", "revision"})
        path = f"v1/commands/{draft.command_id}"
        self.assertCode(self.ask(self.other_technician, "GET", path), "not_found")

    def test_after_the_membership_ended(self):
        consumer, draft = self.lose_the_answer()
        Membership.objects.filter(user=self.technician).delete()
        with self.assertRaises(Refused) as caught:
            consumer.receipt(draft)
        self.assertEqual(caught.exception.code, "not_allowed")

    def test_a_crash_leaves_nothing(self):
        consumer, draft = self.draft(self.technician, self.job)
        with (
            mock.patch("workorders.operations.record_inspection", side_effect=OSError),
            self.assertLogs("django.request"),
            self.assertRaises(Uncertain),
        ):
            consumer.submit(draft)
        self.assertEqual(Receipt.objects.count(), 0)
        consumer.submit(draft)
        self.assertOrder(self.job, inspections=1, revision=2)


class QueryTests(FieldCase, TestCase):
    def test_as_many_queries_for_fifty(self):
        send = self.sender(self.technician)
        counts = []
        for number in [0, 1, 49]:
            assets = Asset.objects.bulk_create(
                Asset(workspace=self.north, label=f"Lift {n}") for n in range(number)
            )
            WorkOrder.objects.bulk_create(
                WorkOrder(
                    workspace=self.north,
                    asset=asset,
                    due_at=self.order.due_at,
                    assigned_to=self.technician,
                )
                for asset in assets
            )
            for path in ["v1/manifest", "v1/resources/jobs"]:
                with CaptureQueriesContext(connection) as queries:
                    status, _ = send("GET", path)
                self.assertEqual(status, 200)
                counts.append(len(queries))
        self.assertEqual(counts, [2, 3] * 3)
