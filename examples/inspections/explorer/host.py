"""
Between a generic client and this project. JSON comes in and JSON goes out, in a format that's
only an experiment. Who's calling is known before any message is read, and none can change it.

Four questions, that are never mixed up:

1. May they hear of the resource? ``may_discover`` of the catalog, for every message.
2. Which records may they read? The scope and restriction of the exposure.
3. What can they do with this record? The policy of each operation, when it's read.
4. May they do it now? ``execute()`` asks 2 and 3 again, and so does the service with its locks.
"""

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime

from django.core.exceptions import ValidationError
from django.utils import timezone
from workorders.commands import Command, CommandContext
from workorders.messages import is_command_id, is_text, is_version

from engineroom import ActorRef, CallContext, Status

logger = logging.getLogger(__name__)

# Of the messages. An operation has a version of its own, and a record a revision.
FORMAT = 1
REFUSALS = {
    Status.INVALID: "invalid",
    Status.UNAVAILABLE: "unavailable",
    Status.FORBIDDEN: "forbidden",
    Status.UNSUPPORTED_VERSION: "unsupported_version",
}


def is_revision(value):
    return value is None or is_text(value)


def is_object(value):
    return isinstance(value, dict)


# What each message has to have, and nothing else. There's no place for an identity.
MESSAGES = {
    "discover": {},
    # A page is a whole number, as a version is.
    "list": {"resource": is_text, "page": is_version},
    "get": {"resource": is_text, "id": is_text},
    "execute": {
        "resource": is_text,
        "id": is_text,
        "operation": is_text,
        "version": is_version,
        "revision": is_revision,
        "command_id": is_command_id,
        "answers": is_object,
    },
}
OPTIONAL = {"list": {"page_size": is_version}}


@dataclass(frozen=True)
class Caller:
    """Found out by trusted code."""

    actor: ActorRef
    workspace: str
    on_behalf_of: ActorRef | None = None
    grant_id: str | None = None


class Refusal(Exception):
    def __init__(self, code, **details):
        super().__init__(code)
        self.answer = {"status": "refused", "code": code, **details}


class Host:
    """What one caller can reach. It keeps no answer: everything is asked anew."""

    def __init__(self, caller, catalog):
        self.caller = caller
        self.catalog = tuple(catalog)

    def handle(self, raw):
        """Any text, and always JSON as the answer."""
        correlation_id = str(uuid.uuid4())
        try:
            return write({"status": "ok", **self._answer(raw, correlation_id)})
        except Refusal as refusal:
            return write(refusal.answer)
        except Exception:
            # It can have been saved or not. The client is told to say so.
            logger.exception("A client's message crashed: %s", correlation_id)
            return write(Refusal("internal_error", reference=correlation_id).answer)

    def _answer(self, raw, correlation_id):
        action, values = read(raw)
        ctx = CallContext(
            actor=self.caller.actor,
            workspace=self.caller.workspace,
            on_behalf_of=self.caller.on_behalf_of,
            grant_id=self.caller.grant_id,
            correlation_id=correlation_id,
        )
        if action == "discover":
            found = [entry for entry in self.catalog if entry.may_discover(ctx)]
            return {"resources": [describe(entry) for entry in found]}
        entry = self._find(ctx, values.pop("resource"))
        return getattr(self, f"_{action}")(ctx, entry, **values)

    def _find(self, ctx, key):
        for entry in self.catalog:
            if entry.key == key and entry.may_discover(ctx):
                return entry
        # The same for one that's hidden and one that isn't there.
        raise Refusal("unavailable")

    def _list(self, ctx, entry, page, page_size=None):
        try:
            found = entry.exposure.list(ctx, page=page, page_size=page_size)
        except ValidationError as error:
            raise Refusal(error.code) from None
        return {
            "resource": describe(entry),
            "fields": [
                {"key": key, "label": entry.fields[key]} for key in entry.fields
            ],
            "records": [write_record(entry, record) for record in found],
            "page": found.number,
            "pages": found.paginator.num_pages,
        }

    def _get(self, ctx, entry, id):
        record = entry.exposure.get(ctx, id)
        if record is None:
            raise Refusal("unavailable")
        return {"record": write_record(entry, record)}

    def _execute(
        self, ctx, entry, id, operation, version, revision, command_id, answers
    ):
        # A form makes text of anything.
        if wrong := [name for name in answers if not is_scalar(answers[name])]:
            error = {"message": "This isn't valid.", "code": "invalid"}
            raise Refusal("invalid", errors={name: [error] for name in wrong})
        command = Command(
            id=command_id,
            operation=operation,
            version=version,
            received_at=timezone.now(),
        )
        outcome = entry.exposure.execute(
            CommandContext.of(ctx, command),
            id,
            operation=operation,
            version=version,
            expected_revision=revision,
            data=answers,
            include_record=False,
        )
        if outcome.status is Status.INVALID:
            raise Refusal("invalid", errors=outcome.errors)
        if outcome.status is Status.CONFLICT:
            raise Refusal(entry.present(operation).conflict)
        if not outcome.ok:
            raise Refusal(REFUSALS[outcome.status])
        lines = entry.present(operation).acknowledge(outcome.result)
        return {
            "result": [
                {"label": label, "value": write_value(value)}
                for label, value in lines.items()
            ]
        }


def read(raw):
    try:
        message = json.loads(raw)
    except (ValueError, RecursionError):
        raise Refusal("malformed") from None
    if not isinstance(message, dict):
        raise Refusal("malformed")
    # To Python, true is 1.
    if type(message.get("format")) is not int or message.pop("format") != FORMAT:
        raise Refusal("unsupported_format")
    action = message.pop("action", None)
    if not is_text(action) or action not in MESSAGES:
        raise Refusal("unsupported_action")
    required, optional = MESSAGES[action], OPTIONAL.get(action, {})
    checks = {**required, **optional}
    if not required.keys() <= message.keys() <= checks.keys() or not all(
        checks[name](message[name]) for name in message
    ):
        raise Refusal("invalid_message")
    return action, message


def is_scalar(value):
    return value is None or type(value) in (bool, int) or is_text(value)


def write(answer):
    return json.dumps({"format": FORMAT, **answer}, allow_nan=False)


def describe(entry):
    return {"key": entry.key, "label": entry.label}


def write_record(entry, record):
    """Name by name, so that nothing else of a record gets out."""
    return {
        "id": record.id,
        "revision": record.revision,
        "values": {name: write_value(record.fields[name]) for name in entry.fields},
        "operations": [
            {**operation, "label": entry.present(operation["key"]).label}
            for operation in record.operations
        ],
    }


def write_value(value):
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat(timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    if value is None or isinstance(value, str | int):
        return value
    # And not str(value), which can have anything in it.
    raise TypeError(f"A {type(value).__name__} can't be sent.")
