"""Doing something once, however often it's asked for. How it gets here doesn't matter."""

from dataclasses import replace
from datetime import timedelta
from unittest import mock

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models.signals import post_save
from django.test import TestCase

from engineroom import Status

from ..access import change_assets, revoke_grant
from ..maintenance import CommandReused, report_fault, request_service, resolve_request
from ..models import Asset, MaintenanceRequest, Receipt
from ..operations import faults, partner_requests
from .base import NOON, People


class ReceiptTests(People, TestCase):
    def setUp(self):
        self.create_people()
        self.boiler = self.order.asset
        self.lift = self.work_order("Lift").asset
        self.acme = self.client_of(self.boiler, self.lift)
        self.given = self.grant(self.acme, self.supervisor, self.boiler, self.lift)
        self.device = self.device_on(self.boiler, "sensor-a")

    def request(self, command_id="c-1", grant=None, asset=None, summary="It leaks"):
        grant = grant or self.given
        ctx = self.command(grant.client, command_id=command_id, grant=grant)
        return request_service(context=ctx, asset=asset or self.boiler, summary=summary)

    def fault(self, command_id="evt-1", minutes=0, device=None, fault_code="jam"):
        """Seen so many minutes after noon."""
        device = device or self.device
        ctx = self.command(device, "report_fault", command_id)
        observed_at = NOON + timedelta(minutes=minutes)
        ctx = replace(ctx, command=replace(ctx.command, observed_at=observed_at))
        return report_fault(context=ctx, asset=device.asset, fault_code=fault_code)

    def resolve(self, request, minutes):
        resolve_request(
            context=self.context(self.supervisor),
            request=request,
            resolution="Cleaned",
            resolved_at=NOON + timedelta(minutes=minutes),
        )

    def assertSaved(self, requests, receipts=None):
        self.assertEqual(MaintenanceRequest.objects.count(), requests)
        receipts = requests if receipts is None else receipts
        self.assertEqual(Receipt.objects.count(), receipts)


class IdentityTests(ReceiptTests):
    def test_the_same_again(self):
        self.assertEqual(self.request(), self.request())
        self.assertEqual(self.fault(), self.fault())
        self.assertSaved(2)

    def test_the_same_id_for_something_else(self):
        self.request()
        for change in [{"summary": "It's on fire"}, {"asset": self.lift}]:
            with self.subTest(change), self.assertRaises(CommandReused):
                self.request(**change)
        self.fault()
        for change in [{"minutes": 1}, {"fault_code": "maintenance_required"}]:
            with self.subTest(change), self.assertRaises(CommandReused):
                self.fault(**change)
        self.assertSaved(2)

    def test_another_version_or_operation_is_something_else(self):
        ctx = self.command(self.acme, command_id="c-1", grant=self.given)
        request_service(context=ctx, asset=self.boiler, summary="It leaks")
        for change in [{"version": 2}, {"operation": "order_parts"}]:
            other = replace(ctx, command=replace(ctx.command, **change))
            with self.subTest(change), self.assertRaises(CommandReused):
                request_service(context=other, asset=self.boiler, summary="It leaks")

    def test_another_grant_or_moment_or_correlation_is_the_same(self):
        receipt = self.request()
        revoke_grant(self.given)
        again = self.grant(self.acme, self.supervisor, self.boiler)
        ctx = self.command(
            self.acme, command_id="c-1", grant=again, correlation_id="call-2"
        )
        later = replace(ctx.command, received_at=NOON + timedelta(hours=1))
        ctx = replace(ctx, command=later)
        same = request_service(context=ctx, asset=self.boiler, summary="It leaks")
        self.assertEqual(same, receipt)
        self.assertEqual(same.received_at, NOON)
        self.assertSaved(1)

    def test_the_same_id_from_others(self):
        self.request()
        self.request(grant=self.grant(self.acme, self.dispatcher, self.boiler))
        for options in [{"key": "other"}, {"issuer": "resellers"}]:
            client = self.client_of(self.boiler, **options)
            self.request(grant=self.grant(client, self.supervisor, self.boiler))
        twin = self.device_on(self.boiler, "sensor-a", issuer="elsewhere")
        self.fault("c-1")
        self.fault("c-1", device=twin)
        # The second device adds to the request of the first.
        self.assertSaved(5, receipts=6)

    def test_the_database_refuses_a_second_one(self):
        for receipt in [self.request(), self.fault()]:
            receipt.pk = None
            with (
                self.subTest(receipt),
                self.assertRaises(IntegrityError),
                transaction.atomic(),
            ):
                receipt.save(force_insert=True)
        # A direct call has nobody that it's for, and that isn't null.
        direct = Receipt.objects.get(actor_kind="device")
        self.assertEqual(
            (direct.for_kind, direct.for_issuer, direct.for_key), ("",) * 3
        )
        for name in Receipt.identity(self.command(self.device)):
            self.assertFalse(Receipt._meta.get_field(name).null, name)


class AtomicTests(ReceiptTests):
    def test_nothing_is_left_when_the_receipt_fails(self):
        create = "workorders.maintenance.Receipt.objects.create"
        for attempt in [self.request, self.fault]:
            with self.subTest(attempt):
                with (
                    mock.patch(create, side_effect=RuntimeError),
                    self.assertRaises(RuntimeError),
                ):
                    attempt()
                self.assertSaved(0)
        # So the same command works when it's sent again.
        self.request()
        self.fault()
        self.assertSaved(2)

    def test_nothing_is_left_when_it_fails_after_saving(self):
        """Both rows are in the database, and the transaction isn't done yet."""

        def fail(**options):
            self.assertSaved(1)
            raise RuntimeError

        ctx = self.command(self.device, "report_fault")
        post_save.connect(fail, sender=Receipt)
        try:
            with self.assertRaises(RuntimeError):
                self.submit(faults, ctx, self.boiler.pk, {"fault_code": "jam"})
        finally:
            post_save.disconnect(fail, sender=Receipt)
        self.assertSaved(0)

    def test_nothing_is_left_when_the_transaction_of_the_caller_fails(self):
        ctx = self.command(self.device, "report_fault")
        with self.assertRaises(RuntimeError), transaction.atomic():
            outcome = self.submit(faults, ctx, self.boiler.pk, {"fault_code": "jam"})
            self.assertTrue(outcome.ok)
            self.assertSaved(1)
            raise RuntimeError
        self.assertSaved(0)

    def test_a_refusal_leaves_no_receipt(self):
        ctx = self.command(self.acme, command_id="c-1", grant=self.given)
        outcome = self.submit(partner_requests, ctx, self.boiler.pk, {})
        self.assertEqual((outcome.status, outcome.result), (Status.INVALID, None))
        self.assertSaved(0)
        # The id is still free for the corrected one.
        self.request()
        self.assertSaved(1)


class AccessTests(ReceiptTests):
    def test_no_receipt_for_someone_who_may_not_ask_any_more(self):
        def take_out_of_contract():
            change_assets(self.acme.contract_set.get(), [self.lift])

        def take_out_of_grant():
            change_assets(self.given, [self.lift])

        def end_contract():
            self.acme.contract_set.update(is_active=False)

        def revoke():
            revoke_grant(self.given)

        self.request()
        for change in [take_out_of_contract, take_out_of_grant, end_contract, revoke]:
            with self.subTest(change.__name__), transaction.atomic():
                change()
                with self.assertRaises((Asset.DoesNotExist, PermissionDenied)):
                    self.request()
                ctx = self.command(self.acme, command_id="c-1", grant=self.given)
                outcome = self.submit(
                    partner_requests, ctx, self.boiler.pk, {"summary": "It leaks"}
                )
                self.assertIsNone(outcome.result)
                self.assertIsNone(outcome.record)
                self.assertIn(outcome.status, [Status.UNAVAILABLE, Status.FORBIDDEN])
                transaction.set_rollback(True)

    def test_a_receipt_does_not_change_with_the_asset(self):
        before = self.request()
        Asset.objects.filter(pk=self.boiler.pk).update(label="Old boiler")
        self.assertEqual(self.request().intent, before.intent)


class ObservationTests(ReceiptTests):
    def test_a_fault_that_goes_on(self):
        first = self.fault("evt-1")
        second = self.fault("evt-2", minutes=5)
        self.assertEqual((first.effect, second.effect), ("opened", "added"))
        self.assertEqual(first.request, second.request)
        self.fault("evt-3", fault_code="maintenance_required")
        self.assertSaved(2, receipts=3)

    def test_seen_before_it_was_resolved(self):
        request = self.fault("evt-1", minutes=10).request
        self.resolve(request, minutes=60)
        for command_id, minutes in [("evt-2", 5), ("evt-3", 60)]:
            late = self.fault(command_id, minutes)
            self.assertEqual((late.effect, late.request), ("late", request))
        request.refresh_from_db()
        self.assertEqual(request.resolved_at, NOON + timedelta(minutes=60))
        self.assertSaved(1, receipts=3)

    def test_seen_after_it_was_resolved(self):
        first = self.fault("evt-1").request
        self.resolve(first, minutes=60)
        second = self.fault("evt-2", minutes=61)
        self.assertEqual(second.effect, "opened")
        self.assertNotEqual(second.request, first)
        first.refresh_from_db()
        self.assertIsNotNone(first.resolved_at)
        # And one that's about the first, while the second is open.
        late = self.fault("evt-3", minutes=30)
        self.assertEqual((late.effect, late.request), ("late", first))

    def test_the_same_event_after_it_was_resolved_is_only_a_copy(self):
        receipt = self.fault("evt-1")
        self.resolve(receipt.request, minutes=60)
        self.assertEqual(self.fault("evt-1").effect, "opened")
        self.assertSaved(1)

    def test_a_request_from_a_partner_is_not_a_fault(self):
        asked = self.request(summary="jam").request
        self.assertNotEqual(self.fault().request, asked)

    def test_who_can_resolve_it(self):
        request = self.fault().request
        for ctx in [
            self.context(self.technician),
            self.context(self.outsider),
            self.context(self.device),
            self.context(self.acme),
            self.context(self.acme, grant=self.given),
        ]:
            with (
                self.subTest(ctx.actor),
                self.assertRaises((PermissionDenied, Asset.DoesNotExist)),
            ):
                resolve_request(context=ctx, request=request, resolution="Done")

    def test_only_with_a_reason_and_only_once(self):
        request = self.fault().request
        ctx = self.context(self.supervisor)
        with self.assertRaises(ValidationError):
            resolve_request(context=ctx, request=request, resolution="")
        self.resolve(request, minutes=60)
        with self.assertRaises(ValidationError):
            self.resolve(request, minutes=90)
