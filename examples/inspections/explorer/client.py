"""
A client for any resource and operation that a server offers. It knows the messages and five
types of input, and nothing about what they're for. It needs only Python, and shows nothing:
``terminal.py`` does that.

It infers nothing about permission. An operation that was offered can be refused.
"""

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import date

FORMAT = 1
TYPES = ("text", "integer", "boolean", "date", "choice")
YES_AND_NO = {"y": True, "yes": True, "n": False, "no": False}
WHOLE_NUMBER = re.compile(r"[+-]?[0-9]{1,100}")


class NoAnswer(Exception):
    """Nothing that can be understood came back. If it was a write, it can have been done."""


class Refused(Exception):
    """The server said no, and did nothing."""

    def __init__(self, code, errors=None):
        super().__init__(code)
        self.code = code
        # {input: [{"message": …, "code": …}]}, with "__all__" for the whole form.
        self.errors = errors or {}


class Unsupported(Exception):
    """The operation requires answers that this client can't ask for."""

    def __init__(self, inputs):
        super().__init__(", ".join(input["type"] for input in inputs))
        self.inputs = inputs


def can_ask(input):
    if input["type"] == "choice":
        return isinstance(input.get("choices"), list)
    return input["type"] in TYPES


def read_answer(input, text):
    """
    What was typed, as it's sent. Nothing typed is ``""`` for a text and ``None`` for the rest,
    so that it's never taken for zero or no. A choice is typed as its place in the list.

    A ``ValueError`` is about what this type can't be. Whether an answer is required, or allowed,
    is for the server to say.
    """
    if input["type"] == "text":
        return text
    text = text.strip()
    if not text:
        return None
    match input["type"]:
        case "integer":
            if not WHOLE_NUMBER.fullmatch(text):
                raise ValueError("Write a whole number.")
            return int(text)
        case "boolean":
            if text.lower() not in YES_AND_NO:
                raise ValueError("Write y or n.")
            return YES_AND_NO[text.lower()]
        case "date":
            try:
                return date.fromisoformat(text).isoformat()
            except ValueError:
                raise ValueError("Write a date as 2026-12-31.") from None
        case "choice":
            places = {str(n): c for n, c in enumerate(input["choices"], 1)}
            if text not in places:
                raise ValueError("Choose one of the numbers.")
            return places[text]["value"]
    raise ValueError("This can't be asked here.")


def blank(input):
    return "" if input["type"] == "text" else None


@dataclass
class Draft:
    """A form that someone is filling in, for the record as they saw it."""

    resource: str
    record: dict
    operation: dict
    answers: dict
    errors: dict = field(default_factory=dict)
    # Of a message that nobody has answered. The next one has to be the same.
    command_id: str | None = None

    @property
    def inputs(self):
        return [input for input in self.operation["inputs"] if can_ask(input)]

    @property
    def left_out(self):
        """Not required, and nothing that this client can ask for."""
        return [input for input in self.operation["inputs"] if not can_ask(input)]


class Client:
    def __init__(self, send):
        """``send`` takes a message and returns the answer. Both are text."""
        self._send = send

    def resources(self):
        return self._ask("discover")["resources"]

    def records(self, resource, page=1):
        return self._ask("list", resource=resource, page=page)

    def record(self, resource, id):
        return self._ask("get", resource=resource, id=id)["record"]

    def start(self, resource, record, operation):
        """A ``Draft`` for an operation of this record. Raises ``Unsupported``."""
        missing = [i for i in operation["inputs"] if i["required"] and not can_ask(i)]
        if missing:
            raise Unsupported(missing)
        draft = Draft(resource, record, operation, {})
        draft.answers = {input["key"]: blank(input) for input in draft.inputs}
        return draft

    def submit(self, draft):
        """
        Returns the lines to show. After ``Refused`` the draft can be corrected and sent again.
        After ``NoAnswer`` it mustn't be changed: sent as it is, it's the same command, and the
        server can tell.
        """
        draft.command_id = draft.command_id or str(uuid.uuid4())
        draft.errors = {}
        try:
            answer = self._ask(
                "execute",
                resource=draft.resource,
                id=draft.record["id"],
                operation=draft.operation["key"],
                version=draft.operation["version"],
                revision=draft.record["revision"],
                command_id=draft.command_id,
                answers=draft.answers,
            )
        except Refused as refused:
            draft.command_id = None
            draft.errors = refused.errors
            raise
        return answer["result"]

    def refresh(self, draft):
        """
        The same operation for the record as it is now, or ``None`` if it isn't offered any more.
        Nothing is sent but the question. Someone who has lost access gets ``Refused``, and no
        draft. The answers are kept where they still fit, unless the version is another one: then
        the same answer can mean something else.
        """
        record = self.record(draft.resource, draft.record["id"])
        for operation in record["operations"]:
            if operation["key"] == draft.operation["key"]:
                break
        else:
            return None
        new = self.start(draft.resource, record, operation)
        if operation["version"] == draft.operation["version"]:
            before = {input["key"]: input for input in draft.inputs}
            for input in new.inputs:
                old = before.get(input["key"])
                if old and fits(draft.answers[input["key"]], old, input):
                    new.answers[input["key"]] = draft.answers[input["key"]]
        return new

    def _ask(self, action, **values):
        message = json.dumps({"format": FORMAT, "action": action, **values})
        try:
            answer = json.loads(self._send(message))
        except (OSError, ValueError):
            raise NoAnswer("No answer came.") from None
        if not isinstance(answer, dict) or "format" not in answer:
            raise NoAnswer("The answer can't be understood.")
        if answer["format"] != FORMAT:
            raise NoAnswer(
                f"The answer is in format {answer['format']}, and this client reads {FORMAT}."
            )
        if answer.get("status") == "ok":
            return answer
        if answer.get("status") != "refused" or answer["code"] == "internal_error":
            raise NoAnswer("Something went wrong on the server.")
        raise Refused(answer["code"], answer.get("errors"))


def fits(value, old, new):
    if old["type"] != new["type"]:
        return False
    if new["type"] != "choice" or value is None:
        return True
    return value in [choice["value"] for choice in new["choices"]]
