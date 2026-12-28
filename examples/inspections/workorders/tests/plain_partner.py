"""
What ``submit()`` and the exposure ``partner_requests`` do for one operation, in plain Django.
It's only here to compare the two. The queryset, policy, form, service and receipts are the
same, and so are the tests: see ``test_partner_api.py``.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from engineroom import Outcome, Status

from ..forms import ServiceInput
from ..maintenance import CommandReused, request_service
from ..models import Asset
from ..policies import may_request_service


@transaction.atomic
def submit(exposure, context, record_id, data):
    # What an exposure looks at by itself: who it's for.
    if context.actor.kind != "api_client" or not context.is_delegated:
        return Outcome(Status.UNAVAILABLE), None
    if context.command.version != 1:
        return Outcome(Status.UNSUPPORTED_VERSION), None
    try:
        asset = Asset.objects.visible_to(context).get(pk=record_id)
    except (Asset.DoesNotExist, ValueError):
        return Outcome(Status.UNAVAILABLE), None
    if not may_request_service(context, asset):
        return Outcome(Status.FORBIDDEN), None
    form = ServiceInput(data)
    unknown = {
        name: [{"message": "There's no such input.", "code": "unknown"}]
        for name in data
        if name not in form.fields
    }
    if unknown or not form.is_valid():
        errors = {**form.errors.get_json_data(), **unknown}
        return Outcome(Status.INVALID, errors=errors), None
    try:
        # The service returns the receipt, so there's no need to read it again.
        receipt = request_service(context=context, asset=asset, **form.cleaned_data)
    except CommandReused:
        return Outcome(Status.CONFLICT), None
    except PermissionDenied:
        return Outcome(Status.FORBIDDEN), None
    except Asset.DoesNotExist:
        return Outcome(Status.UNAVAILABLE), None
    except ValidationError as error:
        form.add_error(None, error)
        return Outcome(Status.INVALID, errors=form.errors.get_json_data()), None
    return Outcome(Status.OK), receipt
