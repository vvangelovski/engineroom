"""
Two people at the same moment, each with a connection of their own. SQLite lets one of them
write at a time and has no row locks, so only PostgreSQL says something about those.
"""

import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from django.db import connection, transaction
from django.test import TransactionTestCase

from engineroom import Context, Status

from ..models import Inspection, WorkOrder
from ..operations import contractor, staff
from ..services import assign
from .base import People


def in_thread(function, *args):
    def run():
        try:
            return function(*args)
        finally:
            connection.close()

    return run


@unittest.skipUnless(connection.vendor == "postgresql", "Needs PostgreSQL")
class RaceTests(People, TransactionTestCase):
    def setUp(self):
        self.create_people()

    def inspect(self, exposure, actor):
        return exposure.execute(
            Context(actor=actor, workspace=self.north),
            self.order.pk,
            operation="inspect",
            version=1,
            expected_revision="1",
            data={"result": "pass"},
        )

    def race(self, first, second, *args):
        """
        ``first`` changes the work order in an open transaction. ``second`` starts, reads what
        it was, and waits at the lock. Only then does the first one commit.
        """
        with ThreadPoolExecutor(1) as pool:
            with transaction.atomic():
                first()
                result = pool.submit(in_thread(second, *args))
                self.wait_for_a_lock()
            return result.result(timeout=10)

    def wait_for_a_lock(self):
        deadline = time.monotonic() + 10
        with connection.cursor() as cursor:
            while time.monotonic() < deadline:
                cursor.execute("SELECT count(*) FROM pg_locks WHERE NOT granted")
                if cursor.fetchone()[0]:
                    return
                time.sleep(0.02)
        self.fail("The second one doesn't wait for the first.")

    def assertOrder(self, *, inspections, revision):
        self.assertEqual(Inspection.objects.count(), inspections)
        self.assertEqual(WorkOrder.objects.get(pk=self.order.pk).revision, revision)

    def assign(self, assignee):
        assign(
            actor=self.dispatcher,
            workspace=self.north,
            work_order=self.order,
            expected_revision=1,
            assignee=assignee,
        )

    def test_two_inspections_from_two_interfaces(self):
        outcome = self.race(
            lambda: self.assertTrue(self.inspect(staff, self.supervisor).ok),
            self.inspect,
            contractor,
            self.contractor,
        )
        self.assertEqual(outcome.status, Status.CONFLICT)
        self.assertOrder(inspections=1, revision=2)

    def test_reassigned_while_the_inspection_is_on_its_way(self):
        outcome = self.race(
            lambda: self.assign(self.technician),
            self.inspect,
            contractor,
            self.contractor,
        )
        self.assertEqual(outcome, type(outcome)(Status.UNAVAILABLE))
        self.assertOrder(inspections=0, revision=2)

    def test_assigned_again_to_the_same_person(self):
        outcome = self.race(
            lambda: self.assign(self.contractor),
            self.inspect,
            contractor,
            self.contractor,
        )
        self.assertEqual(outcome.status, Status.CONFLICT)
        self.assertOrder(inspections=0, revision=2)

    def test_eight_at_once(self):
        barrier = threading.Barrier(8)

        def inspect():
            barrier.wait(timeout=10)
            return self.inspect(contractor, self.contractor)

        with ThreadPoolExecutor(8) as pool:
            results = [pool.submit(in_thread(inspect)) for _ in range(8)]
            statuses = sorted(r.result(timeout=20).status for r in results)
        self.assertEqual(statuses, [Status.CONFLICT] * 7 + [Status.OK])
        self.assertOrder(inspections=1, revision=2)
