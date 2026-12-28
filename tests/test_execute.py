import traceback
from dataclasses import asdict

from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

from engineroom import Outcome, Status, operation

from .models import Ticket
from .test_reading import ANA, BOB, STRANGER, ReadingTests
from .tickets import CloseInput, Tickets, build, may_close, mine


class Closing(ReadingTests):
    def close(self, desk=None, ctx=ANA, ticket=None, **options):
        return (desk or build()).execute(
            ctx,
            **{
                "record_id": str((ticket or self.first).pk),
                "operation": "close",
                "version": 1,
                "expected_revision": "1",
                "data": {"reason": "done"},
                **options,
            },
        )

    def note(self, note):
        return self.close(data={"reason": "done", "note": note})

    def assertUntouched(self):
        self.assertFalse(Ticket.objects.exclude(revision=1).exists())

    def assertRefused(self, outcome, status):
        self.assertEqual(outcome.status, status)
        self.assertFalse(outcome.ok)
        self.assertIsNone(outcome.record)
        self.assertIsNone(outcome.result)
        self.assertUntouched()

    def assertErrors(self, outcome, **codes):
        self.assertRefused(outcome, Status.INVALID)
        self.assertEqual(
            {
                name: [e["code"] for e in errors]
                for name, errors in outcome.errors.items()
            },
            codes,
        )


class ExecuteTests(Closing):
    # What goes well

    def test_success_returns_the_record_as_it_is_now(self):
        outcome = self.close()
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.record.revision, "2")
        self.assertEqual(outcome.record.fields["state"], "closed")
        self.assertNotIn("secret", outcome.record.fields)
        self.assertEqual(outcome.record.operations, ())

    def test_success_that_moves_the_record_out_of_sight(self):
        outcome = self.note("hand over")
        self.assertTrue(outcome.ok)
        self.assertIsNone(outcome.record)

    def test_what_the_operation_gets(self):
        seen = []

        class Watched(Tickets):
            @operation(key="close", version=1, form=CloseInput, allowed=may_close)
            def close(self, ctx, ticket, values):
                seen.append((ctx, ticket, values))

        self.close(build(Watched), expected_revision=1)
        ((ctx, ticket, values),) = seen
        self.assertEqual((ctx.actor, ctx.workspace), (ANA.actor, "red"))
        self.assertEqual(ctx.correlation_id, ANA.correlation_id)
        self.assertEqual(ctx.expected_revision, "1")
        self.assertIsNone(ANA.expected_revision)
        self.assertEqual(ticket, self.first)
        self.assertEqual(values, {"reason": "done", "duplicate_of": "", "note": ""})

    # What's refused before the service is called

    def test_another_workspace_and_a_missing_record_look_the_same(self):
        self.assertRefused(self.close(ctx=STRANGER), Status.UNAVAILABLE)
        self.assertRefused(self.close(record_id="999"), Status.UNAVAILABLE)
        self.assertEqual(self.close(ctx=STRANGER), self.close(record_id="999"))

    def test_a_record_outside_the_restriction(self):
        outcome = self.close(build(restrict=mine), ticket=self.second)
        self.assertRefused(outcome, Status.UNAVAILABLE)

    def test_an_operation_that_is_not_exposed_or_does_not_exist(self):
        self.assertRefused(self.close(build(operations=())), Status.UNAVAILABLE)
        self.assertRefused(self.close(operation="reopen"), Status.UNAVAILABLE)

    def test_the_policy(self):
        self.assertRefused(self.close(ctx=BOB), Status.FORBIDDEN)

    def test_a_version_that_is_not_there(self):
        self.assertRefused(self.close(version=2), Status.UNSUPPORTED_VERSION)

    def test_a_revision_that_is_old_or_missing(self):
        self.assertRefused(self.close(expected_revision="0"), Status.CONFLICT)
        self.assertRefused(self.close(expected_revision=None), Status.CONFLICT)

    def test_a_record_that_changed_so_that_the_policy_refuses_is_a_conflict(self):
        # "Someone else has closed it" says more than "you can't".
        Ticket.objects.filter(pk=self.third.pk).update(revision=2)
        self.assertEqual(self.close(ticket=self.third).status, Status.CONFLICT)

    def test_input_that_is_not_valid(self):
        self.assertErrors(self.close(data={}), reason=["required"])
        self.assertErrors(
            self.close(data={"reason": "bored", "note": "x" * 21}),
            reason=["invalid_choice"],
            note=["max_length"],
        )
        self.assertErrors(
            self.close(data={"reason": "duplicate"}), duplicate_of=["required"]
        )

    def test_the_bound_form_comes_back_for_interfaces_that_show_it(self):
        outcome = self.close(data={"reason": "bored", "note": "Hello"})
        self.assertEqual(outcome.form["note"].value(), "Hello")
        self.assertIn("reason", outcome.form.errors)
        self.assertNotIn("Hello", repr(outcome))

    def test_input_that_is_not_known(self):
        self.assertErrors(
            self.close(data={"reason": "done", "state": "open"}), state=["unknown"]
        )

    def test_input_that_is_not_an_object(self):
        self.assertErrors(self.close(data=["done"]), __all__=["invalid"])

    def test_a_related_choice_out_of_scope(self):
        data = {"reason": "duplicate", "duplicate_of": self.other.pk}
        self.assertErrors(self.close(data=data), duplicate_of=["invalid_choice"])
        data["duplicate_of"] = self.second.pk
        self.assertTrue(self.close(data=data).ok)

    # What the service refuses

    def test_validation_errors_of_the_service(self):
        self.assertErrors(self.note("field"), note=["taste"])
        self.assertErrors(self.note("plain"), __all__=["holiday"])

    def test_an_error_about_something_that_is_not_an_input(self):
        outcome = self.note("private field")
        self.assertErrors(outcome, __all__=["nope"])
        self.assertIn("No.", outcome.form.non_field_errors())

    def test_other_refusals_of_the_service_say_nothing_more(self):
        for note, status in [
            ("stale", Status.CONFLICT),
            ("denied", Status.FORBIDDEN),
            ("gone", Status.UNAVAILABLE),
        ]:
            with self.subTest(note):
                outcome = self.note(note)
                self.assertRefused(outcome, status)
                self.assertEqual(outcome.errors, {})

    def test_a_refusal_inside_a_transaction_of_the_caller_leaves_it_usable(self):
        with transaction.atomic():
            self.assertRefused(self.note("stale"), Status.CONFLICT)
            Ticket.objects.filter(pk=self.other.pk).update(title="Receipt")
        self.other.refresh_from_db()
        self.assertEqual(self.other.title, "Receipt")

    def test_a_crash_is_not_an_outcome(self):
        with self.assertRaises(RuntimeError) as caught:
            self.note("crash")
        self.assertUntouched()
        shown = "".join(traceback.format_exception(caught.exception))
        self.assertIn(ANA.correlation_id, shown)
        self.assertIn("tickets.close version 1", shown)


class ResultTests(Closing):
    """What the operation returned, for the adapter that called it."""

    def returning(self, value):
        class Returning(Tickets):
            @operation(key="close", version=1, form=CloseInput, allowed=may_close)
            def close(self, ctx, ticket, values):
                return value

        return build(Returning)

    def test_the_very_object_also_when_it_is_empty(self):
        for value in [object(), None, False, 0, "", [], {}, ()]:
            with self.subTest(value=value):
                outcome = self.close(self.returning(value))
                self.assertTrue(outcome.ok)
                self.assertIs(outcome.result, value)
                self.assertIsNotNone(outcome.record)

    def test_a_refusal_has_none(self):
        # The service had already changed something when it refused.
        for note in ["stale", "denied", "gone", "field", "plain"]:
            with self.subTest(note):
                self.assertIsNone(self.note(note).result)

    def test_it_is_not_shown_or_compared(self):
        first = self.close(self.returning("A private matter"))
        second = self.close(self.returning("Another"))
        self.assertNotIn("private", repr(first))
        self.assertEqual(first, second)

    def test_asdict_does_have_it(self):
        # So an outcome is never serialized as it is.
        outcome = self.close(self.returning("A private matter"), include_record=False)
        self.assertEqual(asdict(outcome)["result"], "A private matter")

    def test_it_comes_last_for_those_who_count(self):
        outcome = Outcome(Status.OK, "record", {}, "form")
        self.assertEqual((outcome.form, outcome.result), ("form", None))

    def test_it_is_not_in_the_log(self):
        with self.assertLogs("engineroom", "INFO") as logs:
            self.close(self.returning("A private matter"))
        self.assertNotIn("private", str([vars(record) for record in logs.records]))


class WithoutRecordTests(ExecuteTests):
    """All of it again for a caller that doesn't need the record."""

    def close(self, *args, **options):
        return super().close(*args, **{"include_record": False, **options})

    def test_success_returns_the_record_as_it_is_now(self):
        outcome = self.close()
        self.assertTrue(outcome.ok)
        self.assertIsNone(outcome.record)
        self.assertEqual(outcome.result, self.first)

    def test_nothing_is_read_after_the_write(self):
        def queries(**options):
            with CaptureQueriesContext(connection) as captured:
                self.assertTrue(self.close(**options).ok)
            return [query["sql"].split()[0] for query in captured]

        self.assertEqual(queries()[-1], "RELEASE")
        with_record = queries(ticket=self.ticket(title="Fourth"), include_record=True)
        self.assertEqual(with_record[-2:], ["RELEASE", "SELECT"])


class VersionTests(ReadingTests):
    def test_an_old_version_keeps_working_and_only_the_new_one_is_offered(self):
        class Two(Tickets):
            @operation(key="close", version=2, allowed=may_close)
            def close_2(self, ctx, ticket, values):
                Ticket.objects.filter(pk=ticket.pk).update(state="v2")

        desk = build(Two)
        self.assertEqual(
            [(o["key"], o["version"]) for o in desk.describe(ANA)["operations"]],
            [("close", 2)],
        )
        options = {"operation": "close", "expected_revision": "1"}
        old = desk.execute(
            ANA, self.first.pk, version=1, data={"reason": "done"}, **options
        )
        self.assertEqual(old.record.fields["state"], "closed")
        new = desk.execute(BOB, self.second.pk, version=2, data={}, **options)
        self.assertEqual(new.record.fields["state"], "v2")


class WithoutRevisionTests(ReadingTests):
    def test_no_revision_is_asked_or_compared(self):
        class Loose(Tickets):
            revision_field = None

            @operation(key="poke", version=1, allowed=may_close)
            def poke(self, ctx, ticket, values):
                Ticket.objects.filter(pk=ticket.pk).update(state="poked")

        desk = build(Loose, operations=("poke",))
        self.assertIsNone(desk.get(ANA, self.first.pk).revision)
        outcome = desk.execute(ANA, self.first.pk, operation="poke", version=1)
        self.assertEqual(outcome.record.fields["state"], "poked")
        outcome = desk.execute(
            BOB, self.second.pk, operation="poke", version=1, expected_revision="5"
        )
        self.assertTrue(outcome.ok)
