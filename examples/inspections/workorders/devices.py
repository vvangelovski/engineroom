"""
What equipment sends, however it gets here. The connection says which device it is, and
nothing in the message can.
"""

import logging
import uuid
from datetime import UTC, timedelta

from django.utils.dateparse import parse_datetime

from engineroom import Status

from .commands import Command, CommandContext
from .identities import registered_ref
from .messages import BadMessage, is_command_id, is_text, is_version, read_message
from .models import Asset, Device
from .operations import faults

logger = logging.getLogger(__name__)

# How much a device's clock may be ahead. One that's far ahead would open a new request with
# every report that comes after a repair.
CLOCK_DRIFT = timedelta(minutes=5)

REFUSALS = {
    Status.INVALID: "invalid",
    Status.UNAVAILABLE: "unavailable",
    Status.FORBIDDEN: "forbidden",
    Status.CONFLICT: "event_reused",
    Status.UNSUPPORTED_VERSION: "unsupported_version",
}


def read_time(value):
    """In UTC, or ``None`` if it isn't a moment that everyone understands the same way."""
    try:
        moment = parse_datetime(value)
        return moment.astimezone(UTC) if moment and moment.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        return None


ENVELOPE = {
    "event_id": is_command_id,
    "operation": is_text,
    "version": is_version,
    "asset": is_text,
    "observed_at": read_time,
}


def receive(raw, *, issuer, key, received_at):
    """
    One message from the device that this connection belongs to. The answer is only given
    when everything is saved. With ``retryable`` the same message is worth sending again, and
    without it that would never help.
    """
    correlation_id = str(uuid.uuid4())
    try:
        return handle(raw, issuer, key, received_at, correlation_id)
    except BadMessage as problem:
        return refuse(problem.code, fields=problem.fields)
    except Exception:
        logger.exception("A device's message crashed: %s", correlation_id)
        return refuse("internal_error", retryable=True)


def refuse(code, *, fields=None, retryable=False):
    answer = {"status": "refused", "code": code, "retryable": retryable}
    return {**answer, "fields": fields} if fields else answer


def handle(raw, issuer, key, received_at, correlation_id):
    device = (
        Device.objects.filter(issuer=issuer, key=key, is_active=True)
        .exclude(asset=None)
        .select_related("asset__workspace")
        .first()
    )
    if device is None:
        return refuse("not_enrolled")
    envelope, data = read_message(raw, ENVELOPE)
    # A heartbeat or a temperature is nothing to decide about, so it's refused like anything
    # else. It would go to a store for telemetry, which isn't part of this example.
    if envelope["operation"] != "report_fault":
        return refuse("unsupported_operation")
    observed_at = read_time(envelope["observed_at"])
    if observed_at > received_at + CLOCK_DRIFT:
        return refuse("clock_ahead")
    ctx = CommandContext(
        actor=registered_ref("device", device),
        workspace=device.asset.workspace.slug,
        correlation_id=correlation_id,
        command=Command(
            id=envelope["event_id"],
            operation="report_fault",
            version=envelope["version"],
            received_at=received_at,
            observed_at=observed_at,
        ),
    )
    # Its own asset, or none: the tag is only there to notice a device on the wrong one.
    asset = Asset.objects.visible_to(ctx).filter(tag=envelope["asset"]).first()
    if asset is None:
        return refuse("unavailable")
    outcome = faults.execute(
        ctx,
        asset.pk,
        operation=ctx.command.operation,
        version=ctx.command.version,
        data=data,
        include_record=False,
    )
    if not outcome.ok:
        return refuse(REFUSALS[outcome.status], fields=outcome.errors)
    return write_receipt(outcome.result)


def write_receipt(receipt):
    """Name by name, since the receipt has more in it than the device is told."""
    return {
        "event_id": receipt.command_id,
        "status": "accepted",
        "received_at": receipt.received_at.isoformat(),
    }
