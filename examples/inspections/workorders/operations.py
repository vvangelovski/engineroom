"""What each interface gets. Django loads this with the URLs, so mistakes show at the start."""

from django.db.models import Q

from engineroom import Engine, ModelResource, operation

from .forms import InspectionInput
from .identities import user_key
from .models import WorkOrder
from .policies import may_inspect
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
# For Fieldroom, later. Until then only the tests use it.
technician = engine.expose(
    name="technician",
    resource="jobs",
    actors=("user",),
    fields=("id", "asset_label", "due_at", "status", "revision"),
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
