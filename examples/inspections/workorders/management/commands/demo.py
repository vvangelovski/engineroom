from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from ...models import Asset, Membership, WorkOrder, Workspace

PEOPLE = {
    "north": ["dispatcher", "supervisor", "technician", "contractor"],
    "south": ["supervisor"],
}


class Command(BaseCommand):
    help = "Adds two workspaces with people and work orders. Every password is 'demo'."

    @transaction.atomic
    def handle(self, **options):
        if Workspace.objects.exists():
            self.stdout.write("There's already something here, so nothing was added.")
            return
        users = {}
        for slug, roles in PEOPLE.items():
            workspace = Workspace.objects.create(name=slug.capitalize(), slug=slug)
            for role in roles:
                name = role if slug == "north" else f"{slug}-{role}"
                user = get_user_model().objects.create_user(name, password="demo")
                Membership.objects.create(user=user, workspace=workspace, role=role)
                users[name] = user
            assignees = [users.get("technician"), users.get("contractor"), None]
            if slug == "south":
                assignees = [None]
            for number, label in enumerate(["Boiler", "Lift", "Pump", "Generator"]):
                assignee = assignees[number % len(assignees)]
                WorkOrder.objects.create(
                    workspace=workspace,
                    asset=Asset.objects.create(workspace=workspace, label=label),
                    due_at=timezone.now() + timedelta(days=number + 1),
                    assigned_to=assignee,
                    assignment_number=1 if assignee else 0,
                )
        self.stdout.write(f"Sign in as {', '.join(users)}, with the password 'demo'.")
