"""A partner's client, by itself and for a user, and a device. None of them is a user."""

from dataclasses import replace
from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.test import TestCase
from django.utils import timezone

from engineroom import ActorRef, Status

from ..models import Asset, Grant, Inspection, MaintenanceRequest, Membership, WorkOrder
from ..operations import contractor, partner_status, staff, technician
from ..policies import may_request_service
from ..services import record_inspection
from .base import People
from .pilots import faults, open_request, partner_requests


class ActorTests(People, TestCase):
    def setUp(self):
        self.create_people()
        self.boiler = self.order.asset
        self.lift = self.work_order("Lift", self.technician).asset
        self.crane = self.work_order("Crane", workspace=self.south).asset
        self.acme = self.client_of(self.boiler)

    def labels(self, exposure, ctx):
        return [record.fields["asset_label"] for record in exposure.list(ctx)]

    def assertNoRequests(self):
        self.assertEqual(MaintenanceRequest.objects.count(), 0)


class ClientTests(ActorTests):
    def test_the_status_of_its_own_contract_and_no_more(self):
        WorkOrder.objects.filter(asset=self.boiler).update(reference="PO-1")
        ctx = self.context(self.acme)
        (record,) = partner_status.list(ctx)
        self.assertEqual(
            record.fields,
            {
                "reference": "PO-1",
                "asset_label": "Boiler",
                "public_status": "in_progress",
            },
        )
        self.assertEqual(partner_status.get(ctx, record.id).fields, record.fields)
        lift = WorkOrder.objects.get(asset=self.lift)
        self.assertIsNone(partner_status.get(ctx, lift.pk))

    def test_clients_and_workspaces_are_apart(self):
        other = self.client_of(self.lift, key="other")
        self.assertEqual(self.labels(partner_status, self.context(other)), ["Lift"])
        self.assertEqual(
            self.labels(partner_status, self.context(self.acme, self.south)), []
        )

    def test_a_contract_does_not_reach_equipment_of_another_workspace(self):
        both = self.client_of(self.boiler, self.crane, key="both")
        self.assertEqual(self.labels(partner_status, self.context(both)), ["Boiler"])

    def test_the_same_key_from_another_issuer_is_another_client(self):
        twin = self.client_of(self.lift, issuer="resellers", key="acme")
        self.assertEqual(self.labels(partner_status, self.context(twin)), ["Lift"])
        self.assertEqual(
            self.labels(partner_status, self.context(self.acme)), ["Boiler"]
        )

    def test_a_client_with_the_key_of_a_user_is_not_that_user(self):
        # The boiler is assigned to this contractor, and in the contract of this client.
        twin = self.client_of(
            self.boiler, issuer="inspections", key=str(self.contractor.pk)
        )
        ctx = self.context(twin)
        for exposure in [staff, contractor, technician]:
            with self.subTest(exposure.name):
                self.assertIsNone(exposure.describe(ctx))
        with self.assertRaises(PermissionDenied):
            record_inspection(
                context=ctx,
                work_order=self.order,
                expected_revision=1,
                result="pass",
            )
        self.assertEqual(Inspection.objects.count(), 0)
        user = self.context(self.supervisor)
        self.assertIsNone(partner_status.describe(user))

    def test_work_that_is_nobodys_is_not_a_clients(self):
        # A client has no user id, and neither has a work order without an assignee.
        order = self.work_order("Pump")
        client = self.client_of(order.asset, key="pumps")
        with self.assertRaises(PermissionDenied):
            record_inspection(
                context=self.context(client),
                work_order=order,
                expected_revision=1,
                result="pass",
            )

    def test_naming_a_user_in_the_data_changes_nothing(self):
        for name in ["actor", "user_id", "on_behalf_of", "inspected_by"]:
            data = {"result": "pass", name: str(self.supervisor.pk)}
            options = {
                "operation": "inspect",
                "version": 1,
                "expected_revision": "1",
                "data": data,
            }
            with self.subTest(name):
                outcome = staff.execute(
                    self.context(self.acme), self.order.pk, **options
                )
                self.assertEqual(outcome.status, Status.UNAVAILABLE)
                outcome = contractor.execute(
                    self.context(self.contractor), self.order.pk, **options
                )
                self.assertEqual(outcome.errors[name][0]["code"], "unknown")
        self.assertEqual(Inspection.objects.count(), 0)

    def test_a_client_that_was_switched_off(self):
        ctx = self.context(self.acme)
        self.assertEqual(self.labels(partner_status, ctx), ["Boiler"])
        self.acme.is_active = False
        self.acme.save()
        self.assertEqual(self.labels(partner_status, ctx), [])
        self.assertIsNone(partner_status.get(ctx, self.order.pk))


class DelegatedTests(ActorTests):
    def setUp(self):
        super().setUp()
        self.given = self.grant(self.acme, self.supervisor, self.boiler)
        self.ctx = self.context(self.acme, grant=self.given)

    def request(self, ctx=None, asset=None):
        return partner_requests.execute(
            ctx or self.ctx,
            (asset or self.boiler).pk,
            operation="request_service",
            version=1,
            data={"summary": "It leaks"},
        )

    def assertRefused(self, ctx=None, asset=None):
        ctx, asset = ctx or self.ctx, asset or self.boiler
        self.assertIn(
            self.request(ctx, asset).status, [Status.UNAVAILABLE, Status.FORBIDDEN]
        )
        # And by the service itself, without Engineroom in front of it.
        with self.assertRaises((Asset.DoesNotExist, PermissionDenied)):
            open_request(
                context=ctx, asset=asset, allowed=may_request_service, reason="It leaks"
            )
        self.assertNoRequests()

    def test_both_are_on_record(self):
        with self.assertLogs("engineroom", "INFO") as logs:
            self.assertTrue(self.request().ok)
        saved = MaintenanceRequest.objects.get()
        self.assertEqual(
            saved.requested_by,
            {"kind": "api_client", "issuer": "partners", "key": "acme"},
        )
        self.assertEqual(
            saved.requested_for,
            {
                "kind": "user",
                "issuer": "inspections",
                "key": str(self.supervisor.pk),
            },
        )
        self.assertEqual(saved.grant_id, str(self.given.key))
        self.assertEqual(saved.correlation_id, "call-1")
        self.assertEqual(logs.records[0].on_behalf_of, self.ref(self.supervisor))

    def test_neither_of_them_alone(self):
        self.assertRefused(self.context(self.acme))
        self.assertRefused(self.context(self.supervisor))

    def test_other_equipment_than_in_the_grant(self):
        # Both the client and the user can see it.
        self.client_of(self.lift, key="acme")
        self.assertRefused(asset=self.lift)

    def test_a_grant_gives_neither_of_them_more_than_they_have(self):
        self.given.assets.add(self.lift)  # Not in the contract of the client.
        self.assertRefused(asset=self.lift)
        self.given.assets.add(self.crane)  # Not in this workspace.
        self.assertRefused(asset=self.crane)

    def test_a_user_who_may_not_ask_for_it(self):
        grant = self.grant(self.acme, self.technician, self.boiler)
        self.assertRefused(self.context(self.acme, grant=grant))

    def test_a_grant_for_something_else(self):
        grant = self.grant(
            self.acme, self.supervisor, self.boiler, operations=["read_status"]
        )
        self.assertRefused(self.context(self.acme, grant=grant))

    def test_a_grant_of_someone_else(self):
        other = self.client_of(self.boiler, key="other")
        self.assertRefused(self.context(other, grant=self.given))
        self.assertRefused(
            self.context(
                self.acme, grant=self.given, on_behalf_of=self.ref(self.dispatcher)
            )
        )

    def test_a_grant_that_does_not_exist(self):
        for grant_id in ["b2ae3fd4-3ac5-4d28-a1a3-6a4b1a9a1f0e", "nonsense"]:
            ctx = replace(self.ctx, grant_id=grant_id)
            with self.subTest(grant_id):
                self.assertRefused(ctx)

    def test_a_grant_in_another_workspace(self):
        self.client_of(self.crane, key="acme", workspace=self.south)
        Membership.objects.create(
            user=self.supervisor, workspace=self.south, role="supervisor"
        )
        self.given.assets.add(self.crane)
        self.assertRefused(
            self.context(self.acme, self.south, grant=self.given), self.crane
        )

    def test_a_grant_that_has_expired(self):
        grant = self.grant(self.acme, self.supervisor, self.boiler, days=-1)
        self.assertIsNone(
            partner_requests.describe(self.context(self.acme, grant=grant))
        )
        self.assertRefused(self.context(self.acme, grant=grant))

    def test_what_changes_after_the_offer(self):
        def revoke():
            Grant.objects.update(revoked_at=timezone.now())

        def expire():
            Grant.objects.update(expires_at=timezone.now() - timedelta(seconds=1))

        def switch_off():
            self.acme.is_active = False
            self.acme.save()

        def leave():
            Membership.objects.filter(user=self.supervisor).delete()

        def deactivate():
            self.supervisor.is_active = False
            self.supervisor.save()

        def end_contract():
            self.acme.contract_set.all().delete()

        for change in [
            revoke,
            expire,
            switch_off,
            leave,
            deactivate,
            end_contract,
        ]:
            with self.subTest(change.__name__):
                # A savepoint, so that each starts with everything in order.
                with transaction.atomic():
                    offered = partner_requests.get(self.ctx, self.boiler.pk)
                    self.assertEqual(offered.operations[0]["key"], "request_service")
                    change()
                    self.assertRefused()
                    transaction.set_rollback(True)
                self.acme.refresh_from_db()
                self.supervisor.refresh_from_db()

    def test_a_delegated_call_opens_nothing_else(self):
        for exposure in [staff, contractor, technician, partner_status]:
            with self.subTest(exposure.name):
                self.assertIsNone(exposure.describe(self.ctx))
        self.assertEqual(WorkOrder.objects.visible_to(self.ctx).count(), 0)


class DeviceTests(ActorTests):
    def setUp(self):
        super().setUp()
        self.device = self.device_on(self.boiler, "sensor-a")
        self.ctx = self.context(self.device)

    def report(self, ctx=None, asset=None, **data):
        return faults.execute(
            ctx or self.ctx,
            (asset or self.boiler).pk,
            operation="report_fault",
            version=1,
            data={"fault_code": "jam", **data},
        )

    def test_a_fault_of_its_own(self):
        self.assertTrue(self.report().ok)
        saved = MaintenanceRequest.objects.get()
        self.assertEqual((saved.asset, saved.reason), (self.boiler, "jam"))
        self.assertEqual(saved.requested_by["kind"], "device")
        self.assertIsNone(saved.requested_for)

    def test_another_asset(self):
        for asset in [self.lift, self.crane]:
            self.assertEqual(self.report(asset=asset).status, Status.UNAVAILABLE)
        self.assertNoRequests()

    def test_saying_that_it_is_another_one(self):
        outcome = self.report(device="sensor-b", asset_id=str(self.lift.pk))
        self.assertEqual(outcome.status, Status.INVALID)
        self.assertNoRequests()

    def test_a_code_that_is_not_on_the_list(self):
        outcome = self.report(fault_code="reset_yourself")
        self.assertEqual(outcome.errors["fault_code"][0]["code"], "invalid_choice")

    def test_the_same_key_of_another_issuer_or_kind(self):
        self.device_on(self.lift, "sensor-a", issuer="elsewhere")
        for ref in [
            ActorRef("device", "elsewhere", "sensor-a"),
            ActorRef("device", "unknown", "sensor-a"),
            ActorRef("api_client", "workshop", "sensor-a"),
        ]:
            with self.subTest(ref):
                outcome = self.report(self.context(ref))
                self.assertEqual(outcome.status, Status.UNAVAILABLE)
        self.assertNoRequests()

    def test_switched_off_or_moved_after_the_offer(self):
        self.assertIsNotNone(faults.get(self.ctx, self.boiler.pk))
        self.device.asset = self.lift
        self.device.save()
        self.assertEqual(self.report().status, Status.UNAVAILABLE)
        self.device.asset, self.device.is_active = self.boiler, False
        self.device.save()
        self.assertEqual(self.report().status, Status.UNAVAILABLE)
        self.assertNoRequests()
