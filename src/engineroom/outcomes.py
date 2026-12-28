from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Status(StrEnum):
    OK = "ok"
    INVALID = "invalid"
    UNAVAILABLE = "unavailable"
    FORBIDDEN = "forbidden"
    CONFLICT = "conflict"
    UNSUPPORTED_VERSION = "unsupported_version"


@dataclass(frozen=True)
class Outcome:
    """What came of an operation. Each interface makes its own response of it."""

    status: Status
    # The record as it is now, if the operation succeeded and the actor can still see it.
    record: Any = None
    # {field: [{"message": …, "code": …}]}, with "__all__" for the whole form.
    errors: dict = field(default_factory=dict)
    # The bound form with those errors, for an interface that shows Django forms.
    form: Any = field(default=None, repr=False, compare=False)

    @property
    def ok(self):
        return self.status is Status.OK
