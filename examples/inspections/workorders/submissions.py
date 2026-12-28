"""
Inspections from the field, where an answer can get lost. The technician's app sends the same
command again until it hears something, and by then the inspection itself has changed the job:
the revision is another one, and there's nothing left to inspect. So a receipt is looked for
before ``execute()``, which would only see a conflict.

**Who sees a receipt** isn't the same question as who may inspect. It's whoever sent the
command, in the same workspace, for as long as the app still shows them the job. A job that's
done is still theirs. One that was assigned to someone else isn't, and neither is any job of
someone who has left. Then the answer is the same as if there had never been a receipt.

**The order of the locks** is that of ``access.py``: the user and the membership, then the work
order, and the receipt is last. Copies of a command have the same user, so they wait for each
other there, and the second one finds the receipt of the first.
"""

from collections.abc import Mapping

from django.db import IntegrityError, transaction

from engineroom import Status

from .access import lock_authority
from .forms import InspectionInput
from .models import InspectionReceipt, Workspace
from .operations import technician

REFUSALS = {
    Status.INVALID: "invalid",
    Status.UNAVAILABLE: "unavailable",
    Status.FORBIDDEN: "forbidden",
    Status.CONFLICT: "conflict",
    Status.UNSUPPORTED_VERSION: "unsupported_version",
}


@transaction.atomic
def submit_inspection(*, context, work_order_id, expected_revision, data):
    """
    Record it once, and give the same answer every time. The inspection and its receipt are
    saved in this transaction, or neither. A crash goes on to the caller, and leaves nothing.

    The receipt is looked for again when the inspection is refused. With the lock on the user
    that never finds one that the first look didn't. It's for a copy that came without waiting
    there, and has waited for the job or at the constraint.
    """
    lock_authority(context)
    command = {
        "work_order_id": work_order_id,
        "expected_revision": expected_revision,
        "answers": clean(data),
    }
    if answer := answer_again(context, **command):
        return answer
    try:
        with transaction.atomic():
            outcome = technician.execute(
                context,
                work_order_id,
                operation=context.command.operation,
                version=context.command.version,
                expected_revision=expected_revision,
                data=data,
                include_record=False,
            )
            if outcome.ok:
                return write_receipt(save_receipt(context, outcome.result, **command))
    except IntegrityError:
        # The inspection is undone. If it wasn't about the receipt, it's a crash.
        if answer := answer_again(context, **command):
            return answer
        raise
    return answer_again(context, **command) or refuse(
        REFUSALS[outcome.status], outcome.errors
    )


def clean(data):
    """
    The answers as they'd be recorded, or ``None`` if they wouldn't be. Two commands with the
    same ones want the same. To this form, no notes, null and empty ones are the same, and the
    service saves the same for them. For an operation where a missing value means "leave it as
    it is", the names that were sent would have to be compared too.
    """
    if not isinstance(data, Mapping):
        return None
    form = InspectionInput(data)
    known = all(name in form.fields for name in data)
    return form.cleaned_data if known and form.is_valid() else None


def answer_again(context, *, work_order_id, expected_revision, answers):
    """The answer to a command whose id was used before, or ``None`` if it wasn't."""
    receipt = InspectionReceipt.objects.of(context).first()
    if receipt is None:
        return None
    # The job that they ask for now. If the receipt is about another one, that's not told.
    job = technician.get(context, work_order_id)
    if job is None:
        return refuse("unavailable")
    before = (
        receipt.operation,
        receipt.version,
        str(receipt.work_order_id),
        receipt.expected_revision,
        receipt.answers,
    )
    command = context.command
    now = (command.operation, command.version, job.id, str(expected_revision), answers)
    return write_receipt(receipt) if now == before else refuse("command_reused")


def save_receipt(context, inspection, *, work_order_id, expected_revision, answers):
    command = context.command
    return InspectionReceipt.objects.create(
        **InspectionReceipt.identity(context),
        workspace=Workspace.objects.get(slug=context.workspace),
        operation=command.operation,
        version=command.version,
        work_order_id=inspection.work_order_id,
        expected_revision=str(expected_revision),
        answers=answers,
        inspection=inspection,
        received_at=command.received_at,
        correlation_id=context.correlation_id,
    )


def write_receipt(receipt):
    """Made of the receipt alone, so it's the same whatever has happened to the job."""
    return {
        "command_id": receipt.command_id,
        "status": "accepted",
        "inspection": str(receipt.inspection_id),
        "received_at": receipt.received_at.isoformat(),
    }


def refuse(code, fields=None):
    answer = {"status": "refused", "code": code}
    return {**answer, "fields": fields} if fields else answer
