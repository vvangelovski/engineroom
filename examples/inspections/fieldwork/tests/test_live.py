"""The walkthrough of the demo over a real connection on this computer. It isn't a phone."""

from workorders.models import Inspection

from .walkthrough import LiveCase, walk


class LiveTests(LiveCase):
    def test_from_an_empty_queue_to_an_inspection(self):
        shown = []
        exchanged = walk(self, self.live_server_url, shown.append)
        text = "\n".join(shown)
        for line in [
            "Refused: not_allowed",
            "Your jobs: 0 records",
            "Known in advance: Record an inspection",
            "Result (required): Pass, Needs repair\n",
            "Result (required): Pass, Needs repair, Unable to access\n",
            "Refused: invalid_answers {'notes': ['Explain what was in the way.']}",
            "accepted, revision 3",
            "The same receipt: True",
        ]:
            self.assertIn(line, text)
        self.assertEqual(Inspection.objects.get().result, "no_access")
        statuses = [status for *_, status, _ in exchanged if status != 200]
        self.assertEqual(statuses, [403, 422])
