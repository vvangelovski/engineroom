"""
Who's calling, in this project. A user, a client of the API and a device are different kinds,
and each kind has keys of its own: client 7 is not user 7.
"""

import uuid

from engineroom import ActorRef, CallContext

# This site itself vouches for its users. Clients and devices have their issuer in their row.
USERS = "inspections"


def user_ref(user):
    return ActorRef("user", USERS, str(user.pk))


def registered_ref(kind, registered):
    """For a row of ``ApiClient`` or ``Device``."""
    return ActorRef(kind, registered.issuer, registered.key)


def user_key(actor):
    """The primary key of a user, or ``None`` for any other actor."""
    is_user = actor.kind == "user" and actor.issuer == USERS
    # isdecimal() also takes digits of other scripts, that int() reads as the same number.
    if is_user and actor.key.isascii() and actor.key.isdecimal():
        return int(actor.key)
    return None


def context_for(request, workspace):
    """A signed-in user, who has been found to belong to the workspace."""
    return CallContext(
        actor=user_ref(request.user),
        workspace=workspace.slug,
        correlation_id=str(uuid.uuid4()),
    )
