import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q, Subquery, Value
from django.utils import timezone

from .identities import user_key


class Workspace(models.Model):
    name = models.CharField(max_length=100)
    slug = models.SlugField(unique=True)

    def __str__(self):
        return self.name


class MembershipQuerySet(models.QuerySet):
    def of(self, actor, workspace):
        user = user_key(actor)
        if user is None:
            return self.none()
        return self.filter(user=user, user__is_active=True, workspace__slug=workspace)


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

    objects = MembershipQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "user"], name="one_role_per_workspace"
            )
        ]

    def __str__(self):
        return f"{self.user}, {self.role} in {self.workspace}"


class AssetQuerySet(models.QuerySet):
    def visible_to(self, context):
        """
        The equipment that this caller knows of. A device has only its own, a client what's in
        its contract, and someone acting for a user only what's in the grant as well.
        """
        assets = self.filter(workspace__slug=context.workspace)
        if context.on_behalf_of:
            grants = Grant.objects.live(context)
            client = assets.visible_to_actor(context.actor, context.workspace)
            user = assets.visible_to_actor(context.on_behalf_of, context.workspace)
            return assets.filter(
                Q(pk__in=grants.values("assets"))
                & Q(pk__in=client.values("pk"))
                & Q(pk__in=user.values("pk"))
            )
        return assets.visible_to_actor(context.actor, context.workspace)

    def visible_to_actor(self, actor, workspace):
        match actor.kind:
            case "user":
                known = Membership.objects.of(actor, workspace).values(
                    "workspace__asset"
                )
            case "api_client":
                known = Contract.objects.of(actor, workspace).values("assets")
            case "device":
                known = Device.objects.filter(
                    issuer=actor.issuer, key=actor.key, is_active=True
                ).values("asset")
            case _:
                return self.none()
        return self.filter(pk__in=known)


class Asset(models.Model):
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE)
    label = models.CharField(max_length=100)

    objects = AssetQuerySet.as_manager()

    def __str__(self):
        return self.label


class ApiClient(models.Model):
    """
    A system of a partner, with permissions of its own. It isn't a user. Its credentials would
    be a model of their own, so that a new one doesn't make it somebody else.
    """

    name = models.CharField(max_length=100)
    issuer = models.CharField(max_length=100)
    key = models.CharField(max_length=100)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["issuer", "key"], name="one_client_per_key")
        ]

    def __str__(self):
        return self.name


class ContractQuerySet(models.QuerySet):
    def of(self, actor, workspace):
        return self.filter(
            workspace__slug=workspace,
            client__issuer=actor.issuer,
            client__key=actor.key,
            client__is_active=True,
        )


class Contract(models.Model):
    """The equipment in a workspace that a client may know of."""

    client = models.ForeignKey(ApiClient, on_delete=models.CASCADE)
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE)
    assets = models.ManyToManyField(Asset, blank=True)

    objects = ContractQuerySet.as_manager()

    def __str__(self):
        return f"{self.client} in {self.workspace}"


class Device(models.Model):
    """Equipment that speaks for itself, and about nothing else."""

    issuer = models.CharField(max_length=100)
    key = models.CharField(max_length=100)
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["issuer", "key"], name="one_device_per_key")
        ]

    def __str__(self):
        return self.key


class GrantQuerySet(models.QuerySet):
    def live(self, context):
        """The grant that this call names, if it's for exactly these two, here and now."""
        user = user_key(context.on_behalf_of)
        if user is None or context.actor.kind != "api_client":
            return self.none()
        try:
            key = uuid.UUID(context.grant_id)
        except ValueError:
            return self.none()
        return self.filter(
            key=key,
            workspace__slug=context.workspace,
            client__issuer=context.actor.issuer,
            client__key=context.actor.key,
            client__is_active=True,
            user=user,
            user__is_active=True,
            revoked_at=None,
            expires_at__gt=timezone.now(),
        )


class Grant(models.Model):
    """A user lets a client do some things with some equipment, for a while."""

    key = models.UUIDField(default=uuid.uuid4, unique=True)
    client = models.ForeignKey(ApiClient, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE)
    # Keys of operations, such as ["request_service"].
    operations = models.JSONField(default=list)
    assets = models.ManyToManyField(Asset)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)

    objects = GrantQuerySet.as_manager()

    def __str__(self):
        return f"{self.client} for {self.user}"


class MaintenanceRequest(models.Model):
    """
    Something to look at, that a person has to decide about. It names who sent it and for
    whom, as they were: the client or device can be gone by then.
    """

    asset = models.ForeignKey(Asset, on_delete=models.CASCADE)
    reason = models.CharField(max_length=200)
    # Each is {"kind": …, "issuer": …, "key": …}.
    requested_by = models.JSONField()
    requested_for = models.JSONField(null=True)
    grant_id = models.CharField(max_length=100, blank=True)
    correlation_id = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.asset}: {self.reason}"


class WorkOrderQuerySet(models.QuerySet):
    def visible_to(self, context):
        """
        Everything in the workspace for a dispatcher or supervisor, and for other users only
        what's assigned to them. A client sees what's about the equipment in its contract.
        Anyone else sees nothing, and nobody sees work orders on behalf of someone.

        Each work order gets the ``actor_role`` that the policies look at, so that they need no
        query of their own.
        """
        actor = context.actor
        orders = self.filter(workspace__slug=context.workspace)
        if context.on_behalf_of:
            return self.none()
        if actor.kind == "api_client":
            contracts = Contract.objects.of(actor, context.workspace)
            return orders.filter(asset__in=contracts.values("assets")).annotate(
                actor_role=Value("")
            )
        memberships = Membership.objects.of(actor, context.workspace)
        office = [Membership.Role.DISPATCHER, Membership.Role.SUPERVISOR]
        return (
            orders.annotate(actor_role=Subquery(memberships.values("role")))
            .filter(
                Q(actor_role__in=office)
                | Q(actor_role__isnull=False, assigned_to=user_key(actor))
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
    # What a partner calls it.
    reference = models.CharField(max_length=40, blank=True)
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

    @property
    def public_status(self):
        """All that partners hear: not who's assigned, or what was found."""
        return "done" if self.status == self.Status.CLOSED else "in_progress"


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
