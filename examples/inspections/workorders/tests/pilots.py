"""
A service request for a user and a fault from a device, to see where the borders are. They're
only here: the real ones, with receipts and an adapter, are for the next milestone.
"""

from dataclasses import asdict

from django import forms
from django.core.exceptions import PermissionDenied
from django.db import transaction

from engineroom import Engine, ModelResource, operation

from ..models import Asset, MaintenanceRequest
from ..policies import may_report_fault, may_request_service


@transaction.atomic
def open_request(*, context, asset, allowed, reason):
    asset = Asset.objects.visible_to(context).select_for_update().get(pk=asset.pk)
    if not allowed(context, asset):
        raise PermissionDenied
    represented = context.on_behalf_of
    return MaintenanceRequest.objects.create(
        asset=asset,
        reason=reason,
        requested_by=asdict(context.actor),
        requested_for=asdict(represented) if represented else None,
        grant_id=context.grant_id or "",
        correlation_id=context.correlation_id,
    )


class ServiceInput(forms.Form):
    summary = forms.CharField(max_length=200)


class FaultInput(forms.Form):
    fault_code = forms.ChoiceField(
        choices=[("maintenance_required", "Maintenance required"), ("jam", "Jam")]
    )


engine = Engine()


@engine.register
class Assets(ModelResource):
    key = "assets"
    model = Asset
    fields = ("label",)

    def scope(self, ctx):
        return Asset.objects.visible_to(ctx)

    @operation(
        key="request_service", version=1, form=ServiceInput, allowed=may_request_service
    )
    def request_service(self, ctx, asset, values):
        open_request(
            context=ctx,
            asset=asset,
            allowed=may_request_service,
            reason=values["summary"],
        )

    @operation(key="report_fault", version=1, form=FaultInput, allowed=may_report_fault)
    def report_fault(self, ctx, asset, values):
        open_request(
            context=ctx,
            asset=asset,
            allowed=may_report_fault,
            reason=values["fault_code"],
        )


partner_requests = engine.expose(
    name="partner_requests",
    resource="assets",
    actors=("api_client",),
    delegated=True,
    fields=("label",),
    operations=("request_service",),
)
faults = engine.expose(
    name="faults",
    resource="assets",
    actors=("device",),
    fields=("label",),
    operations=("report_fault",),
)
