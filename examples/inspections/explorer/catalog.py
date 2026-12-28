"""
What a generic client can find, and the words for it. This is the list of everything that it
can ever reach: the engine knows of more, and none of that is looked up.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from django.forms.utils import pretty_name
from workorders.operations import partner_requests, technician
from workorders.policies import may_act_for_someone, may_use_technician_app


@dataclass(frozen=True)
class Presentation:
    """How one operation looks to a client."""

    label: str
    # The lines to show of what the service returned, as {label: value}. The result itself
    # never goes out, so without this a client only hears that it worked.
    acknowledge: Callable = lambda result: {}
    # What a conflict means. "stale" is about the record, and seeing it again helps.
    # "command_reused" is about the message, and it doesn't.
    conflict: str = "stale"


@dataclass(frozen=True)
class Entry:
    key: str
    label: str
    # From engine.expose()
    exposure: Any
    # Whether this caller hears of the resource at all, also when it's empty. Called with the
    # context. Saying yes gives no access to any record.
    may_discover: Callable
    # {field: label}. What's exposed and isn't here doesn't go out.
    fields: Mapping
    operations: Mapping = field(default_factory=dict)

    def present(self, operation):
        return self.operations.get(operation) or Presentation(pretty_name(operation))


CATALOG = (
    Entry(
        key="jobs",
        label="Your jobs",
        exposure=technician,
        may_discover=may_use_technician_app,
        fields={"asset_label": "Asset", "due_at": "Due", "status_label": "Status"},
        operations={
            "inspect": Presentation(
                "Record an inspection",
                acknowledge=lambda inspection: {
                    "Inspection": str(inspection.pk),
                    "Result": inspection.get_result_display(),
                },
            )
        },
    ),
    Entry(
        key="service",
        label="Equipment to request service for",
        exposure=partner_requests,
        may_discover=may_act_for_someone,
        fields={"label": "Equipment"},
        operations={
            "request_service": Presentation(
                "Request service",
                acknowledge=lambda receipt: {
                    "Request": str(receipt.request_id),
                    "Received": receipt.received_at,
                },
                conflict="command_reused",
            )
        },
    ),
)
