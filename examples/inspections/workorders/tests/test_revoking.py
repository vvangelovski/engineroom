"""
Taking a permission away at the very moment that it's used, in both orders. Each has a
connection of its own, and the second one is known to wait before the first one commits.
"""

import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest import mock

from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone

from engineroom import Status

from ..access import change_assets, revoke_grant
from ..models import (
    ApiClient,
    Asset,
    Contract,
    Device,
    MaintenanceRequest,
    Membership,
    Receipt,
)
from ..operations import faults, partner_requests
from .base import People
from .races import Races, in_thread

REFUSED = [Status.UNAVAILABLE, Status.FORBIDDEN]


@unittest.skipUnless(connection.vendor == "postgresql", "Needs PostgreSQL")
class RevokingTests(People, Races, TransactionTestCase):
    def setUp(self):
        self.create_people()
        self.boiler = self.order.asset

    # Every row that a permission depends on, and someone new for each

    def partner(self, name):
        user = self.person(f"user-{name}", self.north, Membership.Role.DISPATCHER)
        client = self.client_of(self.boiler, key=name)
        grant = self.grant(client, user, self.boiler)
        contract = client.contract_set.get()
        change = {
            "grant": lambda: revoke_grant(grant),
            "deleted grant": lambda: grant.delete(),
            "assets of the grant": lambda: change_assets(grant, []),
            "client": lambda: ApiClient.objects.filter(pk=client.pk).update(
                is_active=False
            ),
            "contract": lambda: Contract.objects.filter(pk=contract.pk).update(
                is_active=False
            ),
            "assets of the contract": lambda: change_assets(contract, []),
            "membership": lambda: Membership.objects.filter(user=user).delete(),
            "role": lambda: Membership.objects.filter(user=user).update(
                role=Membership.Role.TECHNICIAN
            ),
            "user": lambda: (
                type(user).objects.filter(pk=user.pk).update(is_active=False)
            ),
        }
        ctx = self.command(client, grant=grant)

        def write():
            return self.submit(
                partner_requests, ctx, self.boiler.pk, {"summary": "It leaks"}
            )

        return write, change

    def equipment(self, name):
        asset = self.work_order(name).asset
        device = self.device_on(asset, name)
        rows = Device.objects.filter(pk=device.pk)
        change = {
            "device": lambda: rows.update(is_active=False),
            "binding": lambda: rows.update(asset=self.boiler),
            "no binding": lambda: rows.update(asset=None),
        }
        ctx = self.command(device, "report_fault")

        def write():
            return self.submit(faults, ctx, asset.pk, {"fault_code": "jam"})

        return write, change

    def each(self):
        for make in [self.partner, self.equipment]:
            for name in make("names")[1]:
                write, changes = make(name)
                with self.subTest(name):
                    self.before = MaintenanceRequest.objects.count()
                    yield write, changes[name]

    def assertAdded(self, number):
        self.assertEqual(MaintenanceRequest.objects.count() - self.before, number)

    def test_the_change_is_first(self):
        for write, change in self.each():
            outcome = self.race(change, write)
            self.assertIn(outcome.status, REFUSED)
            self.assertIsNone(outcome.result)
            self.assertAdded(0)

    def test_the_write_is_first(self):
        for write, change in self.each():

            def first(write=write):
                self.assertTrue(write().ok)

            self.race(first, change)
            # The permission is gone now, and so is the receipt of what was done with it.
            outcome = write()
            self.assertIn(outcome.status, REFUSED)
            self.assertIsNone(outcome.result)
            self.assertAdded(1)

    def test_a_grant_that_expires_while_the_write_waits(self):
        """At the asset, after all rows of the permission are locked."""
        write, _ = self.partner("late")
        tomorrow = timezone.now() + timedelta(days=2)
        clock = mock.patch.object(timezone, "now", return_value=tomorrow)
        self.addCleanup(mock.patch.stopall)
        outcome = self.race(
            lambda: Asset.objects.select_for_update().get(pk=self.boiler.pk),
            write,
            meanwhile=clock.start,
        )
        self.assertIn(outcome.status, REFUSED)
        self.assertEqual(MaintenanceRequest.objects.count(), 0)

    # The same command more than once

    def at_once(self, calls):
        barrier = threading.Barrier(len(calls))

        def run(call):
            barrier.wait(timeout=10)
            return call()

        with ThreadPoolExecutor(len(calls)) as pool:
            results = [pool.submit(in_thread(run, call)) for call in calls]
            return [result.result(timeout=20) for result in results]

    def test_eight_copies(self):
        for write in [self.partner("a")[0], self.equipment("b")[0]]:
            Receipt.objects.all().delete()
            MaintenanceRequest.objects.all().delete()
            results = self.at_once([write] * 8)
            self.assertTrue(all(outcome.ok for outcome in results))
            self.assertEqual(len({outcome.result.pk for outcome in results}), 1)
            self.assertEqual(MaintenanceRequest.objects.count(), 1)
            self.assertEqual(Receipt.objects.count(), 1)

    def test_the_same_id_for_two_things(self):
        client = self.client_of(self.boiler, key="acme")
        ctx = self.command(
            client, grant=self.grant(client, self.supervisor, self.boiler)
        )

        def write(summary):
            return self.submit(
                partner_requests, ctx, self.boiler.pk, {"summary": summary}
            )

        results = self.at_once([lambda: write("It leaks"), lambda: write("It hisses")])
        self.assertEqual(
            sorted(outcome.status for outcome in results),
            [Status.CONFLICT, Status.OK],
        )
        self.assertEqual(MaintenanceRequest.objects.count(), 1)

    def test_two_faults_at_the_same_moment(self):
        asset = self.work_order("Press").asset
        devices = [self.device_on(asset, key) for key in "ab"]

        def write(device):
            ctx = self.command(device, "report_fault")
            return self.submit(faults, ctx, asset.pk, {"fault_code": "jam"})

        results = self.at_once([lambda d=device: write(d) for device in devices])
        self.assertEqual(
            sorted(outcome.result.effect for outcome in results), ["added", "opened"]
        )
        self.assertEqual(MaintenanceRequest.objects.count(), 1)
