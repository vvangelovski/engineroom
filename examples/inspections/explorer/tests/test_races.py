"""The right to inspect ends at the very moment that a client's message arrives."""

import json
import unittest
from functools import partial

from django.db import connection
from django.test import TransactionTestCase
from workorders.models import Membership
from workorders.tests.test_revoking_inspections import Revoking

from .base import ExplorerCase


@unittest.skipUnless(connection.vendor == "postgresql", "Needs PostgreSQL")
class ClientTests(ExplorerCase, Revoking, TransactionTestCase):
    """The tests are those of the pages, and the answers are looked at here."""

    interfaces = ("client",)
    assigned = ("client",)

    def prepare(self, user):
        Membership.objects.filter(user=user).update(role=Membership.Role.TECHNICIAN)

    def send(self, interface, user, order):
        host = self.host(user)
        found = self.ask(host, "get", resource="jobs", id=str(order.pk))
        self.assertEqual(found["record"]["operations"][0]["key"], "inspect")
        return partial(self.execute, host, order.pk)

    def assertDone(self, answer):
        self.assertEqual(answer["status"], "ok", answer)

    def assertRefused(self, answer, code="unavailable"):
        super().assertRefused(answer, code)

    def test_the_job_goes_to_someone_else(self):
        user = self.person("had-it", self.north, Membership.Role.TECHNICIAN)
        order = self.work_order("Lift", user)
        send = self.send("client", user, order)
        answer = self.race(lambda: self.give(order, self.other_technician), send)
        self.assertRefused(answer)
        self.assertNotIn(self.other_technician.username, json.dumps(answer))
