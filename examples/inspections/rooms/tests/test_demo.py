from io import StringIO

from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from workorders.models import WorkOrder

from ..models import JobsPage


@override_settings(DEBUG=True)
class DemoTests(TestCase):
    def test_both_can_inspect_the_same_job(self):
        call_command("demo_rooms", stdout=StringIO())
        call_command("demo_rooms", stdout=StringIO())
        job = WorkOrder.objects.get(assigned_to__username="contractor")
        office, contractor = Client(), Client()
        for browser, name in [(office, "supervisor"), (contractor, "contractor")]:
            data = {"username": name, "password": "demo"}
            self.assertEqual(browser.post("/login/", data).status_code, 302)
        response = office.get(reverse("admin:rooms_inspect", args=[job.pk]))
        self.assertContains(response, 'name="revision" value="1"')
        page = JobsPage.objects.get(slug="jobs")
        response = contractor.get(page.url)
        self.assertContains(response, f"-form-job={job.pk}", count=1)
