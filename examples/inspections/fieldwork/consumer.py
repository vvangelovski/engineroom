"""
A client that knows version 1 of Fieldroom's messages, and nothing about what they're for. It needs
only Python, has no screen and stores nothing. It isn't Fieldroom's own client.

It never decides whether something is allowed. An action that was offered can be refused.
"""

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import date

PROTOCOL = 1
YES_AND_NO = {"yes": True, "no": False}
# The server can say these before it looks whether the command was done already.
UNSETTLED = ("not_signed_in", "not_allowed")


class NotUnderstood(Exception):
    """An answer that this client can't use, or that belongs to somebody else."""


class Uncertain(Exception):
    """Nobody knows whether the command was done. Only the very same one may follow."""


class Refused(Exception):
    """The server said no, and did nothing this time."""

    def __init__(self, code, details):
        super().__init__(code)
        self.code = code
        self.details = details


class Unsupported(Exception):
    """The action requires answers that this client can't ask for."""

    def __init__(self, fields):
        names = ", ".join(f"{field['label']} ({field['kind']})" for field in fields)
        super().__init__(f"This client has to be updated to ask for: {names}")
        self.fields = fields


@dataclass
class Control:
    """One question, made of the description of a field."""

    key: str
    kind: str
    label: str
    required: bool
    options: list

    @property
    def shown_options(self):
        return [option["label"] for option in self.options]

    def read(self, text):
        """What was typed or picked, as it's sent. Nothing at all is ``None``."""
        if text == "":
            return None
        match self.kind:
            case "text":
                return text
            case "boolean":
                if text not in YES_AND_NO:
                    raise ValueError("Pick yes or no.")
                return YES_AND_NO[text]
            case "date":
                if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
                    raise ValueError("Write a date as 2026-12-31.")
                return date.fromisoformat(text).isoformat()
            case "choice":
                # Somebody picks what they see, and never sees the value.
                values = [o["value"] for o in self.options if o["label"] == text]
                if len(values) != 1:
                    raise ValueError("Pick one of what's shown.")
                return values[0]
        raise ValueError("This can't be asked here.")

    def fits(self, answer):
        if answer is None:
            return True
        match self.kind:
            case "choice":
                return answer in [option["value"] for option in self.options]
            case "boolean":
                return isinstance(answer, bool)
            case _:
                return isinstance(answer, str)


def can_ask(field):
    if field["kind"] == "choice":
        return bool(field.get("options"))
    return field["kind"] in ("text", "boolean", "date")


@dataclass
class Draft:
    """An action that somebody is filling in, for the record as they saw it."""

    # The workspace and the id of the account. Somebody else's record can have the same id.
    owner: tuple
    resource: str
    record: dict
    action: dict
    answers: dict = field(default_factory=dict)
    # {key: [message]}, with None for the whole form.
    errors: dict = field(default_factory=dict)
    # Of a command that nobody has answered.
    command_id: str | None = None

    def __post_init__(self):
        missing = [f for f in self.action["fields"] if f["required"] and not can_ask(f)]
        if missing:
            raise Unsupported(missing)
        self.answers = {control.key: None for control in self.controls} | self.answers

    @property
    def controls(self):
        return [
            Control(
                f["key"], f["kind"], f["label"], f["required"], f.get("options", [])
            )
            for f in self.action["fields"]
            if can_ask(f)
        ]

    @property
    def left_out(self):
        """Not required, and nothing that this client can ask for."""
        return [f for f in self.action["fields"] if not can_ask(f)]

    def check_settled(self):
        if self.command_id:
            raise ValueError(
                "The last command may have been done. Send it again first."
            )

    def fill(self, answer):
        """
        ``answer`` is somebody at the screen. It gets each label and returns what they type or
        pick, or ``None`` if they leave it as it is.
        """
        self.check_settled()
        for control in self.controls:
            text = answer(control.label)
            if text is not None:
                self.answers[control.key] = control.read(text)


class Consumer:
    def __init__(self, send):
        """
        ``send(method, path, body)`` returns the status and the text of the answer, and raises
        an ``OSError`` if there's none. It adds who's asking, which this client doesn't know.
        """
        self._send = send
        self._clear()

    def sync(self):
        """Everything anew. After a refusal nothing of the last time is left."""
        self._clear()
        for _ in range(2):
            manifest = self._ask("GET", "v1/manifest")
            if manifest.get("protocol") != PROTOCOL:
                raise NotUnderstood("The server speaks another version.")
            snapshots = {}
            for resource in manifest["resources"]:
                snapshot = self._ask("GET", f"v1/resources/{resource['key']}")
                for name in ["workspace", "account"]:
                    if snapshot[name] != manifest[name]:
                        raise NotUnderstood("These are somebody else's records.")
                snapshots[resource["key"]] = snapshot
            # Otherwise the forms changed in between.
            if all(
                snapshot["manifest_revision"] == manifest["revision"]
                for snapshot in snapshots.values()
            ):
                break
        else:
            raise NotUnderstood("The forms keep changing.")
        self.manifest = manifest
        self.snapshots = snapshots

    @property
    def owner(self):
        """Whose records these are, or ``None`` before ``sync()`` and after it failed."""
        if self.manifest is None:
            return None
        return self.manifest["workspace"], self.manifest["account"]["id"]

    @property
    def resources(self):
        return self.manifest["resources"] if self.manifest else []

    def records(self, resource):
        return self.snapshots[resource]["records"]

    def actions(self, resource, record_id):
        """Those that this very record has."""
        record = self._find_record(resource, record_id)
        (described,) = [r for r in self.resources if r["key"] == resource]
        allowed = record["actions"] if record else []
        return [action for action in described["actions"] if action["key"] in allowed]

    def open(self, resource, record_id, action_key):
        """A ``Draft``. Raises ``Unsupported``, or ``LookupError`` if it isn't offered."""
        for action in self.actions(resource, record_id):
            if action["key"] == action_key:
                record = self._find_record(resource, record_id)
                return Draft(self.owner, resource, record, action)
        raise LookupError("This isn't offered.")

    def reopen(self, draft):
        """
        After ``sync()``: the same action as it is now, or ``None`` if it's gone. The answers that
        still fit are kept, for somebody to look at again. Nothing is sent.

        A ``ValueError`` if the last command may have been done: the new draft would be another
        command, and could do it twice.
        """
        self._check_owner(draft)
        draft.check_settled()
        try:
            new = self.open(draft.resource, draft.record["id"], draft.action["key"])
        except LookupError:
            return None
        for control in new.controls:
            answer = draft.answers.get(control.key)
            if control.fits(answer):
                new.answers[control.key] = answer
        return new

    def submit(self, draft):
        """
        Returns the receipt. After ``Refused`` the draft can be corrected and is a new command.
        After ``Uncertain`` this sends the same one, until an answer says what came of it.
        """
        self._check_owner(draft)
        was_uncertain = draft.command_id is not None
        draft.command_id = draft.command_id or str(uuid.uuid4())
        draft.errors = {}
        path = "v1/resources/{}/{}/actions/{}".format(
            draft.resource, draft.record["id"], draft.action["key"]
        )
        command = {
            "command_id": draft.command_id,
            "base_revision": draft.record["revision"],
            "action_version": draft.action["version"],
            "answers": {k: v for k, v in draft.answers.items() if v is not None},
        }
        try:
            return self._read_receipt(draft, self._ask("POST", path, command))
        except Refused as refused:
            if not (was_uncertain and refused.code in UNSETTLED):
                draft.command_id = None
            found = {**refused.details.get("fields", {})}
            if general := refused.details.get("form"):
                found[None] = general
            draft.errors = {k: [e["message"] for e in v] for k, v in found.items()}
            raise

    def receipt(self, draft):
        """For a command without an answer. ``Refused`` only means that it wasn't done yet."""
        self._check_owner(draft)
        answer = self._ask("GET", f"v1/commands/{draft.command_id}")
        return self._read_receipt(draft, answer)

    def _check_owner(self, draft):
        if draft.owner != self.owner:
            raise NotUnderstood("This is somebody else's draft.")

    def _read_receipt(self, draft, answer):
        """Anything but the receipt of this very command leaves it uncertain."""
        if (
            answer.get("command_id") != draft.command_id
            or answer.get("outcome") != "accepted"
            or not isinstance(answer.get("revision", 0), str | None)
        ):
            raise Uncertain("This isn't the receipt of the command.")
        return answer

    def _clear(self):
        self.manifest = None
        self.snapshots = {}

    def _find_record(self, resource, record_id):
        for record in self.records(resource):
            if record["id"] == record_id:
                return record
        return None

    def _ask(self, method, path, body=None):
        try:
            status, text = self._send(method, path, body and json.dumps(body))
        except OSError:
            raise Uncertain("No answer came.") from None
        if status == 429 or status >= 500:
            raise Uncertain(f"The server answered {status}.")
        try:
            answer = json.loads(text)
        except ValueError:
            answer = None
        if not isinstance(answer, dict):
            raise Uncertain("The answer can't be read.")
        if status != 200:
            error = answer.get("error", {})
            raise Refused(error.get("code", str(status)), error)
        return answer
