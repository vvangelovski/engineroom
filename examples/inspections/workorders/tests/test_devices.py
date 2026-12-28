"""What a device sends, from the message to the answer."""

import json
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.conf import settings
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from ..devices import receive
from ..maintenance import report_fault
from ..models import Asset, Device, MaintenanceRequest, Receipt
from .base import NOON, SENTINEL, People, leaking


class DeviceMessageTests(People, TestCase):
    def setUp(self):
        self.create_people()
        self.a = self.printer("a")
        self.b = self.printer("b")

    def printer(self, letter, workspace=None, issuer="print-farm"):
        asset = Asset.objects.create(
            workspace=workspace or self.north,
            label=f"Printer {letter}",
            tag=f"printer-{letter}",
        )
        return self.device_on(asset, f"controller-{letter}", issuer=issuer)

    def send(self, sender=None, /, raw=None, received_at=NOON, **values):
        sender = sender or self.a
        message = {
            "event_id": "evt-1042",
            "operation": "report_fault",
            "version": 1,
            "asset": "printer-a",
            "observed_at": "2026-12-28T09:30:00Z",
            "fault_code": "maintenance_required",
            **values,
        }
        return receive(
            json.dumps(message) if raw is None else raw,
            issuer=sender.issuer,
            key=sender.key,
            received_at=received_at,
        )

    def assertRefused(self, answer, code, retryable=False):
        self.assertEqual(answer["status"], "refused")
        self.assertEqual((answer["code"], answer["retryable"]), (code, retryable))

    def assertSaved(self, requests, receipts=None):
        self.assertEqual(MaintenanceRequest.objects.count(), requests)
        receipts = requests if receipts is None else receipts
        self.assertEqual(Receipt.objects.count(), receipts)

    def test_a_fault(self):
        self.assertEqual(
            self.send(),
            {
                "event_id": "evt-1042",
                "status": "accepted",
                "received_at": "2026-12-28T12:00:00+00:00",
            },
        )
        receipt = Receipt.objects.get()
        self.assertEqual(receipt.observed_at, NOON - timedelta(hours=2, minutes=30))
        self.assertEqual(receipt.received_at, NOON)
        self.assertEqual(receipt.request.asset, self.a.asset)
        self.assertEqual(receipt.request.requested_by["key"], "controller-a")

    def test_the_same_again(self):
        first = self.send()
        later = NOON + timedelta(hours=1)
        self.assertEqual(self.send(received_at=later), first)
        # The same moment, written in another way.
        again = self.send(received_at=later, observed_at="2026-12-28T10:30:00+01:00")
        self.assertEqual(again, first)
        self.assertRefused(self.send(fault_code="jam"), "event_reused")
        self.assertSaved(1)

    def test_another_printer(self):
        self.assertRefused(self.send(self.b), "unavailable")
        self.assertRefused(self.send(asset="printer-b"), "unavailable")
        self.assertRefused(self.send(asset="printer-z"), "unavailable")
        self.assertRefused(self.send(asset=""), "unavailable")
        self.assertSaved(0)

    def test_the_same_tag_in_another_workspace(self):
        twin = self.printer("a", self.south, issuer="another-farm")
        self.send(twin)
        self.assertEqual(Receipt.objects.get().workspace, self.south)

    def test_saying_that_it_is_another_one(self):
        for name in ["device", "actor", "issuer", "workspace", "connection"]:
            with self.subTest(name):
                answer = self.send(self.b, asset="printer-b", **{name: "controller-a"})
                self.assertRefused(answer, "invalid")
                self.assertEqual(answer["fields"][name][0]["code"], "unknown")
        self.assertSaved(0)

    def test_a_device_that_is_on_nothing_or_unknown(self):
        self.send()
        for change in [{"is_active": False}, {"asset": None}]:
            Device.objects.filter(pk=self.a.pk).update(
                **{"is_active": True, "asset": self.a.asset, **change}
            )
            with self.subTest(change):
                self.assertRefused(self.send(), "not_enrolled")
        self.assertRefused(
            self.send(Device(issuer="elsewhere", key="controller-a")), "not_enrolled"
        )
        self.assertSaved(1)

    def test_moved_to_another_printer(self):
        self.send()
        Device.objects.filter(pk=self.a.pk).update(asset=self.b.asset)
        self.assertRefused(self.send(), "unavailable")

    def test_samples_are_not_faults(self):
        for operation in ["heartbeat", "temperature", "inspect", "request_service"]:
            with self.subTest(operation):
                answer = self.send(operation=operation)
                self.assertRefused(answer, "unsupported_operation")
        self.assertRefused(self.send(raw='{"temperature": 210.5}'), "invalid")
        self.assertSaved(0)

    def test_what_is_wrong_with_the_message(self):
        for raw in ["", "{", "[]", b"\xff", "[" * 100_000]:
            with self.subTest(raw[:10]):
                self.assertRefused(self.send(raw=raw), "malformed")
        for name, value in [
            ("event_id", ""),
            ("event_id", 5),
            ("version", "1"),
            ("asset", None),
            ("observed_at", "yesterday"),
            ("observed_at", "2026-12-28T09:30:00"),
            ("observed_at", "2026-13-28T09:30:00Z"),
            ("observed_at", "0001-01-01T00:00:00+14:00"),
            ("observed_at", 5),
            ("fault_code", ["jam"]),
            ("fault_code", "reset_yourself"),
        ]:
            with self.subTest(name, value=value):
                answer = self.send(**{name: value})
                self.assertRefused(answer, "invalid")
                self.assertEqual(list(answer["fields"]), [name])
        self.assertRefused(self.send(version=2), "unsupported_version")
        self.assertSaved(0)

    def test_a_clock_that_is_ahead(self):
        for minutes, status in [(6, "refused"), (4, "accepted")]:
            seen = NOON + timedelta(minutes=minutes)
            answer = self.send(observed_at=seen.isoformat())
            self.assertEqual(answer["status"], status)

    def test_a_crash_is_worth_another_try(self):
        create = "workorders.maintenance.Receipt.objects.create"
        with (
            mock.patch(create, side_effect=RuntimeError("secret")),
            self.assertLogs("workorders", "ERROR"),
        ):
            answer = self.send()
        self.assertRefused(answer, "internal_error", retryable=True)
        self.assertNotIn("secret", str(answer))
        self.assertSaved(0)
        self.assertEqual(self.send()["status"], "accepted")
        self.assertSaved(1)

    def test_nothing_is_read_after_the_write(self):
        for expected in ["INSERT", "SELECT"]:  # A copy only finds its receipt.
            with CaptureQueriesContext(connection) as captured:
                self.assertEqual(self.send()["status"], "accepted")
            queries = [query["sql"] for query in captured]
            self.assertTrue(queries[-1].startswith("RELEASE"))
            self.assertTrue(queries[-2].startswith(expected))

    def test_the_receipt_itself_is_nowhere(self):
        output = StringIO()
        with (
            mock.patch("workorders.operations.report_fault", leaking(report_fault)),
            self.assertLogs(level="DEBUG") as logs,
        ):
            answer = self.send()
            call_command(
                "print_farm",
                "send",
                str(settings.BASE_DIR / "print_farm/evt-1042.json"),
                connection="controller-a",
                at=NOON,
                stdout=output,
            )
        self.assertEqual(set(answer), {"event_id", "status", "received_at"})
        self.assertIn("accepted", output.getvalue())
        shown = [answer, output.getvalue(), [vars(record) for record in logs.records]]
        self.assertNotIn(SENTINEL, str(shown))

    def test_nothing_of_the_message_in_the_logs(self):
        with self.assertLogs(level="INFO") as logs:
            self.send(note="A private matter")
            self.send(fault_code="maintenance_required")
        everything = "".join(str(vars(record)) for record in logs.records)
        self.assertNotIn("matter", everything)
        self.assertNotIn("maintenance_required", everything)
