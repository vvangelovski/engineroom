"""
Asking for maintenance: a partner for a user, or a device for itself. Someone here decides
what comes of it. Nothing in this module operates any equipment.
"""

from dataclasses import asdict

from django.core.exceptions import PermissionDenied
from django.db import transaction

from .models import Asset, MaintenanceRequest
from .policies import may_report_fault, may_request_service


@transaction.atomic
def open_request(*, context, asset, allowed, reason):
    asset = (
        Asset.objects.visible_to(context)
        .select_for_update(of=("self",))
        .get(pk=asset.pk)
    )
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


def request_service(*, context, asset, summary):
    return open_request(
        context=context, asset=asset, allowed=may_request_service, reason=summary
    )


def report_fault(*, context, asset, fault_code):
    return open_request(
        context=context, asset=asset, allowed=may_report_fault, reason=fault_code
    )
