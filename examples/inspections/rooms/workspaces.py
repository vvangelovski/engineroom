"""Which workspace someone is working in, for interfaces without one in their address."""

from django.http import Http404
from workorders.models import Workspace
from workorders.workspaces import CONTRACTORS, STAFF, get_workspace

CHOSEN = "rooms_workspace"


def offices(user):
    """The workspaces where this person is dispatcher or supervisor."""
    if not user.is_authenticated:
        return Workspace.objects.none()
    return Workspace.objects.filter(
        memberships__user=user, memberships__role__in=STAFF
    ).order_by("name", "pk")


def current_office(request):
    """
    What they've chosen, if they still belong there, or else their first. The session only says
    which one. Kept for this request, because Backroom asks for every row.
    """
    if not hasattr(request, "_current_office"):
        found = list(offices(request.user))
        chosen = [w for w in found if w.slug == request.session.get(CHOSEN)]
        request._current_office = next(iter(chosen or found), None)
    return request._current_office


def contractor_workspace(request, slug):
    """The one that an editor chose for a block, if this visitor is a contractor there."""
    if not request.user.is_authenticated:
        return None
    try:
        return get_workspace(request, slug, CONTRACTORS)
    except Http404:
        return None
