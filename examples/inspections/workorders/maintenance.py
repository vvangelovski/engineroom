"""
Asking for maintenance: a partner for a user, or a device for itself. Someone here decides
what comes of it. Nothing in this module operates any equipment.

Every function checks for itself who's asking. The first two do their work once for each
command, and return its receipt every time that it's sent again.
"""

from dataclasses import asdict

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from .access import lock_authority
from .models import Asset, MaintenanceRequest, Receipt
from .policies import may_report_fault, may_request_service, may_resolve


class CommandReused(Exception):
    """The caller has used this id before, for something else."""


@transaction.atomic
def request_service(*, context, asset, summary):
    asset = lock(context, asset, may_request_service)
    payload = {"summary": summary}
    if receipt := find_receipt(context, asset, payload):
        return receipt
    request = open_request(context, asset, reason=summary)
    return save_receipt(context, request, payload, Receipt.Effect.OPENED)


@transaction.atomic
def report_fault(*, context, asset, fault_code):
    """
    One request for each fault, until it's resolved. What was seen before that is late: it's
    kept with the request that was resolved, and opens nothing.
    """
    asset = lock(context, asset, may_report_fault)
    observed_at = context.command.observed_at
    payload = {"fault_code": fault_code, "observed_at": observed_at.isoformat()}
    if receipt := find_receipt(context, asset, payload):
        return receipt
    requests = MaintenanceRequest.objects.filter(asset=asset, fault_code=fault_code)
    late = requests.filter(resolved_at__gte=observed_at).order_by("resolved_at", "pk")
    if request := late.first():
        effect = Receipt.Effect.LATE
    elif request := requests.filter(resolved_at=None).first():
        effect = Receipt.Effect.ADDED
    else:
        request = open_request(context, asset, reason=fault_code, fault_code=fault_code)
        effect = Receipt.Effect.OPENED
    return save_receipt(context, request, payload, effect)


@transaction.atomic
def resolve_request(*, context, request, resolution, resolved_at=None):
    """
    ``resolved_at`` is when it was fixed, if that isn't now. What devices saw until then is
    about the old fault.
    """
    lock(context, request.asset, may_resolve)
    request = MaintenanceRequest.objects.select_for_update(of=("self",)).get(
        pk=request.pk
    )
    if request.resolved_at:
        raise ValidationError("It's already resolved.", code="resolved")
    request.resolved_at = resolved_at or timezone.now()
    request.resolution = resolution
    request.resolved_by = asdict(context.actor)
    request.full_clean()
    request.save(update_fields=["resolved_at", "resolution", "resolved_by"])
    return request


# Only for the services above, in their transaction


def lock(context, asset, allowed):
    """Nobody can take the permission away any more, or change the asset, until the end."""
    lock_authority(context)
    locking = Asset.objects.visible_to(context).select_for_update(
        of=("self",), no_key=True
    )
    locking.get(pk=asset.pk)
    # That can have waited, and a grant can have expired by now. What the policy looks at comes
    # with the query, so it takes a new one, with the time as it is now.
    asset = Asset.objects.visible_to(context).get(pk=asset.pk)
    if not allowed(context, asset):
        raise PermissionDenied
    return asset


def open_request(context, asset, **values):
    represented = context.on_behalf_of
    return MaintenanceRequest.objects.create(
        asset=asset,
        requested_by=asdict(context.actor),
        requested_for=asdict(represented) if represented else None,
        grant_id=context.grant_id or "",
        correlation_id=context.correlation_id,
        **values,
    )


def find_receipt(context, asset, payload):
    """
    Two copies of a command have the same caller, whose row is locked, so the second one
    comes here after the first is done. The constraint is for whoever forgets that lock.
    """
    receipt = Receipt.objects.of(context).first()
    command = context.command
    intent = (command.operation, command.version, asset.pk, payload)
    if receipt and receipt.intent != intent:
        raise CommandReused
    return receipt


def save_receipt(context, request, payload, effect):
    command = context.command
    return Receipt.objects.create(
        **Receipt.identity(context),
        workspace_id=request.asset.workspace_id,
        operation=command.operation,
        version=command.version,
        asset_id=request.asset_id,
        payload=payload,
        request=request,
        effect=effect,
        observed_at=command.observed_at,
        received_at=command.received_at,
        correlation_id=context.correlation_id,
    )
