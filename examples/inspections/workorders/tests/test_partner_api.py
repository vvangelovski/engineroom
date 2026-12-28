"""The interface for partners, by way of HTTP."""

import json
import logging
from datetime import timedelta
from unittest import mock

from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from engineroom import ActorRef

from ..access import change_assets, revoke_grant
from ..credentials import Caller, issue_token
from ..maintenance import request_service
from ..models import (
    Asset,
    ClientCredential,
    Contract,
    Grant,
    MaintenanceRequest,
    Membership,
    Receipt,
)
from ..operations import partner_assets, partner_requests
from . import plain_partner
from .base import SENTINEL, People, leaking

ASSETS = "/partner/v1/assets/"


class PartnerTestCase(People):
    def setUp(self):
        self.create_people()
        self.boiler = self.order.asset
        self.lift = self.work_order("Lift").asset
        self.crane = self.work_order("Crane", workspace=self.south).asset
        self.acme = self.client_of(self.boiler)
        self.token = issue_token(self.acme, self.north)
        self.given = self.grant(self.acme, self.supervisor, self.boiler)

    def read(self, url=ASSETS, token=None, **options):
        headers = {"Authorization": f"Bearer {token or self.token}"}
        return self.client.get(url, headers=headers, **options)

    def write(self, asset=None, token=None, grant=None, body=None, **values):
        headers = {"Authorization": f"Bearer {token or self.token}"}
        if grant is not False:
            headers["Grant-Id"] = str((grant or self.given).key)
        message = {
            "command_id": "c-1",
            "version": 1,
            "summary": "It leaks",
            **values,
        }
        return self.client.post(
            f"{ASSETS}{(asset or self.boiler).pk}/requests/",
            data=json.dumps(message) if body is None else body,
            content_type="application/json",
            headers=headers,
        )

    def assertRefused(self, response, status, code, retryable=False):
        self.assertEqual(response.status_code, status, response.content)
        problem = response.json()["error"]
        self.assertEqual((problem["code"], problem["retryable"]), (code, retryable))
        return problem

    def assertSaved(self, number):
        self.assertEqual(MaintenanceRequest.objects.count(), number)
        self.assertEqual(Receipt.objects.count(), number)

    def labels(self, token=None):
        return [asset["label"] for asset in self.read(token=token).json()["assets"]]


class PartnerTests(PartnerTestCase, TestCase):
    pass


class ReadingTests(PartnerTests):
    def test_its_own_equipment_and_exactly_this_of_it(self):
        boiler = {"id": str(self.boiler.pk), "label": "Boiler"}
        response = self.read()
        self.assertEqual(response.json(), {"assets": [boiler], "page": 1, "pages": 1})
        self.assertEqual(response["Cache-Control"], "no-store")
        detail = self.read(f"{ASSETS}{self.boiler.pk}/")
        self.assertEqual(detail.json(), boiler)

    def test_partners_and_workspaces_are_apart(self):
        other = self.client_of(self.lift, key="other")
        south = self.client_of(self.crane, key="acme", workspace=self.south)
        self.assertEqual(south, self.acme)
        self.assertEqual(self.labels(), ["Boiler"])
        self.assertEqual(self.labels(issue_token(other, self.north)), ["Lift"])
        self.assertEqual(self.labels(issue_token(south, self.south)), ["Crane"])

    def test_the_same_key_from_another_issuer(self):
        twin = self.client_of(self.lift, key="acme", issuer="resellers")
        self.assertEqual(self.labels(issue_token(twin, self.north)), ["Lift"])
        self.assertEqual(self.labels(), ["Boiler"])

    def test_missing_and_hidden_look_the_same(self):
        answers = set()
        for key in [self.lift.pk, self.crane.pk, 999999, 10**30, "nonsense", "-1"]:
            response = self.read(f"{ASSETS}{key}/")
            self.assertRefused(response, 404, "not_found")
            answers.add(response.content)
        self.assertEqual(len(answers), 1)

    def test_pages(self):
        press = Asset.objects.create(workspace=self.north, label="Press")
        change_assets(self.acme.contract_set.get(), [self.boiler, press])
        page = self.read(data={"page": 2, "page_size": 1}).json()
        self.assertEqual((page["page"], page["pages"]), (2, 2))
        self.assertEqual([asset["label"] for asset in page["assets"]], ["Press"])
        for query, code in [
            ({"page": 3}, "invalid_page"),
            ({"page": "x"}, "invalid_page"),
            ({"page_size": 101}, "invalid_page_size"),
            ({"workspace": "south"}, "unsupported_filter"),
            ({"label": "Lift"}, "unsupported_filter"),
        ]:
            with self.subTest(query):
                self.assertRefused(self.read(data=query), 400, code)

    def test_as_many_queries_for_fifty(self):
        def count(call):
            with self.assertNumQueries(4):  # Credential, contract, count and page.
                self.assertEqual(call().status_code, 200)

        count(self.read)
        more = [Asset(workspace=self.north, label=str(n)) for n in range(49)]
        assets = [self.boiler, *Asset.objects.bulk_create(more)]
        change_assets(self.acme.contract_set.get(), assets)
        self.assertEqual(len(self.read(data={"page_size": 50}).json()["assets"]), 50)
        count(lambda: self.read(data={"page_size": 50}))


class CredentialTests(PartnerTests):
    def test_none_or_a_wrong_one(self):
        for header in ["", "Bearer", "Bearer ", "Bearer x", f"Basic {self.token}", "é"]:
            with self.subTest(header):
                response = self.client.get(ASSETS, headers={"Authorization": header})
                self.assertRefused(response, 401, "unauthenticated")
                self.assertEqual(response["WWW-Authenticate"], "Bearer")

    def test_a_client_that_was_switched_off(self):
        self.acme.is_active = False
        self.acme.save()
        self.assertRefused(self.read(), 401, "unauthenticated")
        self.assertRefused(self.write(), 401, "unauthenticated")
        self.assertSaved(0)

    def test_a_new_one_is_the_same_client(self):
        first = self.write()
        ClientCredential.objects.update(revoked_at=timezone.now())
        self.assertRefused(self.write(), 401, "unauthenticated")
        again = self.write(token=issue_token(self.acme, self.north))
        self.assertEqual(again.json(), first.json())
        self.assertSaved(1)

    def test_only_a_digest_is_saved(self):
        self.assertNotIn(self.token, str(ClientCredential.objects.values()))

    def test_another_way_to_find_out_who_it_is(self):
        with override_settings(PARTNER_CREDENTIALS=f"{__name__}.always_acme"):
            self.assertEqual(self.client.get(ASSETS).status_code, 200)

    def test_saying_who_and_where_changes_nothing(self):
        for name in ["X-Workspace", "X-Actor", "On-Behalf-Of"]:
            headers = {"Authorization": f"Bearer {self.token}", name: "south"}
            response = self.client.get(ASSETS, headers=headers)
            self.assertEqual(response.json(), self.read().json())


def always_acme(request):
    return Caller(ActorRef("api_client", "partners", "acme"), "north")


class DiscoveryTests(PartnerTests):
    """
    A partner whose contract has no equipment yet, and one without a contract. The same two
    are the same to ``describe()``, which is asked last here.
    """

    def setUp(self):
        super().setUp()
        self.new = self.client_of(key="new")
        self.stranger = self.client_of(key="stranger")
        Contract.objects.filter(client=self.stranger).delete()

    def test_the_partner_can_tell(self):
        empty = self.read(token=issue_token(self.new, self.north))
        self.assertEqual(empty.status_code, 200)
        self.assertEqual(empty.json(), {"assets": [], "page": 1, "pages": 1})
        for url in [ASSETS, f"{ASSETS}{self.boiler.pk}/", f"{ASSETS}999999/"]:
            response = self.read(url, token=issue_token(self.stranger, self.north))
            self.assertRefused(response, 403, "no_contract")

    def test_a_contract_that_has_ended(self):
        Contract.objects.filter(client=self.new).update(is_active=False)
        response = self.read(token=issue_token(self.new, self.north))
        self.assertRefused(response, 403, "no_contract")

    def test_empty_says_nothing_about_what_is_hidden(self):
        token = issue_token(self.new, self.north)
        before = self.read(token=token).content
        Asset.objects.all().update(label="Something else")
        Asset.objects.create(workspace=self.north, label="Another")
        self.assertEqual(self.read(token=token).content, before)

    def test_describe_can_not_tell(self):
        for client in [self.new, self.stranger]:
            self.assertIsNone(partner_assets.describe(self.context(client)))
        described = partner_assets.describe(self.context(self.acme))
        self.assertEqual(described["operations"], [])


class WritingTests(PartnerTests):
    def test_a_partner_alone_reads_and_does_not_write(self):
        self.assertEqual(self.labels(), ["Boiler"])
        self.assertRefused(self.write(grant=False), 403, "grant_required")
        self.assertSaved(0)

    def test_for_a_user_who_granted_it(self):
        response = self.write()
        self.assertEqual(response.status_code, 201)
        saved = MaintenanceRequest.objects.get()
        self.assertEqual((saved.asset, saved.reason), (self.boiler, "It leaks"))
        self.assertEqual(saved.requested_by["key"], "acme")
        self.assertEqual(saved.requested_for["key"], str(self.supervisor.pk))
        self.assertEqual(saved.correlation_id, response["Request-Id"])
        self.assertIsNone(saved.resolved_at)
        answer = response.json()
        self.assertIn("received_at", answer)
        del answer["received_at"]
        self.assertEqual(
            answer,
            {"command_id": "c-1", "status": "accepted", "request": str(saved.pk)},
        )

    def test_it_only_asks(self):
        before = self.order.revision, self.order.status, self.order.assigned_to
        self.write()
        self.order.refresh_from_db()
        after = self.order.revision, self.order.status, self.order.assigned_to
        self.assertEqual(before, after)

    def test_the_same_again(self):
        first = self.write()
        Asset.objects.filter(pk=self.boiler.pk).update(label="Old boiler")
        again = self.write(summary=" It leaks ")
        self.assertEqual((again.status_code, again.json()), (201, first.json()))
        self.assertRefused(self.write(summary="On fire"), 409, "command_reused")
        self.assertSaved(1)

    def test_the_same_again_with_a_new_grant(self):
        first = self.write()
        revoke_grant(self.given)
        self.assertRefused(self.write(), 403, "grant_not_valid")
        new = self.grant(self.acme, self.supervisor, self.boiler)
        self.assertEqual(self.write(grant=new).json(), first.json())
        self.assertSaved(1)

    def test_expired_between_two_attempts(self):
        self.assertEqual(self.write().status_code, 201)
        Grant.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertRefused(self.write(), 403, "grant_not_valid")

    def test_a_grant_that_is_not_good(self):
        other = self.client_of(self.boiler, key="other")
        south = self.client_of(self.crane, key="acme", workspace=self.south)
        for name, options in {
            "expired": {
                "grant": self.grant(self.acme, self.supervisor, self.boiler, days=-1)
            },
            "someone else's": {"token": issue_token(other, self.north)},
            "another workspace": {"token": issue_token(south, self.south)},
            "made up": {"grant": Grant()},
        }.items():
            with self.subTest(name):
                self.assertRefused(self.write(**options), 403, "grant_not_valid")
                # And not a word about whether there's such an asset.
                options["asset"] = Asset(pk=999999)
                self.assertRefused(self.write(**options), 403, "grant_not_valid")
        headers = {"Authorization": f"Bearer {self.token}", "Grant-Id": "nonsense"}
        response = self.client.post(f"{ASSETS}1/requests/", headers=headers)
        self.assertRefused(response, 403, "grant_not_valid")
        self.assertSaved(0)

    def test_a_grant_for_something_else(self):
        grant = self.grant(
            self.acme, self.supervisor, self.boiler, operations=["read_status"]
        )
        self.assertRefused(self.write(grant=grant), 403, "forbidden")
        grant = self.grant(self.acme, self.technician, self.boiler)
        self.assertRefused(self.write(grant=grant), 403, "forbidden")
        self.assertSaved(0)

    def test_an_asset_that_the_grant_or_contract_does_not_have(self):
        self.given.assets.add(self.crane)
        press = Asset.objects.create(workspace=self.north, label="Press")
        self.given.assets.add(press)  # Not in the contract.
        change_assets(self.acme.contract_set.get(), [self.boiler, self.lift])
        answers = {
            self.write(asset).content
            for asset in [self.lift, press, self.crane, Asset(pk=999999)]
        }
        self.assertEqual(len(answers), 1)
        self.assertRefused(self.write(self.lift), 404, "not_found")
        self.assertSaved(0)

    def test_what_is_wrong_with_the_values(self):
        for values, field, code in [
            ({"summary": ""}, "summary", "required"),
            ({"summary": "x" * 201}, "summary", "max_length"),
            ({"summary": 5}, "summary", "invalid"),
            ({"summary": None}, "summary", "invalid"),
            ({"summary": ["It leaks"]}, "summary", "invalid"),
            ({"summary": "\ud800"}, "summary", "invalid"),
            ({"summary": "a\0b"}, "summary", "invalid"),
            ({"on_behalf_of": "5"}, "on_behalf_of", "unknown"),
            ({"exposure": "staff"}, "exposure", "unknown"),
            ({"operation": "inspect"}, "operation", "unknown"),
            ({"command_id": ""}, "command_id", "invalid"),
            ({"command_id": 5}, "command_id", "invalid"),
            ({"command_id": "x" * 101}, "command_id", "invalid"),
            ({"command_id": "c-1\n"}, "command_id", "invalid"),
            ({"version": True}, "version", "invalid"),
            ({"version": "1"}, "version", "invalid"),
            ({"version": []}, "version", "invalid"),
        ]:
            with self.subTest(values):
                problem = self.assertRefused(self.write(**values), 422, "invalid")
                self.assertEqual(problem["fields"][field][0]["code"], code)
        self.assertRefused(self.write(version=2), 422, "unsupported_version")
        self.assertSaved(0)

    def test_what_is_wrong_with_the_body(self):
        for body in [" ", "{", "[]", "null", '"text"', "[" * 9000, b"\xff\xfe"]:
            with self.subTest(body[:10]):
                self.assertRefused(self.write(body=body), 400, "malformed")
        self.assertRefused(self.write(body="{}"), 422, "invalid")
        self.assertRefused(self.write(summary="x" * 10_000), 413, "too_large")
        with override_settings(DATA_UPLOAD_MAX_MEMORY_SIZE=10):
            self.assertRefused(self.write(), 413, "too_large")
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Grant-Id": str(self.given.key),
        }
        response = self.client.post(
            f"{ASSETS}{self.boiler.pk}/requests/", {"summary": "x"}, headers=headers
        )
        self.assertRefused(response, 415, "not_json")
        self.assertSaved(0)

    def test_other_methods(self):
        for method, url, allowed in [
            ("post", ASSETS, "GET"),
            ("delete", f"{ASSETS}{self.boiler.pk}/", "GET"),
            ("get", f"{ASSETS}{self.boiler.pk}/requests/", "POST"),
        ]:
            response = getattr(self.client, method)(url)
            self.assertRefused(response, 405, "method_not_allowed")
            self.assertEqual(response["Allow"], allowed)

    def test_a_crash_is_worth_another_try(self):
        create = "workorders.maintenance.Receipt.objects.create"
        with (
            mock.patch(create, side_effect=RuntimeError("secret")),
            self.assertLogs("workorders", "ERROR") as logs,
        ):
            response = self.write()
        self.assertRefused(response, 500, "internal_error", retryable=True)
        self.assertNotContains(response, "secret", status_code=500)
        self.assertIn(response["Request-Id"], logs.output[0])
        self.assertSaved(0)
        self.assertEqual(self.write().status_code, 201)
        self.assertSaved(1)

    def test_someone_who_left(self):
        Membership.objects.filter(user=self.supervisor).delete()
        self.assertRefused(self.write(), 404, "not_found")
        self.assertSaved(0)


class PlainWritingTests(WritingTests):
    """All of it again, with the operation in plain Django."""

    def setUp(self):
        super().setUp()
        patched = mock.patch(
            "workorders.partner_api.partner_requests", plain_partner.partner_requests
        )
        patched.start()
        self.addCleanup(patched.stop)


class LostAnswerTests(PartnerTestCase, TransactionTestCase):
    def test_what_is_committed_stays(self):
        """The answer can't be made any more, and no transaction is open by then."""

        def fail(receipt):
            self.assertFalse(connection.in_atomic_block)
            raise RuntimeError

        with (
            mock.patch("workorders.partner_api.write_receipt", fail),
            self.assertLogs("workorders", "ERROR"),
        ):
            self.assertRefused(self.write(), 500, "internal_error", retryable=True)
        self.assertSaved(1)
        saved = MaintenanceRequest.objects.get()
        self.assertEqual(self.write().json()["request"], str(saved.pk))
        self.assertSaved(1)


class LogTests(PartnerTests):
    def test_the_receipt_itself_is_nowhere(self):
        leaky = leaking(request_service)
        with (
            mock.patch("workorders.operations.request_service", leaky),
            self.assertLogs(level=logging.DEBUG) as logs,
        ):
            response = self.write()
        self.assertEqual(
            set(response.json()), {"command_id", "status", "request", "received_at"}
        )
        self.assertNotContains(response, SENTINEL, status_code=201)
        self.assertNotIn(SENTINEL, str(response.headers))
        self.assertNotIn(SENTINEL, str([vars(record) for record in logs.records]))

    def test_nothing_private_in_the_logs(self):
        create = "workorders.maintenance.Receipt.objects.create"
        with self.assertLogs(level=logging.INFO) as logs:
            self.write(summary="A private matter")
            self.write(summary="A private matter", token="not-the-token")
            self.write(summary="A private matter", unknown="An unknown matter")
            with mock.patch(create, side_effect=RuntimeError):
                self.write(command_id="c-2", summary="A private matter")
        everything = "".join(
            line + str(vars(record))
            for line, record in zip(logs.output, logs.records, strict=True)
        )
        self.assertIn("engineroom", everything)
        for private in [self.token, "not-the-token", "matter"]:
            self.assertNotIn(private, everything)


class QueryTests(PartnerTests):
    def test_a_write_reads_nothing_after_it(self):
        for expected in ["INSERT", "SELECT"]:  # A copy only finds its receipt.
            with CaptureQueriesContext(connection) as captured:
                self.assertEqual(self.write().status_code, 201)
            queries = [query["sql"] for query in captured]
            self.assertTrue(queries[-1].startswith("RELEASE"))
            self.assertTrue(queries[-2].startswith(expected))
            reading = 'FROM "workorders_receipt"'
            self.assertEqual(sum(reading in query for query in queries), 1)

    def test_delegated_lists_ask_the_policy_for_every_record(self):
        """
        Nobody has such a list yet. Whoever makes one needs a policy that doesn't take two
        queries, because Engineroom asks it for each record.
        """
        ctx = self.command(self.acme, grant=self.given)
        with self.assertNumQueries(4):
            self.assertEqual(len(list(partner_requests.list(ctx, page_size=50))), 1)
        more = [Asset(workspace=self.north, label=str(n)) for n in range(49)]
        assets = [self.boiler, *Asset.objects.bulk_create(more)]
        change_assets(self.acme.contract_set.get(), assets)
        change_assets(self.given, assets)
        with self.assertNumQueries(102):
            self.assertEqual(len(list(partner_requests.list(ctx, page_size=50))), 50)
