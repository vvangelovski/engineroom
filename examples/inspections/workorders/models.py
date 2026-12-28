from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q, Subquery


class Workspace(models.Model):
    name = models.CharField(max_length=100)
    slug = models.SlugField(unique=True)

    def __str__(self):
        return self.name


class Membership(models.Model):
    class Role(models.TextChoices):
        DISPATCHER = "dispatcher"
        SUPERVISOR = "supervisor"
        TECHNICIAN = "technician"
        CONTRACTOR = "contractor"

    workspace = models.ForeignKey(
        Workspace, on_delete=models.CASCADE, related_name="memberships"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships"
    )
    role = models.CharField(max_length=20, choices=Role)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "user"], name="one_role_per_workspace"
            )
        ]

    def __str__(self):
        return f"{self.user}, {self.role} in {self.workspace}"


class Asset(models.Model):
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE)
    label = models.CharField(max_length=100)

    def __str__(self):
        return self.label


class WorkOrderQuerySet(models.QuerySet):
    def visible_to(self, actor, workspace):
        """
        Everything in the workspace for a dispatcher or supervisor, and for others only what's
        assigned to them. Each work order gets the ``actor_role`` that the policies look at,
        so that they need no query of their own.
        """
        if not actor.is_active:
            return self.none()
        role = Membership.objects.filter(user=actor, workspace=workspace).values("role")
        office = [Membership.Role.DISPATCHER, Membership.Role.SUPERVISOR]
        return (
            self.filter(workspace=workspace)
            .annotate(actor_role=Subquery(role))
            .filter(
                Q(actor_role__in=office)
                | Q(actor_role__isnull=False, assigned_to=actor)
            )
            .select_related("asset", "assigned_to")
        )


class WorkOrder(models.Model):
    class Status(models.TextChoices):
        OPEN = "open"
        AWAITING_REVIEW = "awaiting_review"
        CLOSED = "closed"

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE)
    asset = models.ForeignKey(Asset, on_delete=models.PROTECT)
    due_at = models.DateTimeField()
    status = models.CharField(max_length=20, choices=Status, default=Status.OPEN)
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True
    )
    # Goes up when someone has to go and look (again), also if it's the same person.
    assignment_number = models.PositiveIntegerField(default=0)
    # Goes up with every change.
    revision = models.PositiveIntegerField(default=1)

    objects = WorkOrderQuerySet.as_manager()

    def __str__(self):
        return f"{self.asset}, {self.get_status_display()}"

    @property
    def asset_label(self):
        return self.asset.label

    @property
    def assignee(self):
        return self.assigned_to.get_username() if self.assigned_to else ""

    @property
    def status_label(self):
        return self.get_status_display()


def check_notes(result, notes):
    """The rule for the form and for the service."""
    if result == Inspection.Result.REPAIR and not notes:
        raise ValidationError(
            {"notes": ValidationError("Describe the repair.", code="required")}
        )


class Inspection(models.Model):
    class Result(models.TextChoices):
        PASS = "pass"
        REPAIR = "repair", "Needs repair"

    work_order = models.ForeignKey(
        WorkOrder, on_delete=models.CASCADE, related_name="inspections"
    )
    assignment_number = models.PositiveIntegerField()
    result = models.CharField(max_length=20, choices=Result)
    notes = models.CharField(max_length=1000, blank=True)
    inspected_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    inspected_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["work_order", "assignment_number"],
                name="one_inspection_per_assignment",
            )
        ]

    def __str__(self):
        return f"{self.work_order}: {self.get_result_display()}"

    def clean(self):
        check_notes(self.result, self.notes)
