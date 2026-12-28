"""
JSON for the systems of partners. Each view chooses its exposure. The caller can't, and
neither can it say who it is or in which workspace: that comes from its credentials.
"""

import logging
import uuid
from dataclasses import replace
from functools import wraps

from django.core.exceptions import RequestDataTooBig, ValidationError
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from engineroom import CallContext, Status

from .commands import Command, CommandContext
from .credentials import get_caller
from .identities import user_ref
from .messages import BadMessage, is_command_id, is_version, read_message
from .models import Grant
from .operations import partner_assets, partner_requests
from .policies import may_use_partner_api

logger = logging.getLogger(__name__)

MAX_BODY = 10_000
REFUSALS = {
    Status.INVALID: (422, "invalid"),
    Status.UNAVAILABLE: (404, "not_found"),
    Status.FORBIDDEN: (403, "forbidden"),
    Status.CONFLICT: (409, "command_reused"),
    Status.UNSUPPORTED_VERSION: (422, "unsupported_version"),
}


class Refusal(Exception):
    def __init__(self, status, code, fields=None, headers=None):
        super().__init__(code)
        self.status, self.code = status, code
        self.fields, self.headers = fields, headers


def error(status, code, *, fields=None, headers=None, retryable=False):
    """``retryable`` is for the same command again, unchanged and with the same id."""
    body = {"code": code, "retryable": retryable}
    if fields:
        body["fields"] = fields
    return JsonResponse({"error": body}, status=status, headers=headers)


def partner_view(method):
    """A view that's called with a context, for a client that may use this at all."""

    def decorate(view):
        @csrf_exempt  # There are no cookies here for another site to use.
        @wraps(view)
        def wrapper(request, **kwargs):
            correlation_id = str(uuid.uuid4())
            try:
                if request.method != method:
                    headers = {"Allow": method}
                    raise Refusal(405, "method_not_allowed", headers=headers)
                caller = get_caller(request)
                if caller is None:
                    headers = {"WWW-Authenticate": "Bearer"}
                    raise Refusal(401, "unauthenticated", headers=headers)
                ctx = CallContext(
                    actor=caller.actor,
                    workspace=caller.workspace,
                    correlation_id=correlation_id,
                )
                # Without this, a client that has no contract would get an empty list, just
                # as one that has a contract for nothing yet.
                if not may_use_partner_api(ctx):
                    raise Refusal(403, "no_contract")
                response = view(request, ctx, **kwargs)
            except Refusal as refusal:
                response = error(
                    refusal.status,
                    refusal.code,
                    fields=refusal.fields,
                    headers=refusal.headers,
                )
            except Exception:
                # Django's own page would be HTML, with the local variables in it.
                logger.exception("A partner's call crashed: %s", correlation_id)
                response = error(500, "internal_error", retryable=True)
            response["Request-Id"] = correlation_id
            response["Cache-Control"] = "no-store"
            return response

        return wrapper

    return decorate


def write_asset(record):
    """Name by name, so that nothing else of a record gets out."""
    return {"id": record.id, "label": record.fields["label"]}


def write_receipt(receipt):
    return {
        "command_id": receipt.command_id,
        "status": "accepted",
        "request": str(receipt.request_id),
        "received_at": receipt.received_at,
    }


@partner_view("GET")
def asset_list(request, ctx):
    query = request.GET.dict()
    options = {name: query.pop(name) for name in ["page", "page_size"] if name in query}
    try:
        page = partner_assets.list(ctx, filters=query, **options)
    except ValidationError as problem:
        raise Refusal(400, problem.code) from None
    return JsonResponse(
        {
            "assets": [write_asset(record) for record in page],
            "page": page.number,
            "pages": page.paginator.num_pages,
        }
    )


@partner_view("GET")
def asset_detail(request, ctx, asset_id):
    record = partner_assets.get(ctx, asset_id)
    if record is None:
        raise Refusal(404, "not_found")
    return JsonResponse(write_asset(record))


@partner_view("POST")
def request_create(request, ctx, asset_id):
    ctx = delegate(request, ctx)
    envelope, data = read_body(request)
    command = Command(
        id=envelope["command_id"],
        operation="request_service",
        version=envelope["version"],
        received_at=timezone.now(),
    )
    ctx = CommandContext.of(ctx, command)
    outcome = partner_requests.execute(
        ctx,
        asset_id,
        operation=command.operation,
        version=command.version,
        data=data,
        include_record=False,
    )
    if not outcome.ok:
        status, code = REFUSALS[outcome.status]
        raise Refusal(status, code, fields=outcome.errors)
    # The same for the first time and for every copy.
    return JsonResponse(write_receipt(outcome.result), status=201)


def delegate(request, ctx):
    """
    The header only names a grant. For whom it is comes from our own row, and the service
    looks whether it's good for this. A wrong one is refused here already, before the asset,
    so that the answer says nothing about that.
    """
    named = request.headers.get("Grant-Id")
    if not named:
        raise Refusal(403, "grant_required")
    grant = Grant.objects.held_by(ctx.actor, ctx.workspace, named).first()
    if grant:
        ctx = replace(ctx, on_behalf_of=user_ref(grant.user), grant_id=str(grant.key))
    if grant is None or not Grant.objects.live(ctx).exists():
        raise Refusal(403, "grant_not_valid")
    return ctx


def read_body(request):
    if request.content_type != "application/json":
        raise Refusal(415, "not_json")
    try:
        body = request.body
    except RequestDataTooBig:
        raise Refusal(413, "too_large") from None
    if len(body) > MAX_BODY:
        raise Refusal(413, "too_large")
    try:
        return read_message(body, {"command_id": is_command_id, "version": is_version})
    except BadMessage as problem:
        status = 400 if problem.code == "malformed" else 422
        raise Refusal(status, problem.code, fields=problem.fields) from None
