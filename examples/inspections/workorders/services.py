"""
What can happen to a work order. Every function checks for itself who's asking and what they
have seen, so it's safe to call from anywhere.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from .models import Inspection, WorkOrder
from .policies import may_assign, may_inspect, may_review


class StaleWorkOrder(Exception):
    """The work order has changed since the caller looked."""


def lock(actor, workspace, work_order, expected_revision, allowed):
    """
    The work order as it is now, locked until the transaction ends. Someone who can't see it
    any more gets ``WorkOrder.DoesNotExist``, and doesn't hear that it changed.
    """
    locked = (
        WorkOrder.objects.visible_to(actor, workspace)
        .select_for_update(of=("self",))
        .get(pk=work_order.pk)
    )
    if str(expected_revision) != str(locked.revision):
        raise StaleWorkOrder
    if not allowed(actor, locked):
        raise PermissionDenied
    return locked


@transaction.atomic
def record_inspection(
    *, actor, workspace, work_order, expected_revision, result, notes=""
):
    work_order = lock(actor, workspace, work_order, expected_revision, may_inspect)
    inspection = Inspection(
        work_order=work_order,
        assignment_number=work_order.assignment_number,
        result=result,
        notes=notes,
        inspected_by=actor,
    )
    inspection.full_clean()
    inspection.save()
    work_order.status = WorkOrder.Status.AWAITING_REVIEW
    work_order.revision += 1
    work_order.save(update_fields=["status", "revision"])
    return inspection


@transaction.atomic
def assign(*, actor, workspace, work_order, expected_revision, assignee):
    work_order = lock(actor, workspace, work_order, expected_revision, may_assign)
    if not workspace.memberships.filter(user=assignee).exists():
        raise ValidationError({"assignee": "They don't work here."})
    work_order.assigned_to = assignee
    work_order.assignment_number += 1
    work_order.revision += 1
    work_order.save(update_fields=["assigned_to", "assignment_number", "revision"])
    return work_order


@transaction.atomic
def review(*, actor, workspace, work_order, expected_revision, approve):
    """Close it, or have someone look again."""
    work_order = lock(actor, workspace, work_order, expected_revision, may_review)
    if approve:
        work_order.status = WorkOrder.Status.CLOSED
    else:
        work_order.status = WorkOrder.Status.OPEN
        work_order.assignment_number += 1
    work_order.revision += 1
    work_order.save(update_fields=["status", "assignment_number", "revision"])
    return work_order
