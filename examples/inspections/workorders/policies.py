"""
Who can do what with a work order that they can see: it has to come from ``visible_to()``.
Interfaces ask before they show a button, and the services ask again before they write.
"""

from .models import Membership, WorkOrder

Role = Membership.Role
Status = WorkOrder.Status


def may_inspect(actor, work_order):
    is_theirs = work_order.assigned_to_id == actor.pk
    return work_order.status == Status.OPEN and (
        is_theirs or work_order.actor_role == Role.SUPERVISOR
    )


def may_assign(actor, work_order):
    office = [Role.DISPATCHER, Role.SUPERVISOR]
    return work_order.status == Status.OPEN and work_order.actor_role in office


def may_review(actor, work_order):
    return (
        work_order.status == Status.AWAITING_REVIEW
        and work_order.actor_role == Role.SUPERVISOR
    )
