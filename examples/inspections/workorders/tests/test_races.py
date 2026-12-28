"""
Two people at the same moment, each with a connection of their own. SQLite lets one of them
write at a time and has no row locks, so only PostgreSQL says something about those.
"""

import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from django.db import connection
from django.test import TransactionTestCase

from engineroom import Status

from ..models import Inspection, WorkOrder
from ..operations import contractor, staff
from ..services import assign
from .base import People
from .races import Races, in_thread


@unittest.skipUnless(connection.vendor == "postgresql", "Needs PostgreSQL")
class RaceTests(People, Races, TransactionTestCase):
    def setUp(self):
        self.create_people()

    def inspect(self, exposure, actor):
        return exposure.execute(
            self.context(actor),
            self.order.pk,
            operation="inspect",
            version=1,
            expected_revision="1",
            data={"result": "pass"},
        )

    def assertOrder(self, *, inspections, revision):
        self.assertEqual(Inspection.objects.count(), inspections)
        self.assertEqual(WorkOrder.objects.get(pk=self.order.pk).revision, revision)

    def assign(self, assignee):
        assign(
            context=self.context(self.dispatcher),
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
