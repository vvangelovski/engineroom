import json

from django.conf import settings
from django.test import Client, override_settings
from django.urls import path
from workorders.models import Inspection, WorkOrder
from workorders.services import assign
from workorders.tests.base import People

from ..consumer import Consumer
from ..site import Site

PREFIX = "/fieldroom/"


def sender(token):
    """Django's test client, as the consumer wants it. It has no cookies and no session."""
    browser = Client()
    headers = {"Authorization": f"Bearer {token}"} if token else {}

    def send(method, path, body=None):
        response = browser.generic(
            method,
            PREFIX + path,
            body or "",
            content_type="application/json",
            headers=headers,
        )
        return response.status_code, response.content.decode()

    return send


class FieldCase(People):
    """People with a token each, and the real django-fieldroom to send it to."""

    def setUp(self):
        self.create_people()
        # Django's tests turn DEBUG off, and then these tokens don't work.
        changed = override_settings(
            DEBUG=True, FIELDROOM_DEVELOPMENT_TOKENS={}, FIELDWORK_WORKSPACES={}
        )
        changed.enable()
        self.addCleanup(changed.disable)

    def token(self, user, workspace=None):
        workspace = workspace or self.north
        token = f"development-{user}-{workspace.slug}"
        settings.FIELDROOM_DEVELOPMENT_TOKENS[token] = user.get_username()
        settings.FIELDWORK_WORKSPACES[token] = workspace.slug
        return token

    def sender(self, user, workspace=None):
        return sender(self.token(user, workspace))

    def ask(self, user, method, path, body=None, **options):
        """One request without a consumer. Returns the status and the JSON."""
        send = self.sender(user, **options)
        status, text = send(method, path, json.dumps(body) if body else None)
        return status, json.loads(text)

    def consumer(self, user, **options):
        consumer = Consumer(self.sender(user, **options))
        consumer.sync()
        return consumer

    def draft(self, user, order, answers=None):
        consumer = self.consumer(user)
        draft = consumer.open("jobs", str(order.pk), "inspect")
        draft.fill((answers or {"Result": "Pass"}).get)
        return consumer, draft

    def give(self, order, user):
        """What a supervisor does."""
        order.refresh_from_db()
        return assign(
            context=self.context(self.supervisor),
            work_order=order,
            expected_revision=order.revision,
            assignee=user,
        )

    def assertCode(self, answer, code):
        status, body = answer
        self.assertEqual(body.get("error", {}).get("code"), code, body)
        return status

    def assertOrder(self, order, *, inspections, revision):
        self.assertEqual(
            Inspection.objects.filter(work_order=order).count(), inspections
        )
        self.assertEqual(WorkOrder.objects.get(pk=order.pk).revision, revision)


def command(command_id="74f54bc7-a280-4f97-9da7-63d7d51908a8", **changes):
    return {
        "command_id": command_id,
        "base_revision": "1",
        "action_version": 1,
        "answers": {"result": "pass"},
        **changes,
    }


def inspect_path(order):
    return f"v1/resources/jobs/{order.pk}/actions/inspect"


class Addresses:
    def __init__(self, site):
        self.urlpatterns = [path(PREFIX[1:], site.urls)]


def serving(*resources, site_class=Site):
    """Other declarations in place of the project's, at the same address."""
    site = site_class()
    for resource in resources:
        site.register(resource)
    return override_settings(ROOT_URLCONF=Addresses(site))
