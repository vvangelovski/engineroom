from django.shortcuts import get_object_or_404

from .models import Membership, Workspace

STAFF = [Membership.Role.DISPATCHER, Membership.Role.SUPERVISOR]
CONTRACTORS = [Membership.Role.CONTRACTOR]


def get_workspace(request, slug, roles):
    """The workspace in the address, for someone with one of these roles in it."""
    return get_object_or_404(
        Workspace,
        slug=slug,
        memberships__user=request.user,
        memberships__role__in=roles,
    )
