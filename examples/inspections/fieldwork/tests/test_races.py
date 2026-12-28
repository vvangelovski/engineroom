"""
Two interfaces, or a permission that ends, at the very moment that a command arrives. ``Revoking``
has some of the tests, for any interface.
"""

import unittest
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from django.db import connection, transaction
from django.test import TransactionTestCase
from fieldroom.models import Receipt
from workorders.models import Inspection, InspectionReceipt, Membership, WorkOrder
from workorders.operations import staff
from workorders.submissions import submit_inspection
from workorders.tests.races import Races, in_thread
from workorders.tests.test_revoking_inspections import Revoking

from engineroom import Status

from .base import FieldCase, command, inspect_path

Role = Membership.Role


@unittest.skipUnless(connection.vendor == "postgresql", "Needs PostgreSQL")
class CompetingTests(FieldCase, Races, TransactionTestCase):
    """Fieldroom against the interfaces that were here before, in both orders."""

    def setUp(self):
        super().setUp()
        self.job = self.work_order("Lift", self.technician)
        self.send = partial(
            self.ask, self.technician, "POST", inspect_path(self.job), command()
        )
        # So that the token is there before any thread.
        self.token(self.technician)

    def together(self, first, second):
        """Both start while the job is locked by somebody else, and go on at once."""
        with ThreadPoolExecutor(2) as pool:
            with transaction.atomic():
                WorkOrder.objects.select_for_update().get(pk=self.job.pk)
                one = pool.submit(in_thread(first))
                self.wait_for_blocked(1)
                two = pool.submit(in_thread(second))
                self.wait_for_blocked(2)
            return one.result(timeout=10), two.result(timeout=10)

    def by_the_office(self):
        return staff.execute(
            self.context(self.supervisor),
            self.job.pk,
            operation="inspect",
            version=1,
            expected_revision="1",
            data={"result": "pass"},
        )

    def by_the_same_technician(self):
        return submit_inspection(
            context=self.command(self.technician, "inspect", "cmd-1"),
            work_order_id=self.job.pk,
            expected_revision="1",
            data={"result": "pass"},
        )

    def test_the_office_is_first(self):
        answer = self.race(self.by_the_office, self.send)
        # There's nothing left to inspect, and Fieldroom asks that before the revision.
        self.assertCode(answer, "not_allowed")
        self.assertOrder(self.job, inspections=1, revision=2)
        self.assertEqual(Receipt.objects.count(), 0)

    def test_fieldroom_is_first(self):
        outcome = self.race(
            lambda: self.assertEqual(self.send()[0], 200), self.by_the_office
        )
        self.assertIs(outcome.status, Status.CONFLICT)
        self.assertOrder(self.job, inspections=1, revision=2)

    def test_the_same_technician_is_first_elsewhere(self):
        answer = self.race(self.by_the_same_technician, self.send)
        self.assertCode(answer, "not_allowed")
        self.assertOrder(self.job, inspections=1, revision=2)

    def test_the_same_technician_is_first_in_fieldroom(self):
        answer = self.race(
            lambda: self.assertEqual(self.send()[0], 200), self.by_the_same_technician
        )
        self.assertEqual(answer["code"], "conflict")
        self.assertOrder(self.job, inspections=1, revision=2)

    def test_the_same_technician_at_the_same_time(self):
        """
        Neither has begun when the other does. If the two took their locks in another order, each
        would wait for the other here, and PostgreSQL would stop one with an error.
        """
        for _ in range(3):
            with self.subTest():
                Receipt.objects.all().delete()
                InspectionReceipt.objects.all().delete()
                Inspection.objects.all().delete()
                WorkOrder.objects.filter(pk=self.job.pk).update(
                    status="open", revision=1
                )
                answers = self.together(self.send, self.by_the_same_technician)
                self.assertOrder(self.job, inspections=1, revision=2)
                native, other = answers
                won = [native[0] == 200, other["status"] == "accepted"]
                self.assertEqual(won.count(True), 1, answers)

    def test_two_copies_of_a_command(self):
        answers = []
        answers.append(self.race(lambda: answers.append(self.send()), self.send))
        first, second = answers
        self.assertEqual(first, second)
        self.assertEqual(first[0], 200)
        self.assertOrder(self.job, inspections=1, revision=2)

    def test_the_job_goes_to_someone_else(self):
        answer = self.race(
            lambda: self.give(self.job, self.other_technician), self.send
        )
        self.assertCode(answer, "not_found")
        self.assertNotIn("tom", str(answer))
        self.assertOrder(self.job, inspections=0, revision=2)

    def test_only_the_role_ends(self):
        """The gate of the app is asked with the lock on the membership, so it's final too."""
        rows = Membership.objects.filter(user=self.technician)
        answer = self.race(lambda: rows.update(role=Role.CONTRACTOR), self.send)
        self.assertCode(answer, "not_allowed")
        self.assertOrder(self.job, inspections=0, revision=1)


@unittest.skipUnless(connection.vendor == "postgresql", "Needs PostgreSQL")
class RevokingTests(FieldCase, Revoking, TransactionTestCase):
    """The tests are those of the pages, and the answers are looked at here."""

    interfaces = ("fieldroom",)
    assigned = ("fieldroom",)

    def assertOrder(self, order, *, inspections):
        super().assertOrder(order, inspections=inspections, revision=1 + inspections)

    def prepare(self, user):
        Membership.objects.filter(user=user).update(role=Role.TECHNICIAN)

    def send(self, interface, user, order):
        self.assertEqual(self.ask(user, "GET", "v1/manifest")[0], 200)
        body = command()

        def send():
            # A new command each time. A copy would only get the receipt.
            body["command_id"] = body["command_id"][:-1] + str(send.number)
            send.number += 1
            return self.ask(user, "POST", inspect_path(order), body)

        send.number = 0
        return send

    def assertDone(self, answer):
        self.assertEqual(answer[0], 200, answer)

    def assertRefused(self, answer):
        self.assertIn(answer[0], [401, 403, 404], answer)

    test_the_job_goes_to_someone_else = None
