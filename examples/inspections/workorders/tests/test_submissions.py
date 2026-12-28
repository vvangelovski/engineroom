"""An inspection from the field, whose answer can get lost on the way back."""

import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from unittest import mock

from django.db import IntegrityError, connection, transaction
from django.db.models.signals import post_save
from django.test import TestCase, TransactionTestCase

from ..models import (
    Inspection,
    InspectionReceipt,
    MaintenanceRequest,
    Membership,
    WorkOrder,
)
from ..services import assign, review
from ..submissions import submit_inspection
from .base import NOON, SENTINEL, People
from .races import Races, in_thread

REPAIR = {"result": "repair", "notes": "Replace belt"}


class Submitting(People):
    def setUp(self):
        self.create_people()
        self.job = self.work_order("Lift", self.technician)

    def send(self, command_id="cmd-1", *, actor=None, job=None, **options):
        """Every time with a context of its own, as after a restart of the app."""
        options = {"revision": "1", "data": REPAIR, "workspace": None, **options}
        ctx = self.command(
            actor or self.technician,
            "inspect",
            command_id,
            workspace=options["workspace"],
            **options.get("context", {}),
        )
        ctx = replace(ctx, command=replace(ctx.command, **options.get("command", {})))
        return submit_inspection(
            context=ctx,
            work_order_id=(job or self.job).pk,
            expected_revision=options["revision"],
            data=options["data"],
        )

    def assign(self, assignee, revision):
        assign(
            context=self.context(self.dispatcher),
            work_order=self.job,
            expected_revision=revision,
            assignee=assignee,
        )

    def review(self, approve):
        review(
            context=self.context(self.supervisor),
            work_order=self.job,
            expected_revision=2,
            approve=approve,
        )

    def assertAccepted(self, answer):
        self.assertEqual(answer["status"], "accepted", answer)

    def assertRefused(self, answer, code):
        # Nothing about the job, a receipt or an inspection.
        self.assertEqual(answer, {"status": "refused", "code": code})

    def assertSaved(self, number, revision=None):
        self.assertEqual(Inspection.objects.count(), number)
        self.assertEqual(InspectionReceipt.objects.count(), number)
        order = WorkOrder.objects.get(pk=self.job.pk)
        self.assertEqual(order.revision, revision or number + 1)


class RetryTests(Submitting, TestCase):
    def test_the_answer(self):
        answer = self.send()
        inspection = Inspection.objects.get()
        self.assertEqual(
            answer,
            {
                "command_id": "cmd-1",
                "status": "accepted",
                "inspection": str(inspection.pk),
                "received_at": "2026-12-28T12:00:00+00:00",
            },
        )
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, WorkOrder.Status.AWAITING_REVIEW)
        self.assertSaved(1)

    def test_the_same_again(self):
        first = self.send()
        again = self.send(
            context={"correlation_id": "call-2"},
            command={"received_at": NOON + timedelta(hours=1)},
        )
        self.assertEqual(again, first)
        self.assertSaved(1)

    def test_the_same_again_when_the_job_has_moved_on(self):
        first = self.send()
        self.review(approve=True)
        self.assertEqual(self.send(), first)
        self.assertSaved(1, revision=3)

    def test_the_same_again_when_the_job_is_open_again(self):
        first = self.send()
        self.review(approve=False)
        self.assertEqual(self.send(), first)
        self.assertSaved(1, revision=3)
        self.assertAccepted(self.send("cmd-2", revision="3"))
        self.assertSaved(2, revision=4)

    def test_what_counts_as_the_same(self):
        """A form makes the same of no notes and of empty ones, and so does the service."""
        first = self.send(data={"result": "pass"})
        for data in [
            {"result": "pass", "notes": ""},
            {"result": "pass", "notes": "  "},
            {"result": "pass", "notes": None},
        ]:
            with self.subTest(data):
                self.assertEqual(self.send(data=data), first)
        self.assertEqual(self.send(data={"result": "pass"}, revision=1), first)

    def test_the_same_id_for_something_else(self):
        other = self.work_order("Pump", self.technician)
        self.send()
        for change in [
            {"data": {"result": "pass"}},
            {"data": {**REPAIR, "notes": "Replace motor"}},
            {"data": {"result": "repair"}},
            {"data": {**REPAIR, "signature": "Tess"}},
            {"data": {}},
            {"data": None},
            {"data": "pass"},
            {"revision": "2"},
            {"revision": None},
            {"job": other},
            {"command": {"version": 2}},
            {"command": {"operation": "review"}},
        ]:
            with self.subTest(change):
                self.assertRefused(self.send(**change), "command_reused")
        self.assertSaved(1)

    def test_a_new_id_with_the_old_revision(self):
        self.send()
        self.assertRefused(self.send("cmd-2"), "conflict")
        # And with the new one it's no longer open.
        self.assertRefused(self.send("cmd-2", revision="2"), "forbidden")
        self.assertSaved(1)

    def test_a_refusal_leaves_the_id_free(self):
        answer = self.send(data={"result": "repair"})
        self.assertEqual((answer["status"], answer["code"]), ("refused", "invalid"))
        self.assertEqual(answer["fields"]["notes"][0]["code"], "required")
        self.assertRefused(self.send(revision="7"), "conflict")
        self.assertRefused(self.send(command={"version": 2}), "unsupported_version")
        self.assertRefused(self.send(command={"operation": "review"}), "unavailable")
        self.assertSaved(0)
        self.assertAccepted(self.send())
        self.assertSaved(1)


class DisclosureTests(Submitting, TestCase):
    """Who gets to see that something was done."""

    def test_after_it_was_assigned_to_someone_else(self):
        first = self.send()
        self.review(approve=False)
        self.assign(self.other_technician, revision=3)
        self.assertRefused(self.send(), "unavailable")
        # Also not that the id was used.
        self.assertRefused(self.send(data={"result": "pass"}), "unavailable")
        # The new one has another identity, and a job that's still to do.
        self.assertRefused(self.send(actor=self.other_technician), "conflict")
        self.assign(self.technician, revision=4)
        self.assertEqual(self.send(), first)
        self.assertSaved(1, revision=5)

    def test_someone_who_may_not_be_here_any_more(self):
        self.send()
        member = Membership.objects.filter(user=self.technician)
        user = type(self.technician).objects.filter(pk=self.technician.pk)
        for name, change in {
            "membership": member.delete,
            "account": lambda: user.update(is_active=False),
        }.items():
            with self.subTest(name), transaction.atomic():
                change()
                self.assertRefused(self.send(), "unavailable")
                self.assertRefused(self.send("cmd-2"), "unavailable")
                transaction.set_rollback(True)
        self.assertSaved(1)

    def test_the_same_id_from_others(self):
        self.send()
        Membership.objects.create(
            user=self.technician, workspace=self.south, role=Membership.Role.TECHNICIAN
        )
        self.assertRefused(self.send(workspace=self.south), "unavailable")
        for actor in [self.supervisor, self.other_technician, self.outsider]:
            with self.subTest(actor):
                self.assertRefused(self.send(actor=actor), "unavailable")
        # The same key, and not a user of this site.
        for change in [{"issuer": "elsewhere"}, {"kind": "device"}]:
            actor = replace(self.ref(self.technician), **change)
            with self.subTest(change):
                self.assertRefused(self.send(actor=actor), "unavailable")
                ctx = self.command(actor, "inspect", "cmd-1")
                self.assertFalse(InspectionReceipt.objects.of(ctx).exists())
        self.assertSaved(1)

    def test_the_same_id_in_two_workspaces(self):
        Membership.objects.create(
            user=self.technician, workspace=self.south, role=Membership.Role.TECHNICIAN
        )
        crane = self.work_order("Crane", self.technician, workspace=self.south)
        first = self.send()
        second = self.send(job=crane, workspace=self.south)
        self.assertAccepted(second)
        self.assertNotEqual(first["inspection"], second["inspection"])
        self.assertSaved(2, revision=2)

    def test_two_people_with_the_same_id(self):
        other = self.work_order("Pump", self.other_technician)
        first = self.send()
        second = self.send(actor=self.other_technician, job=other)
        self.assertAccepted(second)
        self.assertNotEqual(first["inspection"], second["inspection"])
        self.assertSaved(2, revision=2)

    def test_the_answer_and_the_logs_have_nothing_private(self):
        with self.assertLogs(level="DEBUG") as logs:
            data = {"result": "repair", "notes": SENTINEL}
            answers = [self.send(data=data), self.send(data=data), self.send()]
        self.assertEqual(
            set(answers[0]), {"command_id", "status", "inspection", "received_at"}
        )
        self.assertNotIn(SENTINEL, str(answers))
        self.assertNotIn(SENTINEL, str([vars(record) for record in logs.records]))


class AtomicTests(Submitting, TestCase):
    def test_nothing_is_left_when_it_fails_before_the_commit(self):
        def fail(**options):
            self.assertSaved(1)
            raise RuntimeError

        post_save.connect(fail, sender=InspectionReceipt)
        try:
            with self.assertRaises(RuntimeError):
                self.send()
        finally:
            post_save.disconnect(fail, sender=InspectionReceipt)
        self.assertSaved(0)
        self.assertAccepted(self.send())

    def test_nothing_is_left_when_the_receipt_is_refused(self):
        """By the database, for a reason that isn't the same command from before."""
        create = "workorders.submissions.InspectionReceipt.objects.create"
        with (
            mock.patch(create, side_effect=IntegrityError),
            self.assertRaises(IntegrityError),
        ):
            self.send()
        self.assertSaved(0)

    def test_the_database_refuses_a_second_receipt(self):
        self.send()
        receipt = InspectionReceipt.objects.get()
        receipt.pk = None
        with self.assertRaises(IntegrityError), transaction.atomic():
            receipt.save(force_insert=True)
        # No request had to be made up for it.
        self.assertEqual(MaintenanceRequest.objects.count(), 0)


class LostAnswerTests(Submitting, TransactionTestCase):
    def test_what_is_committed_is_found_again(self):
        self.send()  # Nobody hears the answer.
        connection.close()
        self.assertSaved(1)
        inspection = Inspection.objects.get()
        self.assertEqual(self.send()["inspection"], str(inspection.pk))
        self.assertSaved(1)


@unittest.skipUnless(connection.vendor == "postgresql", "Needs PostgreSQL")
class RaceTests(Submitting, Races, TransactionTestCase):
    def without_the_lock(self):
        """Then the copies don't wait for each other before they look for a receipt."""
        patched = mock.patch("workorders.submissions.lock_authority")
        patched.start()
        self.addCleanup(patched.stop)

    def twice(self, *second):
        answers = []
        answers.append(
            self.race(lambda: answers.append(self.send()), *(second or [self.send]))
        )
        return answers

    def test_two_copies(self):
        first, second = self.twice()
        self.assertAccepted(first)
        self.assertEqual(first, second)
        self.assertSaved(1)

    def test_eight_copies(self):
        barrier = threading.Barrier(8)

        def send():
            barrier.wait(timeout=10)
            return self.send()

        with ThreadPoolExecutor(8) as pool:
            results = [pool.submit(in_thread(send)) for _ in range(8)]
            answers = [result.result(timeout=20) for result in results]
        self.assertAccepted(answers[0])
        self.assertEqual(answers, [answers[0]] * 8)
        self.assertSaved(1)

    def test_a_copy_that_saw_no_receipt_at_first(self):
        # It waits for the job, which has another revision then.
        self.without_the_lock()
        first, second = self.twice()
        self.assertAccepted(first)
        self.assertEqual(first, second)
        self.assertSaved(1)

    def test_the_same_id_for_two_jobs(self):
        other = self.work_order("Pump", self.technician)
        for prepare in [lambda: None, self.without_the_lock]:
            prepare()
            InspectionReceipt.objects.all().delete()
            Inspection.objects.all().delete()
            WorkOrder.objects.update(status=WorkOrder.Status.OPEN, revision=1)
            # Without the lock, only the constraint notices, after the second inspection.
            first, second = self.twice(lambda: self.send(job=other))
            self.assertAccepted(first)
            self.assertRefused(second, "command_reused")
            self.assertSaved(1)
            other.refresh_from_db()
            self.assertEqual((other.status, other.revision), (WorkOrder.Status.OPEN, 1))

    def revoke(self):
        Membership.objects.filter(user=self.technician).delete()

    def test_revoked_before_the_first_attempt(self):
        self.assertRefused(self.race(self.revoke, self.send), "unavailable")
        self.assertSaved(0)

    def test_revoked_before_a_retry(self):
        self.send()
        self.assertRefused(self.race(self.revoke, self.send), "unavailable")
        self.assertSaved(1)

    def test_revoked_while_it_is_being_saved(self):
        self.race(lambda: self.assertAccepted(self.send()), self.revoke)
        self.assertRefused(self.send(), "unavailable")
        self.assertSaved(1)

    def test_assigned_to_someone_else_before_the_first_attempt(self):
        answer = self.race(
            lambda: self.assign(self.other_technician, revision=1), self.send
        )
        self.assertRefused(answer, "unavailable")
        self.assertSaved(0, revision=2)
