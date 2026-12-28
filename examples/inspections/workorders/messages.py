"""Reading JSON from someone who isn't trusted, before anything is done with it."""

import json
import re

COMMAND_ID = re.compile(r"[A-Za-z0-9._:-]{1,100}")


class BadMessage(Exception):
    def __init__(self, code, fields=None):
        super().__init__(code)
        self.code = code
        # {name: [{"message": …, "code": …}]}, as in an outcome.
        self.fields = fields or {}


def is_text(value):
    """Text that a database can keep. JSON can have half a character, or a zero."""
    if not isinstance(value, str) or "\0" in value:
        return False
    try:
        value.encode()
    except UnicodeEncodeError:
        return False
    return True


def is_command_id(value):
    return isinstance(value, str) and COMMAND_ID.fullmatch(value) is not None


def is_version(value):
    # To Python, true is 1.
    return type(value) is int


def read_message(raw, envelope):
    """
    What's in the envelope, as ``{name: check}``, and separately the rest, which is for the
    operation. A form makes text of anything, so what isn't text is refused here.
    """
    try:
        message = json.loads(raw)
    except (ValueError, RecursionError):
        raise BadMessage("malformed") from None
    if not isinstance(message, dict):
        raise BadMessage("malformed")
    problems = {}
    for name, check in envelope.items():
        if name not in message:
            problems[name] = [{"message": "This is required.", "code": "required"}]
        elif not check(message[name]):
            problems[name] = [{"message": "This isn't valid.", "code": "invalid"}]
    values = {name: message[name] for name in message if name not in envelope}
    for name, value in values.items():
        if not is_text(value):
            problems[name] = [{"message": "This has to be text.", "code": "invalid"}]
    if problems:
        raise BadMessage("invalid", problems)
    return {name: message[name] for name in envelope}, values
