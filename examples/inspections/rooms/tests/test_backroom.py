"""Staff inspect from the list of work orders in Backroom."""

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from workorders.models import Membership
from workorders.services import assign

from .base import Rooms

LIST = "admin:workorders_workorder_changelist"


class BackroomTests(Rooms, TestCase):
    def setUp(self):
        self.create_site()
        self.lift = self.work_order("Lift", self.technician)
        self.crane = self.work_order("Crane", workspace=self.south)
        self.client = self.browser(self.supervisor)

    def test_the_list_has_the_workspace_and_a_button_for_each(self):
        response = self.client.get(reverse(LIST))
        self.assertContains(response, "Boiler")
        self.assertContains(response, "cora")
        self.assertNotContains(response, "Crane")
        self.assertContains(response, f"/row-action/inspect/{self.order.pk}/")
        self.assertContains(response, f"/row-action/inspect/{self.lift.pk}/")

    def test_a_dispatcher_has_no_button(self):
        response = self.browser(self.dispatcher).get(reverse(LIST))
        self.assertContains(response, "Boiler")
        self.assertNotContains(response, "/row-action/inspect/")

    def test_the_list_takes_as_many_queries_for_many(self):
        with CaptureQueriesContext(connection) as few:
            self.client.get(reverse(LIST))
        for number in range(20):
            self.work_order(f"Pump {number}", self.technician)
        with self.assertNumQueries(len(few)):
            self.client.get(reverse(LIST))

    def test_the_button_opens_the_form_and_saves_nothing(self):
        url = reverse(
            "admin:workorders_workorder_action", args=["row", "inspect", self.order.pk]
        )
        response = self.client.post(url)
        self.assertRedirects(response, self.backroom_url())
        self.assertNothingSaved()

    def test_an_inspection(self):
        url, form = self.open_backroom(self.client)
        response = self.client.post(url, {**form, "result": "repair", "notes": "Belt"})
        self.assertRedirects(response, reverse(LIST))
        self.assertEqual(
            [str(message) for message in get_messages(response.wsgi_request)],
            ["Inspection recorded."],
        )
        inspection = self.order.inspections.get()
        self.assertEqual(inspection.inspected_by, self.supervisor)
        self.assertEqual((inspection.result, inspection.notes), ("repair", "Belt"))
        self.assertOrder(inspections=1, revision=2)

    def test_a_repair_without_notes(self):
        url, form = self.open_backroom(self.client)
        response = self.client.post(url, {**form, "result": "repair"})
        self.assertContains(response, "Describe the repair.", status_code=422)
        self.assertNothingSaved()

    def test_a_change_in_the_meantime(self):
        url, form = self.open_backroom(self.client)
        assign(
            context=self.context(self.dispatcher),
            work_order=self.order,
            expected_revision=1,
            assignee=self.technician,
        )
        response = self.client.post(url, {**form, "notes": "All fine"})
        self.assertContains(response, "has changed", status_code=409)
        self.assertContains(response, 'value="All fine"', status_code=409)
        self.assertContains(response, 'name="revision" value="2"', status_code=409)
        self.assertOrder(inspections=0, revision=2)

    # Who gets in

    def assertClosed(self, user, status, order=None):
        browser = self.browser(user)
        url = self.backroom_url(order)
        data = {"result": "pass", "notes": "", "revision": "1"}
        for response in [browser.get(url), browser.post(url, data)]:
            self.assertEqual(response.status_code, status)
            self.assertNotContains(response, "Boiler", status_code=status)
        self.assertNothingSaved()

    def test_someone_who_may_only_look(self):
        self.assertClosed(self.dispatcher, 403)

    def test_a_job_of_another_workspace(self):
        self.assertClosed(self.supervisor, 404, self.crane)

    def test_signed_out_or_not_for_backroom(self):
        for user in [None, self.contractor]:
            self.assertClosed(user, 302)

    def test_a_supervisor_without_the_permission_for_backroom(self):
        user = self.person("sue", self.north, Membership.Role.SUPERVISOR)
        user.is_staff = True
        user.save()
        self.assertClosed(user, 403)

    def test_the_permission_for_backroom_without_a_role_in_an_office(self):
        """Tom could inspect this one from the field, where it's assigned to him."""
        self.let_into_backroom(self.other_technician)
        mine = self.work_order("Pump", self.other_technician)
        self.assertClosed(self.other_technician, 403, mine)

    def test_a_superuser_who_belongs_to_no_workspace(self):
        root = get_user_model().objects.create_superuser("root")
        self.assertClosed(root, 403)
        self.assertEqual(self.browser(root).get(reverse(LIST)).status_code, 403)

    def test_no_token(self):
        browser = self.browser(self.supervisor, enforce_csrf_checks=True)
        url, form = self.open_backroom(browser)
        del form["csrfmiddlewaretoken"]
        self.assertEqual(browser.post(url, form).status_code, 403)
        self.assertNothingSaved()

    def test_nothing_can_be_edited_by_hand(self):
        root = get_user_model().objects.create_superuser("root")
        Membership.objects.create(user=root, workspace=self.north, role="supervisor")
        data = {"status": "closed", "revision": "9", "assigned_to": root.pk}
        for user in [self.supervisor, root]:
            browser = self.browser(user)
            for name, args in [("add", []), ("change", [self.order.pk])]:
                url = reverse(f"admin:workorders_workorder_{name}", args=args)
                self.assertEqual(browser.post(url, data).status_code, 403)
            url = reverse("admin:workorders_workorder_delete", args=[self.order.pk])
            self.assertEqual(browser.post(url, {"post": "yes"}).status_code, 403)
            url = reverse("admin:workorders_workorder_change", args=[self.order.pk])
            page = browser.get(url)
            self.assertContains(page, "Boiler")
            self.assertNotContains(page, 'name="status"')
            self.assertNotContains(page, 'name="revision"')
        self.assertNothingSaved()

    # More than one workspace

    def test_choosing_a_workspace(self):
        choose = reverse("admin:rooms_workspace")
        self.assertNotContains(self.client.get(reverse(LIST)), choose)
        Membership.objects.create(
            user=self.supervisor, workspace=self.south, role="supervisor"
        )
        self.assertContains(self.client.get(reverse(LIST)), choose)

    def test_a_choice_is_checked_every_time(self):
        choose = reverse("admin:rooms_workspace")
        member = Membership.objects.create(
            user=self.supervisor, workspace=self.south, role="supervisor"
        )
        self.assertEqual(
            self.client.get(self.backroom_url(self.crane)).status_code, 404
        )
        response = self.client.post(choose, {"workspace": "south"})
        self.assertRedirects(response, reverse(LIST))
        self.assertContains(self.client.get(reverse(LIST)), "Crane")
        self.assertEqual(
            self.client.get(self.backroom_url(self.crane)).status_code, 200
        )
        self.assertEqual(self.client.get(self.backroom_url()).status_code, 404)
        member.delete()
        response = self.client.get(reverse(LIST))
        self.assertNotContains(response, "Crane")
        self.assertContains(response, "Boiler")
        self.assertEqual(
            self.client.get(self.backroom_url(self.crane)).status_code, 404
        )
        response = self.client.post(choose, {"workspace": "south"})
        self.assertEqual(response.status_code, 422)
