import io
from unittest import mock

from django.conf import settings
from django.core.management import CommandError, call_command
from django.test import TestCase
from workorders.models import Inspection, Membership, WorkOrder

from .test_terminal import Script


def demo(action):
    call_command("explore_demo", action, stdout=io.StringIO())


class CommandTests(TestCase):
    def explore(self, profile, *steps):
        output = io.StringIO()
        with mock.patch("sys.stdin", Script(steps, output)):
            call_command("explore_operations", profile=profile, stdout=output)
        return output.getvalue()

    def test_the_whole_demo(self):
        demo("setup")
        shown = self.explore(
            "technician-demo",
            *["1", lambda: demo("assign"), "r", "1", "1", "1", "", "y", "q"],
        )
        self.assertIn("Nothing here now.", shown)
        self.assertIn("Saved.", shown)
        self.assertEqual(Inspection.objects.count(), 1)
        # Another one, for whoever tries it again.
        demo("assign")
        self.assertIn("Compressor", self.explore("technician-demo", "1"))
        jobs = WorkOrder.objects.filter(asset__label="Compressor")
        self.assertEqual(jobs.values_list("status").distinct().count(), 2)

    def test_what_changes_while_the_form_is_open(self):
        demo("setup")
        for action, message in [
            ("assign", "It has changed"),
            ("take-away", "isn't available"),
            ("leave", "isn't available"),
        ]:
            with self.subTest(action):
                demo("setup")
                demo("assign")
                steps = [
                    "1",
                    "1",
                    "1",
                    "1",
                    "",
                    lambda action=action: demo(action),
                    "y",
                ]
                self.assertIn(message, self.explore("technician-demo", *steps))
                self.assertEqual(Inspection.objects.count(), 0)

    def test_the_other_profiles(self):
        demo("setup")
        south = self.explore("south-technician-demo", "1")
        self.assertIn("Crane", south)
        self.assertNotIn("Compressor", south)
        self.assertIn("nothing here for you", self.explore("visitor-demo"))
        partner = self.explore("partner-demo", "1", "1", "1", "It squeaks", "y")
        self.assertIn("Saved.", partner)

    def test_setup_again_changes_nothing_but_the_membership(self):
        demo("setup")
        counts = (WorkOrder.objects.count(), Membership.objects.count())
        demo("leave")
        demo("setup")
        self.assertEqual(
            (WorkOrder.objects.count(), Membership.objects.count()), counts
        )

    def test_without_the_demo(self):
        for profile in ["technician-demo", "partner-demo"]:
            with self.assertRaisesMessage(CommandError, "explore_demo setup"):
                self.explore(profile)
        with self.assertRaises(CommandError):
            call_command("explore_operations", "--profile", "root")

    def test_only_where_the_settings_say_so(self):
        for missing in [False, True]:
            with self.settings(EXPLORER_DEMO=False):
                if missing:
                    del settings.EXPLORER_DEMO
                for call in [
                    lambda: demo("setup"),
                    lambda: self.explore("technician-demo"),
                ]:
                    with self.assertRaisesMessage(CommandError, "EXPLORER_DEMO"):
                        call()
