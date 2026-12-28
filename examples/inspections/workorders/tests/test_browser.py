"""
The same tests for the callers in plain Django and for those that use Engineroom, because
nobody should notice the difference.
"""

from unittest import mock

from django.contrib.messages import get_messages
from django.test import TestCase

from ..models import Inspection, check_notes
from ..services import assign
from .base import People


class CallerTests(People):
    base = None

    def setUp(self):
        self.create_people()
        self.boiler = self.order
        self.lift = self.work_order("Lift", self.technician)
        self.crane = self.work_order("Crane", workspace=self.south)

    def url(self, interface, order=None, workspace="north"):
        url = f"/{self.base}/{interface}/{workspace}/"
        return f"{url}{order.pk}/" if order else url

    def get(self, user, *args, **kwargs):
        self.client.force_login(user)
        return self.client.get(self.url(*args, **kwargs))

    def post(self, user, interface, order, revision="1", **data):
        self.client.force_login(user)
        return self.client.post(
            self.url(interface, order),
            {"result": "pass", "notes": "", "revision": revision, **data},
        )

    def assertNothingSaved(self):
        self.assertEqual(Inspection.objects.count(), 0)

    # What each sees

    def test_staff_see_the_workspace_and_who_is_assigned(self):
        response = self.get(self.supervisor, "staff")
        self.assertContains(response, "Boiler")
        self.assertContains(response, "cora")
        self.assertContains(response, "Lift")
        self.assertNotContains(response, "Crane")
        self.assertContains(response, ">Inspect</a>", count=2)

    def test_a_dispatcher_sees_them_without_a_button(self):
        response = self.get(self.dispatcher, "staff")
        self.assertContains(response, "Boiler")
        self.assertNotContains(response, ">Inspect</a>")

    def test_a_contractor_sees_their_own(self):
        response = self.get(self.contractor, "contractor")
        self.assertContains(response, "Boiler")
        self.assertNotContains(response, "Lift")
        self.assertContains(response, ">Inspect</a>", count=1)

    def test_a_contractor_does_not_see_other_people(self):
        self.contractor.username = "someone-with-a-name"
        self.contractor.save()
        for order in [None, self.boiler]:
            response = self.get(self.contractor, "contractor", order)
            self.assertNotContains(response, "someone-with-a-name")

    def test_pages_of_others(self):
        for user, args in [
            (self.contractor, ("staff",)),
            (self.supervisor, ("contractor",)),
            (self.outsider, ("staff",)),
            (self.outsider, ("staff", self.boiler)),
            (self.contractor, ("contractor", self.lift)),
            (self.supervisor, ("staff", self.crane)),
        ]:
            with self.subTest(user=user, args=args):
                self.assertEqual(self.get(user, *args).status_code, 404)

    def test_signed_out(self):
        response = self.client.get(self.url("staff"))
        self.assertRedirects(response, f"/login/?next={self.url('staff')}")

    def test_a_page_that_is_not_there(self):
        self.client.force_login(self.supervisor)
        for page in ["2", "last"]:
            response = self.client.get(self.url("staff"), {"page": page})
            self.assertEqual(response.status_code, 404)

    def test_the_list_takes_as_many_queries_for_many(self):
        def count():
            # The session, the user, the workspace, the number of pages and the page.
            with self.assertNumQueries(5):
                self.client.get(self.url("staff"))

        self.client.force_login(self.supervisor)
        count()
        for number in range(20):
            self.work_order(f"Pump {number}", self.technician)
        count()

    # What each can do

    def test_an_inspection_from_each_interface_is_stored_alike(self):
        for user, interface, order in [
            (self.supervisor, "staff", self.lift),
            (self.contractor, "contractor", self.boiler),
        ]:
            with self.subTest(interface):
                self.assertContains(self.get(user, interface, order), 'name="result"')
                response = self.post(
                    user, interface, order, result="repair", notes="Replace belt"
                )
                self.assertRedirects(response, self.url(interface))
                inspection = order.inspections.get()
                self.assertEqual(inspection.result, "repair")
                self.assertEqual(inspection.notes, "Replace belt")
                self.assertEqual(inspection.inspected_by, user)
                order.refresh_from_db()
                self.assertEqual((order.status, order.revision), ("awaiting_review", 2))

    def test_each_interface_has_its_own_words(self):
        response = self.post(self.supervisor, "staff", self.lift)
        self.assertEqual(
            [str(m) for m in get_messages(response.wsgi_request)],
            ["Inspection recorded."],
        )
        response = self.post(self.contractor, "contractor", self.boiler)
        self.assertIn(
            "Thank you, we have your inspection.",
            [str(m) for m in get_messages(response.wsgi_request)],
        )

    def test_a_repair_without_notes(self):
        for user, interface in [
            (self.supervisor, "staff"),
            (self.contractor, "contractor"),
        ]:
            with self.subTest(interface):
                response = self.post(user, interface, self.boiler, result="repair")
                self.assertContains(response, "Describe the repair.", status_code=422)
        self.assertNothingSaved()

    def test_a_dispatcher_can_not_inspect_by_address(self):
        self.assertEqual(
            self.get(self.dispatcher, "staff", self.boiler).status_code, 403
        )
        self.assertEqual(
            self.post(self.dispatcher, "staff", self.boiler).status_code, 403
        )
        self.assertNothingSaved()

    def test_a_change_in_the_meantime_keeps_the_answers(self):
        self.assign(self.contractor)
        response = self.post(
            self.contractor, "contractor", self.boiler, result="repair", notes="Belt"
        )
        self.assertContains(response, "has changed", status_code=409)
        self.assertContains(response, 'value="Belt"', status_code=409)
        self.assertNothingSaved()
        # The page has the new revision, so sending it again means they've looked.
        self.assertContains(response, 'name="revision" value="2"', status_code=409)

    def test_a_change_while_a_mistake_is_found(self):
        """The page with the mistake has the revision that they saw, and not the new one."""

        def check(result, notes):
            self.assign(self.contractor)
            check_notes(result, notes)

        with mock.patch("workorders.forms.check_notes", check):
            response = self.post(
                self.contractor, "contractor", self.boiler, result="repair"
            )
        self.assertContains(response, 'name="revision" value="1"', status_code=422)
        response = self.post(self.contractor, "contractor", self.boiler)
        self.assertContains(response, "has changed", status_code=409)

    def test_someone_else_was_first(self):
        self.post(self.contractor, "contractor", self.boiler)
        response = self.post(self.supervisor, "staff", self.boiler)
        self.assertContains(response, "has changed", status_code=409)
        self.assertNotContains(response, "<button>Save</button>", status_code=409)
        self.assertEqual(Inspection.objects.count(), 1)

    def test_assigned_to_someone_else_in_the_meantime(self):
        self.assign(self.technician)
        response = self.post(self.contractor, "contractor", self.boiler)
        self.assertEqual(response.status_code, 404)
        self.assertNothingSaved()

    def test_a_revision_that_is_missing(self):
        response = self.post(self.contractor, "contractor", self.boiler, revision="")
        self.assertEqual(response.status_code, 409)
        self.assertNothingSaved()

    def assign(self, assignee):
        assign(
            context=self.context(self.dispatcher),
            work_order=self.boiler,
            expected_revision=1,
            assignee=assignee,
        )


class BeforeTests(CallerTests, TestCase):
    base = "before"


class AfterTests(CallerTests, TestCase):
    base = "after"
