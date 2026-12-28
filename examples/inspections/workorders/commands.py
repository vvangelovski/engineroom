from dataclasses import dataclass, fields
from datetime import datetime

from engineroom import CallContext


@dataclass(frozen=True, slots=True)
class Command:
    """Something that the caller wants done once, however often it's sent."""

    # The caller chose it, and sends the same one again when no answer came.
    id: str
    operation: str
    version: int
    received_at: datetime
    # When a device saw it, by its own clock.
    observed_at: datetime | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class CommandContext(CallContext):
    """A call that leaves a receipt. The services for maintenance and ``submissions.py``
    take no other."""

    command: Command

    @classmethod
    def of(cls, context, command):
        values = {field.name: getattr(context, field.name) for field in fields(context)}
        return cls(**values, command=command)
