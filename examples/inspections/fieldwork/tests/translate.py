"""
The explorer's examples, written in Fieldroom's messages. Only for the contract test, which has no
server: it shows what the two formats share. The real host doesn't use any of this.
"""

import json
from datetime import datetime
from pathlib import Path

from explorer import client as explorer

EXAMPLES = Path(explorer.__file__).parent / "examples"
PROTOCOL = Path(__file__).parent / "protocol"

# What the explorer's messages don't say. In a real answer all of this comes from the host.
HOST = {"workspace": "north", "account": {"id": "7", "label": "tess"}}
RESOURCE = "jobs"


def explorer_example(name):
    return json.loads((EXAMPLES / f"{name}.json").read_text())["answer"]


def protocol_example(name):
    return json.loads((PROTOCOL / f"{name}.json").read_text())


def translate_input(described):
    """The same facts under other names. Fieldroom has no word for the other limits."""
    unknown = described.keys() - {
        *("key", "type", "label", "required", "choices", "max_length")
    }
    if unknown:
        raise ValueError(f"Fieldroom can't say {', '.join(sorted(unknown))}.")
    found = {name: described[name] for name in ("key", "label", "required")}
    found["kind"] = described["type"]
    if "choices" in described:
        found["options"] = described["choices"]
    if "max_length" in described:
        found["max_length"] = described["max_length"]
    return found


def translate_get(name, revision):
    """The manifest and the snapshot that say the same as one answer to "get"."""
    record = explorer_example(name)["record"]
    listed = explorer_example("list")
    kinds = {"due_at": "datetime"}
    manifest = {
        "protocol": 1,
        "revision": revision,
        **HOST,
        "development": True,
        "resources": [
            {
                "key": RESOURCE,
                "label": listed["resource"]["label"],
                "fields": [
                    {**field, "kind": kinds.get(field["key"], "text")}
                    for field in listed["fields"]
                ],
                "list_display": [field["key"] for field in listed["fields"]],
                "actions": [
                    {
                        "key": operation["key"],
                        "label": operation["label"],
                        "version": operation["version"],
                        "offline": False,
                        "fields": [translate_input(i) for i in operation["inputs"]],
                    }
                    for operation in record["operations"]
                ],
            }
        ],
    }
    due = datetime.fromisoformat(record["values"]["due_at"])
    snapshot = {
        "resource": RESOURCE,
        "manifest_revision": revision,
        **HOST,
        "taken_at": "2026-12-28T12:00:00Z",
        "records": [
            {
                "id": record["id"],
                "revision": record["revision"],
                "values": {
                    **record["values"],
                    "due_at": due.isoformat().replace("+00:00", "Z"),
                },
                "actions": [operation["key"] for operation in record["operations"]],
            }
        ],
    }
    return manifest, snapshot


def translate_invalid(name):
    errors = explorer_example(name)["errors"]
    return {
        "error": {
            "code": "invalid_answers",
            "message": "",
            "fields": {k: v for k, v in errors.items() if k != "__all__"},
            "form": errors.get("__all__", []),
        }
    }
