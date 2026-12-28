"""
Who can do what with a work order or asset that they can see: it has to come from
``visible_to()`` with the same context. Interfaces ask before they show a button, and the
services ask again before they write.
"""

from .identities import user_key
from .models import Contract, Grant, Membership, WorkOrder

Role = Membership.Role
Status = WorkOrder.Status
OFFICE = [Role.DISPATCHER, Role.SUPERVISOR]


def may_inspect(context, work_order):
    user = user_key(context.actor)
    return (
        user is not None
        and work_order.status == Status.OPEN
        and (
            work_order.assigned_to_id == user
            or work_order.actor_role == Role.SUPERVISOR
        )
    )


def may_assign(context, work_order):
    return work_order.status == Status.OPEN and work_order.actor_role in OFFICE


def may_review(context, work_order):
    return (
        work_order.status == Status.AWAITING_REVIEW
        and work_order.actor_role == Role.SUPERVISOR
    )


def may_use_partner_api(context):
    """
    A contract, also if there's no equipment in it yet. Being a client isn't enough. This
    says nothing about which equipment, or what can be done with it.
    """
    return Contract.objects.of(context.actor, context.workspace).exists()


def may_use_technician_app(context):
    """
    A technician here, also without any jobs. As the page for contractors, the app is for one
    role: someone else who has a job uses the page of their own. This says nothing about which
    jobs, or what can be done with them.
    """
    technicians = Membership.objects.of(context.actor, context.workspace)
    return (
        not context.on_behalf_of and technicians.filter(role=Role.TECHNICIAN).exists()
    )


def may_act_for_someone(context):
    """
    A client with a contract and a live grant, from someone who still works here. This says
    nothing about which equipment, or what the grant is for.
    """
    return (
        context.on_behalf_of is not None
        and may_use_partner_api(context)
        and Grant.objects.live(context).exists()
        and Membership.objects.of(context.on_behalf_of, context.workspace).exists()
    )


def may_request_service(context, asset):
    """Only a client, for someone in the office who has granted it exactly this."""
    return (
        context.on_behalf_of is not None
        and "request_service" in asset.granted_operations
        and asset.represented_role in OFFICE
    )


def may_report_fault(context, asset):
    """``visible_to()`` gives a device only the asset that it's on."""
    return context.actor.kind == "device" and not context.on_behalf_of


def may_resolve(context, asset):
    office = Membership.objects.of(context.actor, context.workspace)
    return not context.on_behalf_of and office.filter(role__in=OFFICE).exists()
