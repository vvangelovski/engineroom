"""The client by itself, with the examples for a server. Nothing here needs Django's database."""

import ast
import json
import sys
from pathlib import Path

from django.test import SimpleTestCase
from workorders import operations

from .. import client as client_module
from .. import terminal as terminal_module
from ..catalog import CATALOG
from ..client import Client, NoAnswer, Refused, Unsupported, read_answer
from .definitions import VisitInput
from .test_examples import FOLDER


def example(name):
    return json.loads((FOLDER / f"{name}.json").read_text())["answer"]


class FakeServer:
    """Answers with what it was given, in that order, and remembers what it was sent."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.messages = []

    def __call__(self, raw):
        self.messages.append(json.loads(raw))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(answer)


class ClientTestCase(SimpleTestCase):
    def client_with(self, *answers):
        self.server = FakeServer(*answers)
        return Client(self.server)

    def draft(self, name="get", *answers, change=None, operation=0):
        """A form that was opened with an example. ``answers`` are for what comes after."""
        opened = example(name)
        if change:
            change(opened["record"]["operations"][operation]["inputs"])
        client = self.client_with(opened, *answers)
        record = client.record("jobs", "9001")
        return client, client.start("jobs", record, record["operations"][operation])


class ReadAnswerTests(SimpleTestCase):
    def input(self, type, **more):
        return {"key": "x", "type": type, "label": "X", "required": False, **more}

    def test_what_can_be_typed(self):
        choices = [{"value": "0", "label": "None"}, {"value": "b", "label": "Belt"}]
        for type, text, value in [
            ("text", " as it is ", " as it is "),
            ("text", "0", "0"),
            ("text", "", ""),
            ("integer", "0", 0),
            ("integer", " -7 ", -7),
            ("integer", "", None),
            ("boolean", "y", True),
            ("boolean", "No", False),
            ("boolean", "", None),
            ("date", "2026-12-31", "2026-12-31"),
            ("date", "", None),
            ("choice", "1", "0"),
            ("choice", "2", "b"),
            ("choice", "", None),
        ]:
            with self.subTest(type, text=text):
                more = {"choices": choices} if type == "choice" else {}
                answer = read_answer(self.input(type, **more), text)
                self.assertEqual(answer, value)
                self.assertIs(type_of(answer), type_of(value))

    def test_what_cannot(self):
        choices = [{"value": "a", "label": "A"}]
        for type, text in [
            ("integer", "1.5"),
            ("integer", "1_000"),
            ("integer", "many"),
            ("boolean", "maybe"),
            ("date", "31.12.2026"),
            ("date", "2026-02-30"),
            ("choice", "0"),
            ("choice", "2"),
            ("choice", "a"),
        ]:
            with self.subTest(type, text=text), self.assertRaises(ValueError):
                read_answer(self.input(type, choices=choices), text)


def type_of(value):
    return value.__class__


class SubmitTests(ClientTestCase):
    def test_it_sends_what_was_offered(self):
        client, draft = self.draft("get", example("execute"))
        draft.answers["result"] = "pass"
        result = client.submit(draft)
        self.assertEqual(result[0], {"label": "Inspection", "value": "1"})
        message = self.server.messages[-1]
        self.assertTrue(message.pop("command_id"))
        self.assertEqual(
            message,
            {
                "format": 1,
                "action": "execute",
                "resource": "jobs",
                "id": "9001",
                "operation": "inspect",
                "version": 1,
                "revision": "1",
                "answers": {"result": "pass", "notes": ""},
            },
        )

    def test_a_refusal_keeps_the_answers_and_the_revision(self):
        client, draft = self.draft(
            "get", example("execute-invalid"), example("execute")
        )
        draft.answers["result"] = "repair"
        with self.assertRaises(Refused) as caught:
            client.submit(draft)
        self.assertEqual(caught.exception.code, "invalid")
        self.assertEqual(draft.errors["notes"][0]["message"], "Describe the repair.")
        self.assertEqual(draft.answers["result"], "repair")
        draft.answers["notes"] = "New belt"
        client.submit(draft)
        first, second = self.server.messages[-2:]
        self.assertEqual(first["revision"], second["revision"])
        # Nothing came of the first, so this is something new.
        self.assertNotEqual(first["command_id"], second["command_id"])
        self.assertEqual(draft.errors, {})

    def test_no_answer_and_the_same_again(self):
        """It can have been saved, so it has to be the same command."""
        crash = {"format": 1, "status": "refused", "code": "internal_error"}
        for lost in [ConnectionError("gone"), "", "<html>", "[]", "{}", crash]:
            with self.subTest(str(lost)):
                client, draft = self.draft("get", lost, example("execute"))
                draft.answers["result"] = "pass"
                with self.assertRaises(NoAnswer):
                    client.submit(draft)
                client.submit(draft)
                first, second = self.server.messages[-2:]
                self.assertEqual(first, second)

    def test_another_format(self):
        client = self.client_with({"format": 2, "status": "ok", "resources": []})
        with self.assertRaisesMessage(NoAnswer, "format 2"):
            client.resources()


class CapabilityTests(ClientTestCase):
    def test_a_required_type_that_is_unknown(self):
        def change(inputs):
            inputs[0]["type"] = "signature"

        with self.assertRaises(Unsupported) as caught:
            self.draft(change=change)
        self.assertEqual([i["label"] for i in caught.exception.inputs], ["Result"])
        self.assertEqual(len(self.server.messages), 1)

    def test_an_optional_one_is_left_out_and_said(self):
        def change(inputs):
            inputs[1]["type"] = "signature"

        client, draft = self.draft("get", example("execute"), change=change)
        self.assertEqual([i["label"] for i in draft.left_out], ["Notes"])
        draft.answers["result"] = "pass"
        client.submit(draft)
        self.assertEqual(self.server.messages[-1]["answers"], {"result": "pass"})

    def test_a_choice_without_choices(self):
        def change(inputs):
            del inputs[0]["choices"]

        with self.assertRaises(Unsupported):
            self.draft(change=change)


class RefreshTests(ClientTestCase):
    def refreshed(self, change):
        after = example("get")
        after["record"]["revision"] = "5"
        change(after["record"])
        client, draft = self.draft("get", example("execute-stale"), after)
        draft.answers.update(result="repair", notes="New belt")
        with self.assertRaises(Refused):
            client.submit(draft)
        new = client.refresh(draft)
        # The form was opened, sent once and asked for again. That's all.
        self.assertEqual(
            [m["action"] for m in self.server.messages], ["get", "execute", "get"]
        )
        return new

    def test_the_answers_are_kept_for_the_new_revision(self):
        draft = self.refreshed(lambda record: None)
        self.assertEqual(draft.record["revision"], "5")
        self.assertEqual(draft.answers, {"result": "repair", "notes": "New belt"})

    def test_answers_that_do_not_fit_any_more(self):
        def change(record):
            choice, text = record["operations"][0]["inputs"]
            choice["choices"] = [{"value": "pass", "label": "Pass"}]
            text["type"] = "integer"

        draft = self.refreshed(change)
        self.assertEqual(draft.answers, {"result": None, "notes": None})

    def test_another_version_begins_anew(self):
        def change(record):
            record["operations"][0]["version"] = 2

        draft = self.refreshed(change)
        self.assertEqual(draft.operation["version"], 2)
        self.assertEqual(draft.answers, {"result": None, "notes": ""})

    def test_not_offered_any_more(self):
        self.assertIsNone(self.refreshed(lambda record: record.update(operations=[])))

    def test_no_access_any_more(self):
        client, draft = self.draft(
            "get", example("execute-stale"), example("execute-unavailable")
        )
        with self.assertRaises(Refused):
            client.submit(draft)
        with self.assertRaises(Refused) as caught:
            client.refresh(draft)
        self.assertEqual(caught.exception.code, "unavailable")


class GenericTests(SimpleTestCase):
    """What the client doesn't know."""

    trees = [
        ast.parse(Path(module.__file__).read_text())
        for module in [client_module, terminal_module]
    ]

    def nodes(self, *types):
        for tree in self.trees:
            yield from (node for node in ast.walk(tree) if isinstance(node, types))

    def test_it_imports_only_python_itself(self):
        for node in self.nodes(ast.Import, ast.ImportFrom):
            if isinstance(node, ast.ImportFrom) and node.level:
                self.assertEqual((node.level, node.module), (1, "client"))
                continue
            names = [alias.name for alias in node.names]
            for name in [node.module] if isinstance(node, ast.ImportFrom) else names:
                self.assertIn(name.split(".")[0], sys.stdlib_module_names)

    def test_it_has_no_name_of_this_project(self):
        names = {entry.key for entry in CATALOG} | {entry.label for entry in CATALOG}
        forms = [VisitInput]
        for entry in CATALOG:
            names |= {*entry.fields, *entry.fields.values(), *entry.operations}
            names |= {p.label for p in entry.operations.values()}
        for resource, found in operations.engine._resources.values():
            names |= {resource.key, *found}
            forms += [o.form for versions in found.values() for o in versions.values()]
        for form in forms:
            for name, field in form.base_fields.items():
                choices = getattr(field, "choices", [])
                names |= {name, *(text for choice in choices for text in choice)}
        names |= {"no_access", "Unable to access"}
        # Two words of the messages, that happen to be names here too.
        names -= {"result", "label", "0"}
        self.assertLess({"inspect", "repair", "notes", "summary", "jobs"}, names)
        used = {n.value for n in self.nodes(ast.Constant) if isinstance(n.value, str)}
        used |= {node.attr for node in self.nodes(ast.Attribute)}
        used |= {node.id for node in self.nodes(ast.Name)}
        self.assertEqual(used & names, set())
