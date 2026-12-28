import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from workorders.identities import user_ref
from workorders.models import Asset, Membership, WorkOrder, Workspace
from workorders.services import assign

from engineroom import CallContext

from ...profiles import SOUTH_TECHNICIAN, TECHNICIAN, VISITOR, check_demo

Role = Membership.Role
JOB = "Compressor"


class Command(BaseCommand):
    help = "People for explore_operations, and what others do while it's running."

    def add_arguments(self, parser):
        actions = parser.add_subparsers(dest="action", required=True)
        for name, text in {
            "setup": "Add the people, and give the technician their membership back",
            "assign": "A supervisor gives the technician a job, or the same one again",
            "take-away": "A supervisor gives that job to the contractor",
            "leave": "The technician doesn't work here any more",
        }.items():
            actions.add_parser(name, help=text)

    @transaction.atomic
    def handle(self, *, action, **options):
        check_demo()
        self.stdout.write(getattr(self, action.replace("-", "_"))())

    def setup(self):
        if not Workspace.objects.exists():
            call_command("demo", stdout=self.stdout)
        self.member(TECHNICIAN, "north")
        south = self.member(SOUTH_TECHNICIAN, "south")
        if not WorkOrder.objects.filter(assigned_to=south).exists():
            self.job("south", "Crane", south)
        self.person(VISITOR)
        return "The people are here. The technician may have no jobs yet: see assign."

    def assign(self):
        technician = get_user_model().objects.get(username=TECHNICIAN)
        job = self.find_job() or self.job("north", JOB)
        self.give(job, technician)
        return f"{job.asset} is assigned to {technician}."

    def take_away(self):
        job = self.find_job()
        if job is None:
            return "There's no job to take away."
        contractor = get_user_model().objects.get(username="contractor")
        self.give(job, contractor)
        return f"{job.asset} is assigned to {contractor}."

    def leave(self):
        Membership.objects.filter(user__username=TECHNICIAN).delete()
        return f"{TECHNICIAN} is gone."

    def person(self, username):
        # Without a password nobody can sign in as them.
        return get_user_model().objects.get_or_create(
            username=username, defaults={"password": "!"}
        )[0]

    def member(self, username, slug):
        user = self.person(username)
        workspace = Workspace.objects.get(slug=slug)
        Membership.objects.get_or_create(
            user=user, workspace=workspace, defaults={"role": Role.TECHNICIAN}
        )
        return user

    def job(self, slug, label, assignee=None):
        workspace = Workspace.objects.get(slug=slug)
        asset, _ = Asset.objects.get_or_create(workspace=workspace, label=label)
        return WorkOrder.objects.create(
            workspace=workspace,
            asset=asset,
            due_at=timezone.now() + timedelta(days=1),
            assigned_to=assignee,
            assignment_number=1 if assignee else 0,
        )

    def find_job(self):
        jobs = WorkOrder.objects.filter(asset__label=JOB, workspace__slug="north")
        return jobs.filter(status=WorkOrder.Status.OPEN).first()

    def give(self, job, user):
        supervisor = get_user_model().objects.get(username="supervisor")
        ctx = CallContext(
            actor=user_ref(supervisor),
            workspace="north",
            correlation_id=str(uuid.uuid4()),
        )
        assign(
            context=ctx, work_order=job, expected_revision=job.revision, assignee=user
        )
