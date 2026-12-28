"""Who's asking, and for which workspace. A device decides neither."""

import uuid

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from fieldroom.development import DevelopmentSite
from workorders.access import lock_authority
from workorders.identities import user_ref
from workorders.policies import may_use_technician_app

from engineroom import CallContext


class Site(DevelopmentSite):
    """
    Made-up tokens, that only work with ``DEBUG``. A real project finds the user and the
    workspace by a credential, and the rest stays the same.
    """

    def authenticate(self, request):
        user = super().authenticate(request)
        token = request.headers.get("Authorization", "").partition(" ")[2]
        workspace = settings.FIELDWORK_WORKSPACES.get(token)
        if user is None or workspace is None:
            return None
        request.call = CallContext(
            actor=user_ref(user),
            workspace=workspace,
            correlation_id=str(uuid.uuid4()),
        )
        if request.method == "POST":
            # Before Fieldroom takes the receipt and the job. The project's other writes take
            # these first and the job last, so in Fieldroom's own order two of the same person
            # could wait for each other. It also makes the answer below final. See access.py.
            lock_authority(request.call)
        # Fieldroom tells everyone who's signed in about every resource. So who may hear of
        # them is decided here, for all of them at once: 403, and not an empty queue.
        if not may_use_technician_app(request.call):
            raise PermissionDenied
        return user

    @property
    def urls(self):
        """Fieldroom's own. Finding out who sends a command is in the transaction of the command."""
        patterns, *names = super().urls
        for pattern in patterns:
            if pattern.name == "command":
                pattern.callback = transaction.atomic(pattern.callback)
        return patterns, *names

    def get_workspace(self, request):
        return request.call.workspace
