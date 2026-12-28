"""
Sam in Backroom and Cora on the website, with the same job open. Both forms are read from the
pages before anything is sent, and each of them has a connection and a session of its own.
"""

import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from django.db import connection
from django.test import TestCase, TransactionTestCase
from workorders import services
from workorders.models import Inspection
from workorders.tests.races import Races, in_thread
from workorders.tests.test_revoking_inspections import Revoking

from .base import Rooms

NOTES = {"backroom": "Seen from the office", "website": "Seen on the roof"}


class Both(Rooms):
    def setUp(self):
        self.create_site()

    def open_both(self):
        """Functions that send the two forms, as they are now."""
        sam, cora = self.browser(self.supervisor), self.browser(self.contractor)
        backroom, form = self.open_backroom(sam)
        page, answers = self.open_page(cora)
        form["notes"] = NOTES["backroom"]
        answers["answer-notes"] = NOTES["website"]
        return {
            "backroom": lambda: sam.post(backroom, form),
            "website": lambda: cora.post(page, answers),
        }

    def assertWon(self, interface, response):
        self.assertEqual(response.status_code, 302, response.content)
        inspection = Inspection.objects.get()
        user = self.supervisor if interface == "backroom" else self.contractor
        self.assertEqual(inspection.inspected_by, user)
        self.assertEqual(inspection.notes, NOTES[interface])
        self.assertOrder(inspections=1, revision=2)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "awaiting_review")

    def assertLost(self, interface, response):
        """It says what happened, keeps the notes, and offers nothing to send."""
        status = 409 if interface == "backroom" else 422
        self.assertContains(
            response, "has changed since you opened it", status_code=status
        )
        self.assertContains(response, "be inspected any more", status_code=status)
        self.assertContains(response, NOTES[interface], status_code=status)
        self.assertNotContains(response, ">Save</button>", status_code=status)
        self.assertNotContains(response, ">Send</button>", status_code=status)
        (other,) = {*NOTES} - {interface}
        self.assertNotContains(response, NOTES[other], status_code=status)


class OneAfterTheOtherTests(Both, TestCase):
    def test_backroom_is_first(self):
        send = self.open_both()
        self.assertWon("backroom", send["backroom"]())
        self.assertLost("website", send["website"]())
        self.assertOrder(inspections=1, revision=2)

    def test_the_website_is_first(self):
        send = self.open_both()
        self.assertWon("website", send["website"]())
        self.assertLost("backroom", send["backroom"]())
        self.assertOrder(inspections=1, revision=2)


@unittest.skipUnless(connection.vendor == "postgresql", "Needs PostgreSQL")
class AtOnceTests(Both, Races, TransactionTestCase):
    def test_the_second_waits_for_the_first(self):
        for first, second in [("backroom", "website"), ("website", "backroom")]:
            with self.subTest(first=first):
                self.order = self.work_order("Pump", self.contractor)
                Inspection.objects.all().delete()
                send = self.open_both()

                def win(name=first, send=send):
                    self.assertWon(name, send[name]())

                lost = self.race(win, send[second])
                self.assertLost(second, lost)

    def test_both_at_once(self):
        """
        They meet when each has been told that it's allowed, and has yet to lock anything.
        Which one is first from there is up to PostgreSQL.
        """
        send = self.open_both()
        barrier = threading.Barrier(2)
        lock = services.lock

        def meet(*args):
            barrier.wait(timeout=10)
            return lock(*args)

        with mock.patch.object(services, "lock", meet), ThreadPoolExecutor(2) as pool:
            sent = {name: pool.submit(in_thread(call)) for name, call in send.items()}
            responses = {name: r.result(timeout=20) for name, r in sent.items()}
        won = [name for name, r in responses.items() if r.status_code == 302]
        self.assertEqual(len(won), 1, responses)
        for name, response in responses.items():
            (self.assertWon if name in won else self.assertLost)(name, response)


@unittest.skipUnless(connection.vendor == "postgresql", "Needs PostgreSQL")
class RevokingTests(Revoking, Rooms, TransactionTestCase):
    """The same tests as for the other pages."""

    interfaces = ("backroom", "website")
    assigned = ("website",)

    def setUp(self):
        self.create_site()

    def prepare(self, user):
        self.let_into_backroom(user)

    def send(self, interface, user, order):
        browser = self.browser(user)
        opened = {"backroom": self.open_backroom, "website": self.open_page}
        url, form = opened[interface](browser, order)
        return lambda: browser.post(url, form)
