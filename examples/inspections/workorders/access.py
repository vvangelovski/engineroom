"""
When a permission is final: as soon as a write has locked the rows that it depends on. Every
write takes them in the order of ``lock_authority()``, and only then looks at the policy.
After those comes the asset or work order, and the receipt is last.

Whoever takes a permission away has to change or delete one of the same rows, which waits for
the write or makes the write wait. A plain ``save()``, ``update()`` or ``delete()`` of the row
does that. The assets of a contract or grant are in tables of their own, so they're changed
with ``change_assets()``. Someone who changes more than one of these in a transaction has to
keep the order too.
"""

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from .identities import user_key
from .models import ApiClient, Contract, Device, Grant, Membership


def lock_authority(context):
    """
    Client, contracts, grant, user, membership, device. They stay as they are until the
    transaction ends. This says nothing about whether they allow anything.
    """
    actor, workspace = context.actor, context.workspace
    clients, devices = ApiClient.objects.none(), Device.objects.none()
    if actor.kind == "api_client":
        clients = ApiClient.objects.filter(issuer=actor.issuer, key=actor.key)
    if actor.kind == "device":
        devices = Device.objects.filter(issuer=actor.issuer, key=actor.key)
    grants = (
        Grant.objects.named(context) if context.on_behalf_of else Grant.objects.none()
    )
    user = user_key(context.on_behalf_of or actor)
    for rows in [
        clients,
        Contract.objects.filter(client__in=clients, workspace__slug=workspace),
        grants,
        get_user_model().objects.filter(pk=user),
        Membership.objects.filter(user=user, workspace__slug=workspace),
        devices,
    ]:
        # Without a key lock, or nobody could insert a row that refers to one of these.
        list(rows.order_by("pk").select_for_update(of=("self",), no_key=True))


def revoke_grant(grant):
    Grant.objects.filter(pk=grant.pk, revoked_at=None).update(revoked_at=timezone.now())


@transaction.atomic
def change_assets(holder, assets):
    """For a contract or a grant."""
    rows = type(holder).objects.select_for_update(no_key=True)
    rows.get(pk=holder.pk).assets.set(assets)
