"""
The consumer without a server: with the explorer's examples, translated, and with Fieldroom's own.
That both can be read says nothing about an installed app.
"""

import ast
import copy
import json
import sys
from functools import partial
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


def accept(method, path, body, **changes):
    """The receipt of the command that was sent, or asked for."""
    command_id = body["command_id"] if body else path.rpartition("/")[2]
    return {
        "command_id": command_id,
        "outcome": "accepted",
        "revision": "2",
        **changes,
    }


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
        if callable(answer):
            answer = answer(*self.requests[-1])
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
        consumer, draft = self.opened(accept)
        draft.fill({"Result": "Needs repair", "Notes": "New belt"}.get)
        self.assertEqual(consumer.submit(draft)["outcome"], "accepted")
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
        consumer, draft = self.opened(refusal, accept)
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
        consumer, draft = self.opened(accept, change=self.change(kind="signature"))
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
                consumer, draft = self.opened(lost, accept)
                draft.fill({"Result": "Pass"}.get)
                with self.assertRaises(Uncertain):
                    consumer.submit(draft)
                with self.assertRaises(ValueError):
                    draft.fill({"Result": "Needs repair"}.get)
                consumer.submit(draft)
                self.assertEqual(self.sent(-1), self.sent(-2))

    def test_asking_for_the_receipt(self):
        consumer, draft = self.opened(ConnectionResetError(), accept)
        with self.assertRaises(Uncertain):
            consumer.submit(draft)
        self.assertEqual(consumer.receipt(draft)["command_id"], draft.command_id)
        self.assertEqual(
            self.server.requests[-1][:2], ("GET", f"v1/commands/{draft.command_id}")
        )

    def lost(self, *answers):
        consumer, draft = self.opened(ConnectionResetError(), *answers)
        draft.fill({"Result": "Pass"}.get)
        with self.assertRaises(Uncertain):
            consumer.submit(draft)
        return consumer, draft

    def test_it_cannot_be_opened_again_as_another_command(self):
        manifest, snapshot = translate_get("get", "m-1")
        snapshot["records"][0]["revision"] = "2"
        consumer, draft = self.lost(manifest, snapshot, accept)
        first = self.sent()
        consumer.sync()
        with self.assertRaises(ValueError):
            consumer.reopen(draft)
        consumer.submit(draft)
        self.assertEqual(self.sent(), first)

    def test_a_refusal_that_does_not_settle_it(self):
        """The server can refuse these before it looks whether the command was done."""
        for code in ["not_signed_in", "not_allowed"]:
            example = protocol_example("errors")[code]
            with self.subTest(code):
                consumer, draft = self.lost(
                    (example["status"], example["body"]), accept
                )
                first = self.sent()
                with self.assertRaises(Refused):
                    consumer.submit(draft)
                consumer.submit(draft)
                self.assertEqual(self.sent(), first)

    def test_a_first_refusal_settles_it(self):
        example = protocol_example("errors")["not_signed_in"]
        consumer, draft = self.opened((example["status"], example["body"]))
        with self.assertRaises(Refused):
            consumer.submit(draft)
        draft.fill({"Result": "Pass"}.get)

    def test_what_is_no_receipt_of_this_command(self):
        other = "00000000-0000-4000-8000-000000000001"
        for wrong in [
            {"command_id": other},
            {"outcome": "pending"},
            {"outcome": None},
            {"revision": 2},
        ]:
            with self.subTest(wrong):
                answer = partial(accept, **wrong)
                consumer, draft = self.opened(answer, answer, accept)
                draft.fill({"Result": "Pass"}.get)
                with self.assertRaises(Uncertain):
                    consumer.submit(draft)
                first = self.sent()
                with self.assertRaises(Uncertain):
                    consumer.receipt(draft)
                consumer.submit(draft)
                self.assertEqual(self.sent(), first)
        consumer, draft = self.opened({}, partial(accept, revision=None))
        with self.assertRaises(Uncertain):
            consumer.submit(draft)
        # An action can remove its record.
        self.assertIsNone(consumer.submit(draft)["revision"])


class SomeoneElseTests(ConsumerCase):
    """The same client, after another person or workspace. The records have the same ids."""

    def switched(self, changed):
        manifest, snapshot = translate_get("get", "m-1")
        consumer, draft = self.opened({**manifest, **changed}, {**snapshot, **changed})
        draft.fill({"Result": "Needs repair", "Notes": "Private"}.get)
        consumer.sync()
        return consumer, draft

    def test_a_draft_stays_with_whoever_wrote_it(self):
        for changed in [
            {"workspace": "south"},
            {"account": {"id": "8", "label": "tess"}},
        ]:
            with self.subTest(changed):
                consumer, draft = self.switched(changed)
                asked = len(self.server.requests)
                for use in [consumer.reopen, consumer.submit, consumer.receipt]:
                    with self.assertRaises(NotUnderstood):
                        use(draft)
                self.assertEqual(len(self.server.requests), asked)

    def test_another_name_is_the_same_account(self):
        consumer, draft = self.switched({"account": {"id": "7", "label": "tessa"}})
        self.assertEqual(consumer.reopen(draft).answers["notes"], "Private")

    def test_nobody_is_known_after_a_refusal(self):
        refusal = protocol_example("errors")["not_signed_in"]
        consumer, draft = self.opened((refusal["status"], refusal["body"]))
        with self.assertRaises(Refused):
            consumer.sync()
        with self.assertRaises(NotUnderstood):
            consumer.submit(draft)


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
