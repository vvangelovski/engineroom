from dataclasses import dataclass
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
    """A call that leaves a receipt. The services for maintenance take no other."""

    command: Command
