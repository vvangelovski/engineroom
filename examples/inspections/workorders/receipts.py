"""What the adapters for partners and devices share. It knows of neither."""

from django.db import transaction

from .models import Receipt


def submit(exposure, context, record_id, data):
    """
    Have an exposure do the command, and return the outcome with the receipt. An outcome has
    the record and not what the service returned, so the receipt is read again. That's in the
    same transaction: the permission can't be taken away in between.
    """
    command = context.command
    with transaction.atomic():
        outcome = exposure.execute(
            context,
            record_id,
            operation=command.operation,
            version=command.version,
            data=data,
        )
        return outcome, Receipt.objects.of(context).get() if outcome.ok else None
