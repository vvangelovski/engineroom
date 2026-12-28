import json
from html.parser import HTMLParser

from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.test import Client
from django.urls import reverse
from frontroom.seeding import add_page, make_website
from wagtail.models import Locale, Page
from workorders.models import Inspection, WorkOrder
from workorders.tests.base import People

from ..models import JobsPage

FIRST = "11111111-1111-4111-8111-111111111111"
SECOND = "22222222-2222-4222-8222-222222222222"


def jobs_blocks(workspace):
    """The same block twice, as Wagtail stores it."""
    return json.dumps(
        [
            {
                "type": "jobs",
                "id": block_id,
                "value": {"heading": heading, "workspace": workspace},
            }
            for block_id, heading in [(FIRST, "One"), (SECOND, "Two")]
        ]
    )


class Forms(HTMLParser):
    """The forms of a page, with what a browser would send if nobody typed anything."""

    def __init__(self, text):
        super().__init__()
        self.found, self.select = [], None
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            self.found.append({})
        if not self.found:
            return
        values = self.found[-1]
        if tag == "input" and "name" in attrs:
            values[attrs["name"]] = attrs.get("value", "")
        elif tag == "select":
            self.select = attrs.get("name")
        elif tag == "option" and ("selected" in attrs or self.select not in values):
            values[self.select] = attrs["value"]

    def handle_endtag(self, tag):
        if tag == "select":
            self.select = None


def read_form(response, **having):
    """The only form that has all of these values."""
    found = [
        values
        for values in Forms(response.content.decode()).found
        if having.items() <= values.items()
    ]
    assert len(found) == 1, f"{len(found)} forms with {having}"
    return found[0]


class Rooms(People):
    """
    ``self.order`` is Cora's, and Sam may inspect it too. The page has the block twice, so that
    everything is tried with a neighbour.
    """

    def create_site(self):
        cache.clear()  # Frontroom counts the forms of each address there.
        self.create_people()
        for user in [self.supervisor, self.dispatcher]:
            self.let_into_backroom(user)
        # A test with real transactions starts without the rows of Wagtail's migrations.
        Locale.objects.get_or_create(language_code="en")
        if not Page.objects.filter(depth=1).exists():
            Page.add_root(title="Root", slug="root")
        home = make_website("Inspections", JobsPage(title="Home", slug="home"))
        self.page = add_page(
            home,
            JobsPage(
                title="Your jobs",
                slug="jobs",
                body=jobs_blocks("north"),
            ),
        )

    def let_into_backroom(self, user):
        user.is_staff = True
        user.save()
        user.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="workorders", codename="view_workorder"
            )
        )

    def browser(self, user=None, **options):
        browser = Client(**options)
        if user:
            browser.force_login(user)
        return browser

    # The address of a form, what was in it when it was opened, and what's changed in there

    def backroom_url(self, order=None):
        return reverse("admin:rooms_inspect", args=[(order or self.order).pk])

    def open_backroom(self, browser, order=None):
        url = self.backroom_url(order)
        return url, read_form(browser.get(url), revision="1")

    def jobs_url(self, order=None, block=FIRST):
        url = self.page.url
        return f"{url}?{block}-form-job={order.pk}" if order else url

    def open_page(self, browser, order=None, block=FIRST):
        order = order or self.order
        url = self.jobs_url(order, block)
        return url, read_form(browser.get(url), block=block, job=str(order.pk))

    def assertOrder(self, *, inspections, revision, order=None):
        order = WorkOrder.objects.get(pk=(order or self.order).pk)
        self.assertEqual(order.inspections.count(), inspections)
        self.assertEqual(order.revision, revision)

    def assertNothingSaved(self):
        self.assertEqual(Inspection.objects.count(), 0)
        self.assertEqual(set(WorkOrder.objects.values_list("revision")), {(1,)})
