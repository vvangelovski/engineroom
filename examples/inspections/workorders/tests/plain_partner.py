"""
What the exposure ``partner_requests`` does for one operation, in plain Django.
It's only here to compare the two. The queryset, policy, form, service and receipts are the
same, and so are the tests: see ``test_partner_api.py``.
"""

from types import SimpleNamespace

from django.core.exceptions import PermissionDenied, ValidationError

from engineroom import Outcome, Status

from ..forms import ServiceInput
from ..maintenance import CommandReused, request_service
from ..models import Asset
from ..policies import may_request_service


def execute(context, record_id, *, operation, version, data, include_record):
    """Takes what the exposure takes, so that the view can call either."""
    # What an exposure looks at by itself: who it's for.
    if context.actor.kind != "api_client" or not context.is_delegated:
        return Outcome(Status.UNAVAILABLE)
    if version != 1:
        return Outcome(Status.UNSUPPORTED_VERSION)
    try:
        asset = Asset.objects.visible_to(context).get(pk=record_id)
    except (Asset.DoesNotExist, ValueError):
        return Outcome(Status.UNAVAILABLE)
    if not may_request_service(context, asset):
        return Outcome(Status.FORBIDDEN)
    form = ServiceInput(data)
    unknown = {
        name: [{"message": "There's no such input.", "code": "unknown"}]
        for name in data
        if name not in form.fields
    }
    if unknown or not form.is_valid():
        errors = {**form.errors.get_json_data(), **unknown}
        return Outcome(Status.INVALID, errors=errors)
    try:
        receipt = request_service(context=context, asset=asset, **form.cleaned_data)
    except CommandReused:
        return Outcome(Status.CONFLICT)
    except PermissionDenied:
        return Outcome(Status.FORBIDDEN)
    except Asset.DoesNotExist:
        return Outcome(Status.UNAVAILABLE)
    except ValidationError as error:
        form.add_error(None, error)
        return Outcome(Status.INVALID, errors=form.errors.get_json_data())
    return Outcome(Status.OK, result=receipt)


partner_requests = SimpleNamespace(execute=execute)
