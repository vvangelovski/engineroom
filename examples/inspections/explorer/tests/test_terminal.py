"""Whole conversations, through the real server and JSON both ways."""

import io
from unittest import mock

from django.test import SimpleTestCase, TestCase
from workorders.models import (
    Inspection,
    MaintenanceRequest,
    Membership,
    Receipt,
    WorkOrder,
)
from workorders.services import record_inspection
from workorders.tests.base import SENTINEL, leaking

from ..catalog import CATALOG
from ..client import Client
from ..terminal import Terminal
from .base import ExplorerCase
from .definitions import second_version, third_result, visits
from .test_client import FakeServer, example


class Script:
    """
    What someone types, line by line. A function in between is what happens elsewhere before
    they type the next one. In the end they close the terminal.
    """

    def __init__(self, steps, output):
        self.steps, self.output = list(steps), output

    def readline(self):
        while self.steps:
            step = self.steps.pop(0)
            if callable(step):
                step()
                continue
            self.output.write(f"{step}\n")
            return f"{step}\n"
        return ""


def talk(send, *steps):
    output = io.StringIO()
    script = Script(steps, output)
    Terminal(Client(send), script, output).run()
    if script.steps:
        raise AssertionError(f"It stopped before {script.steps}:\n{output.getvalue()}")
    return output.getvalue()


class ConversationTests(ExplorerCase, TestCase):
    def setUp(self):
        super().setUp()
        self.job = self.work_order("Lift")

    def talk(self, *steps, catalog=CATALOG):
        return talk(self.host(self.technician, catalog=catalog).handle, *steps)

    def assertInspections(self, number):
        self.assertEqual(Inspection.objects.count(), number)
        self.job.refresh_from_db()

    def assertInOrder(self, text, *parts):
        place = 0
        for part in parts:
            found = text.find(part, place)
            self.assertGreaterEqual(found, 0, f"No {part!r} after {place} in:\n{text}")
            place = found + len(part)

    # Everything in one go, which is what this is for

    def play(self, catalog, *answers):
        return self.talk(
            "1",
            lambda: self.give(self.job, self.technician),
            "r",
            "1",
            "1",
            *answers,
            catalog=catalog,
        )

    def test_from_an_empty_queue_to_an_inspection(self):
        shown = self.play(CATALOG, "2", "", "y", "", "New belt", "y")
        self.assertInOrder(
            shown,
            "Your jobs",
            "Nothing here now.",
            "Lift",
            "Record an inspection",
            "Pass",
            "Needs repair",
            "Notes: Describe the repair.",
            "Saved.",
            "Result: Needs repair",
            "Awaiting Review",
        )
        self.assertNotIn("Unable to access", shown)
        self.assertInspections(1)
        self.assertEqual(Inspection.objects.get().notes, "New belt")
        # One for the assignment, and one for the inspection.
        self.assertEqual(self.job.revision, 3)

    def test_the_same_client_after_the_form_changed(self):
        with third_result() as catalog:
            shown = self.play(catalog, "3", "", "y", "", "Locked", "y")
        self.assertInOrder(
            shown,
            "Nothing here now.",
            "Unable to access",
            "Notes: Explain what was in the way.",
            "Saved.",
            "Result: Unable to access",
        )
        self.assertInspections(1)
        self.assertEqual(Inspection.objects.get().result, "no_access")
        self.assertEqual(self.job.revision, 3)

    def test_a_new_operation(self):
        """Every type, with the values that are easily lost: zero, no and nothing."""
        self.give(self.job, self.technician)
        saved = []
        self.talk("1", "1", "2", "0", "n", "", "1", "", "y", catalog=visits(saved))
        self.assertEqual(
            saved,
            [
                {
                    "hours": 0,
                    "finished": False,
                    "next_visit": None,
                    "parts": "0",
                    "remark": "",
                }
            ],
        )
        saved.clear()
        shown = self.talk(
            *["1", "1", "2", "13", "y", "2026-12-31", "2", "Fine", "y"],
            # Only the first one is wrong. The date is taken back.
            *["12", "", "/clear", "", "", "y"],
            catalog=visits(saved),
        )
        self.assertIn("Hours spent: Ensure this value is less than", shown)
        self.assertEqual(
            saved,
            [
                {
                    "hours": 12,
                    "finished": True,
                    "next_visit": None,
                    "parts": "belt",
                    "remark": "Fine",
                }
            ],
        )

    def test_another_resource(self):
        asset = self.order.asset
        acme = self.client_of(asset)
        host = self.host(acme, grant=self.grant(acme, self.supervisor, asset))
        shown = talk(host.handle, "1", "1", "1", "", "y", "It leaks", "y")
        self.assertInOrder(
            shown,
            "Equipment to request service for",
            "Boiler",
            "Request service",
            "Summary: This field is required.",
            "Saved.",
            "Request: ",
        )
        self.assertEqual(MaintenanceRequest.objects.get().reason, "It leaks")
        self.assertEqual(Receipt.objects.count(), 1)

    def test_someone_who_finds_nothing(self):
        shown = talk(self.host(self.outsider).handle, "r", "q")
        self.assertIn("There's nothing here for you.", shown)
        self.assertNotIn("jobs", shown)

    # What changes between showing the form and sending it

    def send_after(self, change, *more, catalog=CATALOG):
        self.give(self.job, self.technician)
        return self.talk(
            "1", "1", "1", "2", "New belt", change, "y", *more, catalog=catalog
        )

    def test_the_job_has_changed(self):
        def change():
            WorkOrder.objects.filter(pk=self.job.pk).update(due_at="2027-02-01T09:00Z")
            self.give(self.job, self.technician)

        shown = self.send_after(change, "y", "", "")
        # They see what it's like now, and not only that it's different.
        self.assertInOrder(
            shown,
            "It has changed",
            "Due: 2027-02-01",
            "Nothing was sent again",
            "Record an inspection",
        )
        # The answers are there, and nobody has sent them.
        self.assertIn("[Needs repair]", shown)
        self.assertIn("[New belt]", shown)
        self.assertInspections(0)
        shown = self.send_after(
            lambda: self.give(self.job, self.technician), "y", "", "", "y"
        )
        self.assertIn("Saved.", shown)
        self.assertInspections(1)
        self.assertEqual(Inspection.objects.get().notes, "New belt")

    def test_not_refreshing(self):
        shown = self.send_after(lambda: self.give(self.job, self.technician), "n")
        self.assertNotIn("Saved.", shown)
        self.assertInspections(0)

    def test_the_job_was_done_by_someone_else(self):
        def done():
            self.job.refresh_from_db()
            record_inspection(
                context=self.context(self.supervisor),
                work_order=self.job,
                expected_revision=self.job.revision,
                result="pass",
            )

        shown = self.send_after(done, "y")
        self.assertInOrder(shown, "It has changed", "can't be done here any more")
        self.assertEqual(Inspection.objects.get().result, "pass")

    def losing_the_first(self, host):
        """Every write is done, and nobody hears of the first one."""
        lost = []

        def send(raw):
            answer = host.handle(raw)
            if '"execute"' in raw and not lost:
                lost.append(answer)
                raise ConnectionError
            return answer

        return send

    def test_an_answer_that_got_lost(self):
        """An asset has receipts to look at, and a job has its revision."""
        asset = self.order.asset
        acme = self.client_of(asset)
        host = self.host(acme, grant=self.grant(acme, self.supervisor, asset))
        steps = ["1", "1", "1", "It leaks", "y", "s"]
        self.assertIn("Saved.", talk(self.losing_the_first(host), *steps))
        self.assertEqual(MaintenanceRequest.objects.count(), 1)

        self.give(self.job, self.technician)
        host = self.host(self.technician)
        steps = ["1", "1", "1", "1", "", "y", "s", "y"]
        shown = talk(self.losing_the_first(host), *steps)
        self.assertInOrder(
            shown,
            "may have been saved",
            "It has changed since you opened it. That can be what you sent before.",
            "can't be done here any more",
            "Status: Awaiting Review",
        )
        self.assertInspections(1)

    def test_no_access_any_more(self):
        membership = Membership.objects.filter(user=self.technician)
        for change in [
            lambda: self.give(self.job, self.contractor),
            lambda: membership.delete(),
        ]:
            shown = self.send_after(change)
            _, after = shown.split("Send it?", 1)
            # Once, and not again for every screen on the way back.
            self.assertEqual(after.count("isn't available to you"), 1)
            self.assertNotIn("Refresh", after)
            self.assertNotIn("New belt", after)
            self.assertInspections(0)

    def test_the_access_ends_before_the_refresh(self):
        def twice():
            self.give(self.job, self.technician)

        shown = self.send_after(
            twice, lambda: self.give(self.job, self.contractor), "y"
        )
        _, after = shown.split("Refresh it?", 1)
        self.assertIn("isn't available to you", after)
        self.assertNotIn("New belt", after)
        self.assertInspections(0)

    def test_the_version_is_gone(self):
        """The server is updated while the form is open."""
        self.give(self.job, self.technician)
        host = self.host(self.technician)

        def update():
            host.catalog = second_version()

        shown = talk(
            host.handle, "1", "1", "1", "2", "New belt", update, "y", "y", "/cancel"
        )
        self.assertInOrder(shown, "doesn't take version 1", "Record an inspection")
        _, after = shown.split("Refresh it?", 1)
        self.assertNotIn("New belt", after)
        self.assertInspections(0)

    # The rest

    def test_leaving(self):
        self.give(self.job, self.technician)
        for steps in [
            ["1", "1", "1", "/cancel", "b", "b", "q"],
            ["1", "1", "1", "1", "", "n", "q"],
            # The terminal is closed before the answer to the last question.
            ["1", "1", "1", "1", ""],
        ]:
            with self.subTest(steps):
                self.talk(*steps)
                self.assertInspections(0)

    def test_typing_mistakes(self):
        self.give(self.job, self.technician)
        shown = self.talk("7", "x", "", "1", "1", "1", "9", "1", "", "maybe", "y")
        self.assertIn("Choose one of the numbers.", shown)
        self.assertInspections(1)

    def test_pages(self):
        for number in range(26):
            self.work_order(f"Pump {number}", self.technician)
        shown = self.talk("1", "n", "p", "n", "1")
        self.assertInOrder(shown, "page 1 of 2", "page 2 of 2", "page 1 of 2")
        self.assertEqual(shown.count("Pump 25"), 3)

    def test_a_page_that_is_gone(self):
        for number in range(26):
            self.work_order(f"Pump {number}", self.technician)

        def fewer():
            WorkOrder.objects.filter(asset__label="Pump 25").delete()

        shown = self.talk("1", "n", fewer, "r")
        self.assertInOrder(shown, "page 2 of 2", "There's no such page.", "page 1 of 1")

    def test_zero_and_no_are_shown(self):
        self.give(self.job, self.technician)
        steps = ["1", "1", "2", "0", "n", "2026-12-31", "1", "x" * 21, "y"]
        shown = self.talk(*steps, catalog=visits([]))
        self.assertIn("Remark: Ensure this value has at most 20", shown)
        self.assertIn("Hours spent (required, at least 0, at most 12, a whole", shown)
        self.assertIn("whole number) [0]: ", shown)
        shown = self.talk(*steps, "", "", "", "", catalog=visits([]))
        self.assertIn("(y or n) [no]: ", shown)
        self.assertIn("[2026-12-31]: ", shown)
        self.assertIn("[None]: ", shown)

    def test_nothing_private_is_shown(self):
        self.give(self.job, self.technician)
        with (
            self.assertLogs(level="DEBUG") as logs,
            mock.patch(
                "workorders.operations.record_inspection", leaking(record_inspection)
            ),
        ):
            shown = self.talk("1", "1", "1", "1", "", "y")
        self.assertIn("Saved.", shown)
        self.assertNotIn(SENTINEL, shown + "\n".join(logs.output))
        self.assertInspections(1)


class WithoutServerTests(SimpleTestCase):
    """For what the real one doesn't do."""

    def talk(self, answers, *steps):
        self.server = FakeServer(
            example("discover"), example("list"), example("get"), *answers
        )
        return talk(self.server, "1", "1", "1", *steps)

    def test_a_required_type_that_is_unknown(self):
        opened = example("get")
        opened["record"]["operations"][0]["inputs"][0]["type"] = "signature"
        self.server = FakeServer(example("discover"), example("list"), opened, opened)
        shown = talk(self.server, "1", "1", "1")
        self.assertIn("Result (signature)", shown)
        self.assertIn("Nothing was sent", shown)
        actions = [message["action"] for message in self.server.messages]
        self.assertNotIn("execute", actions)

    def test_an_optional_one(self):
        opened = example("get")
        opened["record"]["operations"][0]["inputs"][1]["type"] = "signature"
        server = FakeServer(example("discover"), example("list"), opened)
        shown = talk(server, "1", "1", "1", "1")
        self.assertIn("Notes can't be asked here, and is left out.", shown)

    def test_values_that_look_like_nothing(self):
        opened = example("get")
        values = {"asset_label": 0, "due_at": False, "status_label": None}
        opened["record"]["values"] = values
        server = FakeServer(example("discover"), example("list"), opened)
        shown = talk(server, "1", "1")
        for line in ["Asset: 0", "Due: no", "Status: -"]:
            self.assertIn(line, shown)

    def test_no_answer(self):
        shown = self.talk(
            [ConnectionError(), example("execute"), example("get")],
            *["1", "", "y", "s"],
        )
        self.assertIn("may have been saved", shown)
        self.assertIn("Saved.", shown)
        first, second = self.server.messages[3:5]
        self.assertEqual(first, second)

    def test_a_command_that_was_used(self):
        refused = {"format": 1, "status": "refused", "code": "command_reused"}
        shown = self.talk(
            [refused, example("execute"), example("get")], "1", "", "y", "", "", "y"
        )
        self.assertNotIn("Refresh", shown)
        self.assertIn("Saved.", shown)
        first, second = self.server.messages[3:5]
        self.assertNotEqual(first["command_id"], second["command_id"])

    def test_nobody_is_there(self):
        server = FakeServer(ConnectionError(), example("discover"))
        shown = talk(server, "r", "q")
        self.assertIn("No answer", shown)
        self.assertIn("Your jobs", shown)

    def test_texts_cannot_control_the_terminal(self):
        listed = example("list")
        listed["records"][0]["values"]["asset_label"] = "Lift\x1b[2J\nSaved."
        server = FakeServer(example("discover"), listed)
        shown = talk(server, "1", "q")
        self.assertNotIn("\x1b", shown)
        self.assertNotIn("\nSaved.", shown)
