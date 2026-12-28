"""What a client can do for a user, for many assets at once."""

from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from engineroom import Status

from ..access import change_assets, revoke_grant
from ..models import Asset, Contract, Grant, MaintenanceRequest, Membership
from ..operations import partner_requests
from .base import People

ALLOWED = [{"key": "request_service", "version": 1}]


class DelegatedListTests(People, TestCase):
    def setUp(self):
        self.create_people()
        self.assets = self.make_assets(3)
        self.acme = self.client_of(*self.assets)
        self.given = self.grant(self.acme, self.supervisor, *self.assets)

    def make_assets(self, number, workspace=None):
        workspace = workspace or self.north
        return Asset.objects.bulk_create(
            Asset(workspace=workspace, label=f"Pump {n}") for n in range(number)
        )

    def list(self, grant=None, workspace=None, **options):
        """``{id: operations}``, after comparing them with what the detail says."""
        grant = grant or self.given
        ctx = self.context(grant.client, workspace, grant=grant)
        page = partner_requests.list(ctx, page_size=100, **options)
        for record in page:
            detail = partner_requests.get(ctx, record.id)
            self.assertEqual(
                [(o["key"], o["version"]) for o in detail.operations],
                [(o["key"], o["version"]) for o in record.operations],
            )
        return {int(record.id): list(record.operations) for record in page}

    def all(self, operations, assets=None):
        return {asset.pk: operations for asset in assets or self.assets}

    def test_as_many_queries_for_fifty(self):
        ctx = self.context(self.acme, grant=self.given)
        for number in [1, 10, 50]:
            assets = self.make_assets(number)
            change_assets(self.acme.contract_set.get(), assets)
            change_assets(self.given, assets)
            with self.subTest(number):
                with self.assertNumQueries(2):  # Count and page.
                    page = list(partner_requests.list(ctx, page_size=50))
                self.assertEqual([list(r.operations) for r in page], [ALLOWED] * number)
                self.assertEqual(self.list(), self.all(ALLOWED, assets))

    def test_what_the_grant_and_the_user_do_not_allow(self):
        for name, grant in {
            "another operation": self.grant(
                self.acme, self.supervisor, *self.assets, operations=["read_status"]
            ),
            "no operation": self.grant(
                self.acme, self.supervisor, *self.assets, operations=[]
            ),
        }.items():
            with self.subTest(name):
                self.assertEqual(self.list(grant), self.all([]))
        # The user is still in the workspace, and in the office no more.
        Membership.objects.filter(user=self.supervisor).update(
            role=Membership.Role.TECHNICIAN
        )
        self.assertEqual(self.list(), self.all([]))

    def test_a_grant_that_is_over(self):
        self.assertEqual(self.list(), self.all(ALLOWED))
        expired = self.grant(self.acme, self.supervisor, *self.assets, days=-1)
        self.assertEqual(self.list(expired), {})
        revoke_grant(self.given)
        self.assertEqual(self.list(), {})

    def test_only_what_contract_and_grant_have_in_common(self):
        first, second, third = self.assets
        change_assets(self.given, [first, second])
        change_assets(self.acme.contract_set.get(), [second, third])
        self.assertEqual(self.list(), self.all(ALLOWED, [second]))
        change_assets(self.acme.contract_set.get(), [])
        self.assertEqual(self.list(), {})

    def test_another_workspace(self):
        cranes = self.make_assets(2, self.south)
        self.client_of(*cranes, workspace=self.south)
        self.given.assets.add(*cranes)
        self.assertEqual(self.list(workspace=self.south), {})
        self.assertEqual(self.list(), self.all(ALLOWED))

    def test_callers_in_turn(self):
        """The same key from two issuers, and two users of one client."""
        twin = self.client_of(self.assets[0], issuer="resellers")
        reading = self.grant(
            twin, self.supervisor, *self.assets, operations=["read_status"]
        )
        field = self.grant(self.acme, self.technician, *self.assets)
        Membership.objects.filter(user=self.technician).update(
            role=Membership.Role.DISPATCHER
        )
        for _ in range(2):
            self.assertEqual(self.list(), self.all(ALLOWED))
            self.assertEqual(self.list(reading), self.all([], self.assets[:1]))
            self.assertEqual(self.list(field), self.all(ALLOWED))
            # A grant only counts for the client that has it.
            stolen = Grant(key=self.given.key, client=twin, user=self.supervisor)
            self.assertEqual(self.list(stolen), {})

    def test_pages_have_everything_once_and_in_order(self):
        # Several contracts for the same equipment, which mustn't show it twice.
        again = Contract.objects.create(client=self.acme, workspace=self.north)
        again.assets.set(self.assets)
        ctx = self.context(self.acme, grant=self.given)
        found = [
            record.id
            for number in [1, 2]
            for record in partner_requests.list(ctx, page=number, page_size=2)
        ]
        self.assertEqual(found, [str(asset.pk) for asset in self.assets])

    def test_a_list_is_no_permission(self):
        for name, change in {
            "revoked": lambda: revoke_grant(self.given),
            "expired": lambda: Grant.objects.update(
                expires_at=timezone.now() - timedelta(seconds=1)
            ),
        }.items():
            with self.subTest(name):
                ctx = self.command(self.acme, grant=self.given)
                (record, *_) = partner_requests.list(ctx)
                self.assertEqual(list(record.operations), ALLOWED)
                change()
                outcome = self.submit(
                    partner_requests, ctx, record.id, {"summary": "It leaks"}
                )
                self.assertEqual(outcome.status, Status.UNAVAILABLE)
                self.assertEqual(MaintenanceRequest.objects.count(), 0)
                Grant.objects.update(
                    revoked_at=None, expires_at=timezone.now() + timedelta(days=1)
                )
