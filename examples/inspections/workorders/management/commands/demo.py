from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from ...credentials import issue_token
from ...models import (
    ApiClient,
    Asset,
    Contract,
    Device,
    Grant,
    Membership,
    WorkOrder,
    Workspace,
)

PEOPLE = {
    "north": ["dispatcher", "supervisor", "technician", "contractor"],
    "south": ["supervisor"],
}


class Command(BaseCommand):
    help = (
        "Adds two workspaces with people, work orders, two printers and two partners. Every "
        "password is 'demo'."
    )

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
        self.add_partners(users["supervisor"], self.add_printers())

    def add_printers(self):
        """Each has a controller that can report what's wrong with it."""
        printers = []
        for letter in "ab":
            printer = Asset.objects.create(
                workspace=Workspace.objects.get(slug="north"),
                label=f"Printer {letter.upper()}",
                tag=f"printer-{letter}",
            )
            Device.objects.create(
                issuer="print-farm", key=f"controller-{letter}", asset=printer
            )
            printers.append(printer)
        return printers

    def add_partners(self, user, printers):
        """One for each printer. The first can ask for service too, for the supervisor."""
        for key, printer in zip(["acme", "globex"], printers, strict=True):
            client = ApiClient.objects.create(
                name=key.capitalize(), issuer="partners", key=key
            )
            workspace = printer.workspace
            contract = Contract.objects.create(client=client, workspace=workspace)
            contract.assets.add(printer)
            self.stdout.write(
                f"{client} has {printer}, which is asset {printer.pk}, and this token, "
                f"which isn't shown again: {issue_token(client, workspace)}"
            )
            if key == "acme":
                grant = Grant.objects.create(
                    client=client,
                    user=user,
                    workspace=workspace,
                    operations=["request_service"],
                    expires_at=timezone.now() + timedelta(days=30),
                )
                grant.assets.add(printer)
                self.stdout.write(f"Its grant from {user} is {grant.key}")
