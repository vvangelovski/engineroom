from datetime import UTC, datetime

from django.contrib.auth import get_user_model

from ..models import Asset, Membership, WorkOrder, Workspace


class People:
    """Two workspaces. ``self.order`` is assigned to the contractor Cora."""

    def create_people(self):
        self.north = Workspace.objects.create(name="North", slug="north")
        self.south = Workspace.objects.create(name="South", slug="south")
        Role = Membership.Role
        self.dispatcher = self.person("dana", self.north, Role.DISPATCHER)
        self.supervisor = self.person("sam", self.north, Role.SUPERVISOR)
        self.technician = self.person("tess", self.north, Role.TECHNICIAN)
        self.other_technician = self.person("tom", self.north, Role.TECHNICIAN)
        self.contractor = self.person("cora", self.north, Role.CONTRACTOR)
        self.outsider = self.person("olga", self.south, Role.SUPERVISOR)
        self.order = self.work_order("Boiler", self.contractor)

    def person(self, name, workspace, role):
        user = get_user_model().objects.create_user(name)
        Membership.objects.create(user=user, workspace=workspace, role=role)
        return user

    def work_order(self, label, assigned_to=None, workspace=None, **values):
        workspace = workspace or self.north
        return WorkOrder.objects.create(
            workspace=workspace,
            asset=Asset.objects.create(workspace=workspace, label=label),
            due_at=datetime(2027, 1, 5, 9, tzinfo=UTC),
            assigned_to=assigned_to,
            assignment_number=1 if assigned_to else 0,
            **values,
        )
