import json

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction
from frontroom.seeding import add_page, check_debug, make_website
from workorders.models import WorkOrder, Workspace

from ...models import JobsPage


def text(value):
    return {"type": "text", "value": value}


class Command(BaseCommand):
    help = (
        "Adds what 'demo' does, lets the office into Backroom, and makes a page for contractors. "
        "Every password is 'demo'."
    )

    @transaction.atomic
    def handle(self, **options):
        check_debug()
        if Workspace.objects.exists():
            self.stdout.write("There's already something here, so nothing was added.")
            return
        call_command("demo", stdout=self.stdout)
        users = get_user_model().objects
        view = Permission.objects.get(
            content_type__app_label="workorders", codename="view_workorder"
        )
        for user in users.filter(memberships__role__in=["dispatcher", "supervisor"]):
            user.is_staff = True
            user.save()
            user.user_permissions.add(view)
        # Only for the pages. This account has no workspace, so it sees no jobs.
        editor = users.create_user("editor", "editor@example.com", "demo")
        editor.groups.add(Group.objects.get(name="Moderators"))

        welcome = [
            text(
                "<p>The office works in Backroom, and contractors on the page “Your jobs”.</p>"
            )
        ]
        home = make_website(
            "Inspections",
            JobsPage(title="Welcome", slug="home", body=json.dumps(welcome)),
        )
        blocks = [
            {
                "type": "jobs",
                "value": {"heading": f"Your jobs in {name}", "workspace": slug},
            }
            for name, slug in [("North", "north"), ("South", "south")]
        ]
        page = JobsPage(
            title="Your jobs", slug="jobs", show_in_menus=True, body=json.dumps(blocks)
        )
        page = add_page(home, page)
        job = WorkOrder.objects.get(assigned_to__username="contractor")
        self.stdout.write(
            f"Both can inspect the {job.asset}: supervisor at /data/workorders/workorder/, "
            f"and contractor at {page.url}. The page itself is at /cms/, for editor."
        )
