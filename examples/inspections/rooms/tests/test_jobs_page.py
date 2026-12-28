"""Contractors inspect from a block on a page of the website."""

from contextlib import contextmanager
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.http import QueryDict
from django.test import TestCase
from workorders import operations
from workorders.forms import InspectionInput
from workorders.models import Membership, WorkOrder
from workorders.services import assign
from workorders.tests.base import SENTINEL, leaking

from engineroom.exposures import Exposure

from ..forms import InspectionForm
from ..models import JobsPage
from .base import FIRST, SECOND, Rooms, jobs_blocks

NOT_AVAILABLE = "available to you. Nothing was saved."


class JobsPageTests(Rooms, TestCase):
    def setUp(self):
        self.create_site()
        self.lift = self.work_order("Lift", self.technician)
        self.crane = self.work_order("Crane", workspace=self.south)
        self.client = self.browser(self.contractor)

    def values(self, order=None, block=FIRST, **changes):
        """A form that nobody was shown."""
        return {
            "block": block,
            "job": (order or self.order).pk,
            "revision": "1",
            "answer-result": "pass",
            "answer-notes": "",
            **changes,
        }

    def assertClosed(self, browser, order=None, says=NOT_AVAILABLE):
        response = browser.post(self.page.url, self.values(order))
        self.assertContains(response, says, status_code=422)
        for word in ["Boiler", "Lift", "Crane"]:
            self.assertNotContains(response, word, status_code=422)
        self.assertNothingSaved()

    # What they see

    def test_only_their_own_jobs(self):
        response = self.client.get(self.page.url)
        self.assertContains(response, "Boiler", count=2)
        self.assertNotContains(response, "Lift")
        self.assertNotContains(response, "Crane")
        self.assertNotContains(response, "cora")

    def test_nothing_of_it_is_kept_by_a_cache(self):
        for browser in [self.client, self.browser()]:
            response = browser.get(self.page.url)
            self.assertIn("no-store", response["Cache-Control"])
            self.assertIn("private", response["Cache-Control"])

    def test_a_job_opens_in_the_block_where_it_was_chosen(self):
        response = self.client.get(self.jobs_url(self.order, SECOND))
        self.assertContains(response, 'name="revision"', count=1)
        self.open_page(self.client, block=SECOND)

    def test_a_job_that_is_not_theirs_does_not_open(self):
        for order in [self.lift, self.crane]:
            response = self.client.get(self.jobs_url(order))
            self.assertContains(response, "available to you.")
            self.assertNotContains(response, 'name="revision"')
            self.assertNotContains(response, order.asset.label)

    def test_a_link_does_not_fill_in_answers(self):
        url = f"{self.jobs_url(self.order)}&{FIRST}-form-notes=All+fine"
        self.assertNotContains(self.client.get(url), "All fine")

    def test_more_than_a_page_of_jobs(self):
        for number in range(30):
            self.work_order(f"Pump {number}", self.contractor)
        response = self.client.get(self.page.url)
        self.assertNotContains(response, "Pump 29")
        self.assertContains(response, f"?{FIRST}-page=2")
        response = self.client.get(self.page.url, {f"{FIRST}-page": "2"})
        self.assertContains(response, "Pump 29", count=1)
        response = self.client.get(self.page.url, {f"{FIRST}-page": "9"})
        self.assertContains(response, "Boiler", count=2)

    # Who gets in

    def test_signed_out(self):
        response = self.browser().get(self.jobs_url(self.order))
        self.assertContains(response, "/login/?next=/jobs/")
        self.assertNotContains(response, "Boiler")
        self.assertClosed(self.browser())

    def test_others(self):
        for user in [self.supervisor, self.technician, self.outsider]:
            with self.subTest(user):
                browser = self.browser(user)
                self.assertNotContains(browser.get(self.page.url), "Boiler")
                self.assertClosed(browser)

    def test_jobs_of_others(self):
        for order in [self.lift, self.crane]:
            response = self.client.post(self.page.url, self.values(order))
            self.assertContains(response, NOT_AVAILABLE, status_code=422)
            self.assertNotContains(response, order.asset.label, status_code=422)
        self.assertNothingSaved()

    def test_a_job_that_can_not_be(self):
        for job in ["", "x", "0", "9" * 40]:
            with self.subTest(job):
                response = self.client.post(self.page.url, self.values(job=job))
                self.assertContains(response, NOT_AVAILABLE, status_code=422)
        self.assertNothingSaved()

    def test_an_editor_gives_nobody_access(self):
        """Someone puts the block for South on the page. Cora belongs to North."""
        self.page.body = jobs_blocks("south")
        self.page.save_revision().publish()
        self.assertNotContains(self.client.get(self.page.url), "Crane")
        self.assertClosed(self.client, self.crane)

    def test_nobody_says_who_they_are_in_the_form(self):
        data = self.values(
            self.lift,
            actor=self.technician.pk,
            user=self.technician.pk,
            workspace="south",
            exposure="staff",
            **{"answer-inspected_by": self.supervisor.pk},
        )
        response = self.client.post(self.page.url, data)
        self.assertContains(response, NOT_AVAILABLE, status_code=422)
        self.assertNothingSaved()
        self.client.post(self.page.url, {**data, "job": self.order.pk})
        self.assertEqual(self.order.inspections.get().inspected_by, self.contractor)

    def test_no_token(self):
        browser = self.browser(self.contractor, enforce_csrf_checks=True)
        response = browser.post(self.page.url, self.values())
        self.assertEqual(response.status_code, 403)
        self.assertNothingSaved()

    # Sending it

    def test_an_inspection(self):
        url, form = self.open_page(self.client)
        response = self.client.post(
            url, {**form, "answer-result": "repair", "answer-notes": "Belt"}
        )
        after = f"{self.page.url}?sent={FIRST}"
        self.assertRedirects(response, f"{after}#block-{FIRST}")
        self.assertContains(self.client.get(after), "Thank you", count=1)
        inspection = self.order.inspections.get()
        self.assertEqual(inspection.inspected_by, self.contractor)
        self.assertEqual((inspection.result, inspection.notes), ("repair", "Belt"))
        self.assertOrder(inspections=1, revision=2)

    def test_what_only_the_service_finds(self):
        """It's a mistake like any other, beside its input."""

        def refuse(**_):
            raise ValidationError({"notes": "Name the part.", "__all__": "Call us."})

        url, form = self.open_page(self.client)
        with mock.patch("workorders.operations.record_inspection", refuse):
            response = self.client.post(url, {**form, "answer-notes": "It rattles"})
        self.assertContains(response, 'value="It rattles"', status_code=422)
        self.assertContains(response, "Name the part.", count=1, status_code=422)
        self.assertContains(response, "Call us.", count=1, status_code=422)
        self.assertNothingSaved()

    def test_a_repair_without_notes_stays_in_its_block(self):
        url, form = self.open_page(self.client)
        with recording_forms() as forms:
            response = self.client.post(url, {**form, "answer-result": "repair"})
        self.assertContains(response, "Describe the repair.", count=1, status_code=422)
        self.assertContains(response, 'name="revision"', count=1, status_code=422)
        first, second = response.content.decode().split(f'id="block-{SECOND}"')
        self.assertIn("Describe the repair.", first)
        self.assertNotIn("<form", second)
        placed = [form for form in forms if isinstance(form, InspectionForm)]
        self.assertEqual([form.is_bound for form in placed], [True, False])
        self.assertNothingSaved()

    def test_a_mistake_next_to_a_form_that_is_open(self):
        url = f"{self.jobs_url(self.order)}&{SECOND}-form-job={self.order.pk}"
        page = self.client.get(url)
        self.assertContains(page, 'name="revision"', count=2)
        response = self.client.post(url, self.values(**{"answer-result": "repair"}))
        _, second = response.content.decode().split(f'id="block-{SECOND}"')
        self.assertIn('name="revision"', second)
        self.assertNotIn("Describe the repair.", second)
        self.assertNotIn("errorlist", second)

    def test_the_notes_are_kept_after_a_mistake(self):
        url, form = self.open_page(self.client)
        response = self.client.post(
            url, {**form, "answer-result": "maybe", "answer-notes": "All fine"}
        )
        self.assertContains(response, 'value="All fine"', status_code=422)
        self.assertContains(response, "Select a valid choice", status_code=422)
        self.assertNothingSaved()

    def assign(self, assignee):
        assign(
            context=self.context(self.dispatcher),
            work_order=self.order,
            expected_revision=1,
            assignee=assignee,
        )

    def test_a_change_in_the_meantime(self):
        url, form = self.open_page(self.client)
        self.assign(self.contractor)
        response = self.client.post(url, {**form, "answer-notes": "All fine"})
        self.assertContains(
            response, "has changed since you opened it", status_code=422
        )
        self.assertContains(response, 'value="All fine"', status_code=422)
        self.assertContains(response, 'name="revision" value="2"', status_code=422)
        self.assertOrder(inspections=0, revision=2)

    def test_a_mistake_does_not_hide_a_change(self):
        """Frontroom refuses the answers, and the operation never gets to see the revision."""
        url, form = self.open_page(self.client)
        self.assign(self.contractor)
        response = self.client.post(url, {**form, "answer-result": "repair"})
        self.assertContains(response, "Describe the repair.", status_code=422)
        self.assertContains(
            response, "has changed since you opened it", status_code=422
        )

    def test_given_to_someone_else_in_the_meantime(self):
        after = self.person(
            "someone-with-a-name", self.north, Membership.Role.TECHNICIAN
        )
        url, form = self.open_page(self.client)
        self.assign(after)
        for result in ["pass", "repair"]:
            response = self.client.post(url, {**form, "answer-result": result})
            self.assertContains(response, NOT_AVAILABLE, status_code=422)
            self.assertNotContains(response, "Boiler", status_code=422)
            self.assertNotContains(response, after.username, status_code=422)
        self.assertOrder(inspections=0, revision=2)

    def test_a_job_that_is_done(self):
        WorkOrder.objects.filter(pk=self.order.pk).update(status="closed")
        response = self.client.post(self.page.url, self.values())
        self.assertContains(response, "be inspected any more", status_code=422)
        self.assertNotContains(response, "<button>Send", status_code=422)
        self.assertNothingSaved()

    def test_too_many_forms(self):
        for _ in range(20):
            self.client.post(self.page.url, self.values(revision="0"))
        response = self.client.post(self.page.url, self.values())
        self.assertContains(response, "a lot at once.", status_code=422)
        self.assertNothingSaved()

    # Preview

    def test_a_preview_saves_nothing(self):
        """Not with a form, and not in Wagtail's editor."""
        self.contractor.is_superuser = True
        self.contractor.save()
        request = self.client.get(self.page.url).wsgi_request
        request.method, request.is_preview = "POST", True
        request.POST = QueryDict(mutable=True)
        request.POST.update(self.values())
        page = JobsPage.objects.get(pk=self.page.pk)
        self.assertEqual(page.serve(request).render().status_code, 200)
        self.assertNothingSaved()

        response = self.client.get(f"/cms/pages/{self.page.pk}/view_draft/")
        self.assertContains(response, "Boiler")
        response = self.client.post(
            f"/cms/pages/{self.page.pk}/view_draft/", self.values()
        )
        self.assertNothingSaved()

    def test_the_editor(self):
        root = get_user_model().objects.create_superuser("root")
        response = self.browser(root).get(f"/cms/pages/{self.page.pk}/edit/")
        self.assertContains(response, "Your jobs")

    # What both interfaces leave to the exposure

    def test_each_uses_its_own_exposure_and_reads_nothing_after_the_write(self):
        sam = self.browser(self.supervisor)
        for browser, (url, form), name in [
            (self.client, self.open_page(self.client), "contractor"),
            (sam, self.open_backroom(sam, self.lift), "staff"),
        ]:
            with (
                self.assertLogs("engineroom") as logs,
                mock.patch.object(Exposure, "get") as get,
            ):
                self.assertEqual(browser.post(url, form).status_code, 302)
            get.assert_not_called()
            (record,) = logs.records
            self.assertEqual((record.exposure, record.decision), (name, "ok"))

    def test_the_block_never_gets_what_is_for_staff(self):
        response = self.client.get(self.jobs_url(self.order))
        shown = [*response.context["records"], response.context["job"]]
        for record in shown:
            self.assertEqual(
                set(record.fields), {"asset_label", "due_at", "status_label"}
            )

    # What the service returns

    def test_the_result_goes_nowhere(self):
        service = leaking(operations.record_inspection)
        sam = self.browser(self.supervisor)
        for browser, (url, form) in [
            (self.client, self.open_page(self.client)),
            (sam, self.open_backroom(sam, self.lift)),
        ]:
            with (
                mock.patch("workorders.operations.record_inspection", service),
                self.assertLogs(level="DEBUG") as logs,
            ):
                response = browser.post(url, form, follow=True)
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, SENTINEL)
            self.assertNotIn(SENTINEL, "\n".join(logs.output))
            self.assertNotIn(SENTINEL, str([vars(record) for record in logs.records]))
        self.assertOrder(inspections=1, revision=2)
        self.assertOrder(inspections=1, revision=2, order=self.lift)


@contextmanager
def recording_forms():
    """Every form for an inspection that's made meanwhile."""
    made = []
    init = InspectionInput.__init__

    def record(form, *args, **kwargs):
        init(form, *args, **kwargs)
        made.append(form)

    with mock.patch.object(InspectionInput, "__init__", record):
        yield made
