"""
The consumer without a server: with the explorer's examples, translated, and with Fieldroom's own.
That both can be read says nothing about an installed app.
"""

import ast
import copy
import json
import sys
from pathlib import Path

from django.test import SimpleTestCase

from .. import consumer as consumer_module
from ..consumer import Consumer, NotUnderstood, Refused, Uncertain, Unsupported
from .translate import (
    explorer_example,
    protocol_example,
    translate_get,
    translate_input,
    translate_invalid,
)

RECEIPT = {"outcome": "accepted", "revision": "2"}


class FakeServer:
    """Answers with what it was given, in that order, and remembers what it was sent."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def __call__(self, method, path, body=None):
        self.requests.append((method, path, body and json.loads(body)))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        status, body = answer if isinstance(answer, tuple) else (200, answer)
        return status, body if isinstance(body, str) else json.dumps(body)


class ConsumerCase(SimpleTestCase):
    def consumer(self, *answers):
        self.server = FakeServer(*answers)
        return Consumer(self.server)

    def opened(self, *answers, name="get", change=None):
        """An action of the translated example, opened. ``answers`` are for what comes after."""
        manifest, snapshot = translate_get(name, "m-1")
        if change:
            change(manifest["resources"][0]["actions"][0])
        consumer = self.consumer(manifest, snapshot, *answers)
        consumer.sync()
        (record,) = consumer.records("jobs")
        return consumer, consumer.open("jobs", record["id"], "inspect")

    def sent(self, place=-1):
        return self.server.requests[place][2]


class ExplorerExampleTests(ConsumerCase):
    def test_controls_come_from_the_metadata(self):
        _, draft = self.opened()
        result, notes = draft.controls
        self.assertEqual((result.label, result.required), ("Result", True))
        self.assertEqual(result.shown_options, ["Pass", "Needs repair"])
        self.assertEqual((notes.label, notes.required), ("Notes", False))

    def test_the_value_is_sent_and_not_the_label(self):
        consumer, draft = self.opened(RECEIPT)
        draft.fill({"Result": "Needs repair", "Notes": "New belt"}.get)
        self.assertEqual(consumer.submit(draft), RECEIPT)
        method, path, command = self.server.requests[-1]
        self.assertEqual(
            (method, path), ("POST", "v1/resources/jobs/9001/actions/inspect")
        )
        self.assertEqual(
            {**command, "command_id": ""},
            {
                "command_id": "",
                "base_revision": "1",
                "action_version": 1,
                "answers": {"result": "repair", "notes": "New belt"},
            },
        )

    def test_a_third_choice_with_the_same_version(self):
        consumer, draft = self.opened(*translate_get("get-third-choice", "m-2"))
        consumer.sync()
        newer = consumer.reopen(draft)
        self.assertEqual(newer.action["version"], draft.action["version"])
        self.assertEqual(
            newer.controls[0].shown_options,
            ["Pass", "Needs repair", "Unable to access"],
        )

    def test_an_error_at_a_field_keeps_the_answers(self):
        refusal = (422, translate_invalid("execute-invalid"))
        consumer, draft = self.opened(refusal, RECEIPT)
        draft.fill({"Result": "Needs repair", "Notes": ""}.get)
        with self.assertRaises(Refused) as caught:
            consumer.submit(draft)
        self.assertEqual(caught.exception.code, "invalid_answers")
        self.assertEqual(draft.errors["notes"], ["Describe the repair."])
        self.assertEqual(draft.answers["result"], "repair")
        first = self.sent()["command_id"]
        draft.fill({"Notes": "New belt"}.get)
        consumer.submit(draft)
        self.assertEqual(draft.errors, {})
        self.assertNotEqual(self.sent()["command_id"], first)

    def test_what_the_formats_have_in_common(self):
        inputs = explorer_example("get-every-type")["record"]["operations"][1]["inputs"]
        refused = {}
        for described in inputs:
            try:
                refused[described["key"]] = translate_input(described)["kind"]
            except ValueError as error:
                refused[described["key"]] = str(error)
        self.assertEqual(
            refused,
            {
                "hours": "Fieldroom can't say max_value, min_value.",
                "finished": "boolean",
                "next_visit": "date",
                "parts": "choice",
                "remark": "text",
            },
        )


class ProtocolExampleTests(ConsumerCase):
    """Fieldroom's own examples, as they are."""

    def open_first(self, *answers):
        consumer = self.consumer(
            protocol_example("manifest"), protocol_example("snapshot"), *answers
        )
        consumer.sync()
        return consumer, consumer.open("jobs", "17", "inspect")

    def test_its_command(self):
        example = protocol_example("command")
        consumer, draft = self.open_first(example["receipt"])
        self.assertEqual([left["key"] for left in draft.left_out], ["photos"])
        draft.fill({"Result": "Needs repair", "Notes": "Replace belt"}.get)
        draft.command_id = example["command"]["command_id"]
        self.assertEqual(consumer.submit(draft), example["receipt"])
        self.assertEqual(self.sent(), example["command"])

    def test_an_action_belongs_to_its_record(self):
        consumer, _ = self.open_first()
        self.assertEqual(
            [a["key"] for a in consumer.actions("jobs", "17")], ["inspect"]
        )
        self.assertEqual(consumer.actions("jobs", "18"), [])
        with self.assertRaises(LookupError):
            consumer.open("jobs", "18", "inspect")

    def test_every_refusal(self):
        for code, example in protocol_example("errors").items():
            with self.subTest(code):
                consumer, draft = self.open_first((example["status"], example["body"]))
                with self.assertRaises(Refused) as caught:
                    consumer.submit(draft)
                self.assertEqual(caught.exception.code, code)

    def test_errors_of_the_whole_form(self):
        example = protocol_example("errors")["invalid_answers"]
        consumer, draft = self.open_first((example["status"], example["body"]))
        with self.assertRaises(Refused):
            consumer.submit(draft)
        self.assertEqual(
            draft.errors,
            {
                "result": ["This field is required."],
                None: ["This job was already inspected."],
            },
        )


class WhatItCannotAskTests(ConsumerCase):
    def change(self, **values):
        return lambda action: action["fields"][1].update(values)

    def test_a_required_kind_that_is_unknown(self):
        change = self.change(kind="signature", label="Signature", required=True)
        with self.assertRaises(Unsupported) as caught:
            self.opened(change=change)
        self.assertIn("Signature (signature)", str(caught.exception))
        self.assertEqual(len(self.server.requests), 2)

    def test_an_optional_one_is_left_out(self):
        consumer, draft = self.opened(RECEIPT, change=self.change(kind="signature"))
        self.assertEqual([left["kind"] for left in draft.left_out], ["signature"])
        draft.fill({"Result": "Pass"}.get)
        consumer.submit(draft)
        self.assertEqual(self.sent()["answers"], {"result": "pass"})

    def test_a_choice_without_anything_to_choose(self):
        with self.assertRaises(Unsupported):
            self.opened(change=lambda action: action["fields"][0].update(options=[]))


class TypingTests(ConsumerCase):
    def test_each_kind(self):
        for kind, text, answer in [
            ("text", " as it is ", " as it is "),
            ("text", "", None),
            ("boolean", "yes", True),
            ("boolean", "no", False),
            ("boolean", "", None),
            ("date", "2026-12-31", "2026-12-31"),
        ]:
            with self.subTest(kind, text=text):
                _, draft = self.opened(
                    change=lambda a, k=kind: a["fields"][1].update(kind=k)
                )
                draft.fill({"Notes": text}.get)
                self.assertIs(type(draft.answers["notes"]), type(answer))
                self.assertEqual(draft.answers["notes"], answer)

    def test_what_cannot_be_typed(self):
        for kind, text in [("boolean", "maybe"), ("date", "20261231"), ("date", "x")]:
            with self.subTest(kind, text=text):
                _, draft = self.opened(
                    change=lambda a, k=kind: a["fields"][1].update(kind=k)
                )
                with self.assertRaises(ValueError):
                    draft.fill({"Notes": text}.get)
        _, draft = self.opened()
        with self.assertRaises(ValueError):
            draft.fill({"Result": "repair"}.get)


class LostAnswerTests(ConsumerCase):
    def test_the_same_command_again(self):
        for lost in [ConnectionResetError(), (502, "<html>"), (500, {}), (429, {})]:
            with self.subTest(lost):
                consumer, draft = self.opened(lost, RECEIPT)
                draft.fill({"Result": "Pass"}.get)
                with self.assertRaises(Uncertain):
                    consumer.submit(draft)
                with self.assertRaises(ValueError):
                    draft.fill({"Result": "Needs repair"}.get)
                consumer.submit(draft)
                self.assertEqual(self.sent(-1), self.sent(-2))

    def test_asking_for_the_receipt(self):
        consumer, draft = self.opened(ConnectionResetError(), RECEIPT)
        with self.assertRaises(Uncertain):
            consumer.submit(draft)
        self.assertEqual(consumer.receipt(draft), RECEIPT)
        self.assertEqual(
            self.server.requests[-1][:2], ("GET", f"v1/commands/{draft.command_id}")
        )


class SyncTests(ConsumerCase):
    def test_a_manifest_that_is_too_old(self):
        old, _ = translate_get("get", "m-1")
        new, snapshot = translate_get("get-third-choice", "m-2")
        consumer = self.consumer(old, snapshot, new, snapshot)
        consumer.sync()
        draft = consumer.open("jobs", "9001", "inspect")
        self.assertIn("Unable to access", draft.controls[0].shown_options)

    def test_data_of_someone_else(self):
        manifest, snapshot = translate_get("get", "m-1")
        for changed in [{"workspace": "south"}, {"account": {"id": "8", "label": "x"}}]:
            with self.subTest(changed), self.assertRaises(NotUnderstood):
                self.consumer(manifest, {**snapshot, **changed}).sync()

    def test_another_protocol(self):
        manifest, _ = translate_get("get", "m-1")
        with self.assertRaises(NotUnderstood):
            self.consumer({**manifest, "protocol": 2}).sync()

    def test_a_refusal_clears_what_was_shown(self):
        refusal = protocol_example("errors")["not_allowed"]
        consumer, _ = self.opened((refusal["status"], refusal["body"]))
        with self.assertRaises(Refused):
            consumer.sync()
        self.assertEqual(consumer.resources, [])

    def test_what_is_kept_when_a_form_is_opened_again(self):
        for name, version, kept in [
            ("get-third-choice", 1, "repair"),
            ("get", 2, "repair"),
        ]:
            manifest, snapshot = copy.deepcopy(translate_get(name, "m-2"))
            manifest["resources"][0]["actions"][0]["version"] = version
            with self.subTest(name, version=version):
                consumer, draft = self.opened(manifest, snapshot)
                draft.fill({"Result": "Needs repair", "Notes": "New belt"}.get)
                consumer.sync()
                newer = consumer.reopen(draft)
                self.assertEqual(newer.answers, {"result": kept, "notes": "New belt"})
                self.assertEqual(newer.action["version"], version)

    def test_a_choice_that_is_gone(self):
        manifest, snapshot = translate_get("get", "m-2")
        manifest["resources"][0]["actions"][0]["fields"][0]["options"].pop()
        consumer, draft = self.opened(manifest, snapshot)
        draft.fill({"Result": "Needs repair", "Notes": "New belt"}.get)
        consumer.sync()
        self.assertEqual(
            consumer.reopen(draft).answers, {"result": None, "notes": "New belt"}
        )

    def test_a_record_that_is_gone(self):
        manifest, snapshot = translate_get("get", "m-1")
        consumer, draft = self.opened(manifest, {**snapshot, "records": []})
        consumer.sync()
        self.assertIsNone(consumer.reopen(draft))


class IndependenceTests(SimpleTestCase):
    def test_only_python_and_no_words_of_the_project(self):
        tree = ast.parse(Path(consumer_module.__file__).read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import | ast.ImportFrom):
                names = [getattr(node, "module", None) or a.name for a in node.names]
                self.assertEqual(getattr(node, "level", 0), 0)
                for name in names:
                    self.assertIn(name.split(".")[0], sys.stdlib_module_names)
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                for word in ["inspect", "jobs", "result", "notes", "repair", "asset"]:
                    self.assertNotIn(word, node.value.lower())
