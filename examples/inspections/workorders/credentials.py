"""
Which client is calling. This is for the example, and not for production: a token that never
expires, no limit on attempts, and no way for a partner to get another one. The setting
``PARTNER_CREDENTIALS`` names the function to use instead of ``read_token``.
"""

import hashlib
import secrets
from dataclasses import dataclass

from django.conf import settings
from django.utils.module_loading import import_string

from engineroom import ActorRef

from .identities import registered_ref
from .models import ClientCredential


@dataclass(frozen=True, slots=True)
class Caller:
    actor: ActorRef
    workspace: str


def get_caller(request):
    """A ``Caller`` from our own records, or ``None``."""
    return import_string(settings.PARTNER_CREDENTIALS)(request)


def digest(token):
    # Enough for a token that was drawn at random. It wouldn't be for a password.
    return hashlib.sha256(token.encode()).hexdigest()


def read_token(request):
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer":
        return None
    credential = (
        ClientCredential.objects.filter(
            digest=digest(token), revoked_at=None, client__is_active=True
        )
        .select_related("client", "workspace")
        .first()
    )
    if credential is None:
        return None
    return Caller(
        actor=registered_ref("api_client", credential.client),
        workspace=credential.workspace.slug,
    )


def issue_token(client, workspace):
    """The only time that anyone sees it: just its digest is saved."""
    token = secrets.token_urlsafe(32)
    ClientCredential.objects.create(
        client=client, workspace=workspace, digest=digest(token)
    )
    return token
