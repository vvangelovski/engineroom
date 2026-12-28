"""
Made-up callers for trying it out: a name instead of signing in. A real host would find out who's
calling from a session or a credential, and nothing else would be different.
"""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import CommandError
from workorders.identities import registered_ref, user_ref
from workorders.models import Grant

from .host import Caller

TECHNICIAN = "explorer-technician"
SOUTH_TECHNICIAN = "explorer-south-technician"
VISITOR = "explorer-visitor"


def user_in(username, workspace):
    def find():
        user = get_user_model().objects.filter(username=username).first()
        return user and Caller(actor=user_ref(user), workspace=workspace)

    return find


def find_partner():
    """Acme, for the user who has granted it something."""
    grants = Grant.objects.filter(client__key="acme", client__issuer="partners")
    grant = grants.select_related("client", "user", "workspace").first()
    return grant and Caller(
        actor=registered_ref("api_client", grant.client),
        workspace=grant.workspace.slug,
        on_behalf_of=user_ref(grant.user),
        grant_id=str(grant.key),
    )


PROFILES = {
    "technician-demo": user_in(TECHNICIAN, "north"),
    "south-technician-demo": user_in(SOUTH_TECHNICIAN, "south"),
    "visitor-demo": user_in(VISITOR, "north"),
    "partner-demo": find_partner,
}


def check_demo():
    """Whoever can run these commands is whoever they say. That's for your own computer."""
    if not getattr(settings, "EXPLORER_DEMO", False):
        raise CommandError("This is only for a demo, with EXPLORER_DEMO = True.")


def get_caller(profile):
    caller = PROFILES[profile]()
    if caller is None:
        raise CommandError("There's no such person yet. Run: explore_demo setup")
    return caller
