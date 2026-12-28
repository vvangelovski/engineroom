"""
Someone loses the right to inspect at the very moment that they send an inspection from a page,
in both orders. ``Revoking`` has the tests, for any interface that can open and send the form.
"""

import unittest
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from django.db import connection, transaction
from django.test import Client, TransactionTestCase

from ..models import Inspection, Membership, WorkOrder
from ..services import assign
from .base import People
from .races import Races, in_thread

Role = Membership.Role
# What the person who gets the job afterwards is called.
NEXT = "someone-with-a-name"


class Revoking(People, Races):
    """
    ``interfaces`` are the names of those that ``send()`` knows. Each test gets new people and a
    new job for every interface, since the one before is used up.
    """

    interfaces = ()
    # The names of those for whoever has the job, and not for the office.
    assigned = ()

    def setUp(self):
        self.create_people()

    def send(self, interface, user, order):
        """Prepare a browser that's signed in, and return a function that sends the form."""
        raise NotImplementedError

    def each(self):
        for number, interface in enumerate(self.interfaces):
            role = Role.CONTRACTOR if interface in self.assigned else Role.SUPERVISOR
            for name, change in self.changes().items():
                user = self.person(f"{role}-{number}-{name}", self.north, role)
                self.prepare(user)
                assignee = user if interface in self.assigned else None
                order = self.work_order("Lift", assignee)
                send = self.send(interface, user, order)
                case = self.subTest(interface, change=name)
                yield case, order, send, partial(change, user)

    def prepare(self, user):
        """What else this person needs to get in."""

    def changes(self):
        """Every way to end it. The rows are those of ``lock_authority()``."""
        return {
            "membership": lambda user: Membership.objects.filter(user=user).delete(),
            "workspace": lambda user: Membership.objects.filter(user=user).update(
                workspace=self.south
            ),
            "account": lambda user: (
                type(user).objects.filter(pk=user.pk).update(is_active=False)
            ),
        }

    def assertOrder(self, order, *, inspections):
        self.assertEqual(
            Inspection.objects.filter(work_order=order).count(), inspections
        )
        revision = WorkOrder.objects.get(pk=order.pk).revision
        self.assertEqual(revision, 1 + inspections)

    def assertDone(self, response):
        self.assertEqual(response.status_code, 302, response.content)
        self.assertNotIn("login", response["Location"])

    def assertRefused(self, response):
        # Someone whose account is off isn't signed in at the next request.
        if response.status_code == 302:
            self.assertIn("login", response["Location"])
        else:
            self.assertIn(response.status_code, [403, 404, 422])

    def test_the_change_is_first(self):
        for case, order, send, change in self.each():
            with case:
                self.assertRefused(self.race(change, send))
                self.assertOrder(order, inspections=0)

    def test_the_write_is_first(self):
        for case, order, send, change in self.each():
            with case:
                self.race(lambda send=send: self.assertDone(send()), change)
                self.assertOrder(order, inspections=1)
                WorkOrder.objects.filter(pk=order.pk).update(
                    status="open", revision=1, assignment_number=2
                )
                # The same browser again, for the same job, with the form as it was.
                self.assertRefused(send())
                self.assertEqual(Inspection.objects.filter(work_order=order).count(), 1)

    def test_the_write_waits_for_the_job(self):
        """
        Its permission is final by then, so the change has to wait for it too. Otherwise the
        change is done first, and the inspection is saved all the same.
        """
        for case, order, send, change in self.each():
            with case:
                with ThreadPoolExecutor(2) as pool:
                    with transaction.atomic():
                        WorkOrder.objects.select_for_update().get(pk=order.pk)
                        write = pool.submit(in_thread(send))
                        self.wait_for_a_lock()
                        revoked = pool.submit(in_thread(change))
                        self.wait_for_blocked(2)
                        self.assertFalse(revoked.done())
                    self.assertDone(write.result(timeout=10))
                    revoked.result(timeout=10)
                self.assertOrder(order, inspections=1)

    def test_a_supervisor_who_becomes_a_technician(self):
        for interface in self.interfaces:
            if interface in self.assigned:
                continue
            with self.subTest(interface):
                user = self.person(f"boss-{interface}", self.north, Role.SUPERVISOR)
                self.prepare(user)
                order = self.work_order("Lift")
                send = self.send(interface, user, order)
                rows = Membership.objects.filter(user=user)
                response = self.race(
                    lambda r=rows: r.update(role=Role.TECHNICIAN), send
                )
                self.assertRefused(response)
                self.assertOrder(order, inspections=0)

    def test_the_job_goes_to_someone_else(self):
        """Whoever had it doesn't hear who has it now."""
        after = self.person(NEXT, self.north, Role.TECHNICIAN)
        for interface in self.assigned:
            with self.subTest(interface):
                user = self.person(f"had-{interface}", self.north, Role.CONTRACTOR)
                order = self.work_order("Lift", user)
                send = self.send(interface, user, order)

                def change(order=order):
                    assign(
                        context=self.context(self.dispatcher),
                        work_order=order,
                        expected_revision=1,
                        assignee=after,
                    )

                response = self.race(change, send)
                self.assertRefused(response)
                self.assertNotIn(NEXT, response.content.decode())
                self.assertEqual(Inspection.objects.count(), 0)


@unittest.skipUnless(connection.vendor == "postgresql", "Needs PostgreSQL")
class PageTests(Revoking, TransactionTestCase):
    """The pages in plain Django, and those with Engineroom."""

    interfaces = (
        "before/staff",
        "before/contractor",
        "after/staff",
        "after/contractor",
    )
    assigned = ("before/contractor", "after/contractor")

    def send(self, interface, user, order):
        browser = Client()
        browser.force_login(user)
        url = f"/{interface}/north/{order.pk}/"
        self.assertContains(browser.get(url), 'name="revision" value="1"')
        data = {"result": "pass", "notes": "", "revision": "1"}
        return lambda: browser.post(url, data)
