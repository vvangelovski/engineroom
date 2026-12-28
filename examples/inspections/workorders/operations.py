"""What each interface gets. Django loads this with the URLs, so mistakes show at the start."""

from django.db.models import Q

from engineroom import Engine, ModelResource, operation

from .forms import FaultInput, InspectionInput, ServiceInput
from .identities import user_key
from .maintenance import CommandReused, report_fault, request_service
from .models import Asset, WorkOrder
from .policies import may_inspect, may_report_fault, may_request_service
from .services import StaleWorkOrder, record_inspection

engine = Engine()


@engine.register
class Jobs(ModelResource):
    key = "jobs"
    model = WorkOrder
    fields = (
        "id",
        "reference",
        "asset_label",
        "due_at",
        "status",
        "status_label",
        "public_status",
        "assignee",
        "revision",
    )
    revision_field = "revision"
    ordering = ("due_at",)

    def scope(self, ctx):
        return WorkOrder.objects.visible_to(ctx)

    @operation(
        key="inspect",
        version=1,
        form=InspectionInput,
        allowed=may_inspect,
        conflict=StaleWorkOrder,
    )
    def inspect(self, ctx, job, values):
        return record_inspection(
            context=ctx,
            work_order=job,
            expected_revision=ctx.expected_revision,
            **values,
        )


@engine.register
class Assets(ModelResource):
    key = "assets"
    model = Asset
    fields = ("label",)

    def scope(self, ctx):
        return Asset.objects.visible_to(ctx)

    @operation(
        key="request_service",
        version=1,
        form=ServiceInput,
        allowed=may_request_service,
        conflict=CommandReused,
    )
    def request_service(self, ctx, asset, values):
        return request_service(context=ctx, asset=asset, **values)

    @operation(
        key="report_fault",
        version=1,
        form=FaultInput,
        allowed=may_report_fault,
        conflict=CommandReused,
    )
    def report_fault(self, ctx, asset, values):
        return report_fault(context=ctx, asset=asset, **values)


def assigned_to_actor(ctx):
    return Q(assigned_to=user_key(ctx.actor))


staff = engine.expose(
    name="staff",
    resource="jobs",
    actors=("user",),
    fields=("asset_label", "due_at", "status_label", "assignee"),
    operations=("inspect",),
)
contractor = engine.expose(
    name="contractor",
    resource="jobs",
    actors=("user",),
    fields=("asset_label", "due_at", "status_label"),
    operations=("inspect",),
    restrict=assigned_to_actor,
)
# For Fieldroom, later. Until then submissions.py, the explorer and the tests use it.
technician = engine.expose(
    name="technician",
    resource="jobs",
    actors=("user",),
    fields=("id", "asset_label", "due_at", "status", "status_label", "revision"),
    operations=("inspect",),
    filters=("status",),
    restrict=assigned_to_actor,
)
# What a partner's system may read, by itself and not for a user.
partner_status = engine.expose(
    name="partner_status",
    resource="jobs",
    actors=("api_client",),
    fields=("reference", "asset_label", "public_status"),
)
partner_assets = engine.expose(
    name="partner_assets",
    resource="assets",
    actors=("api_client",),
    fields=("label",),
)
# What it may ask for on behalf of a user who has granted that.
partner_requests = engine.expose(
    name="partner_requests",
    resource="assets",
    actors=("api_client",),
    delegated=True,
    fields=("label",),
    operations=("request_service",),
)
# What equipment says about itself.
faults = engine.expose(
    name="faults",
    resource="assets",
    actors=("device",),
    fields=("label",),
    operations=("report_fault",),
)
