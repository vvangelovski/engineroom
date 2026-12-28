"""Who's calling, and for whom. What they may do is up to the project."""

from dataclasses import replace

from django.test import SimpleTestCase

from engineroom import ActorRef, CallContext, Status

from .models import Ticket
from .test_reading import ReadingTests
from .tickets import build, person

ANA = ActorRef("person", "tests", "ana")
BOT = ActorRef("bot", "tests", "ana")


class ContextTests(SimpleTestCase):
    def test_an_actor_is_all_three_parts(self):
        self.assertEqual(ANA, ActorRef("person", "tests", "ana"))
        self.assertNotEqual(ANA, BOT)
        self.assertNotEqual(ANA, ActorRef("person", "elsewhere", "ana"))

    def test_parts_that_are_empty_or_not_text(self):
        # A key of 7 would never equal "7", and two empty ones would always be equal.
        for parts in [("", "tests", "1"), ("person", "", "1"), ("person", "tests", "")]:
            with self.subTest(parts), self.assertRaises(ValueError):
                ActorRef(*parts)
        with self.assertRaises(TypeError):
            ActorRef("person", "tests", 7)

    def test_an_actor_that_is_not_a_reference(self):
        for options in [
            {"actor": "ana"},
            {"actor": ANA, "on_behalf_of": "bob", "grant_id": "1"},
        ]:
            with self.subTest(options), self.assertRaises(TypeError):
                CallContext(workspace="red", correlation_id="1", **options)

    def test_half_a_delegation(self):
        for options in [{"on_behalf_of": ANA}, {"grant_id": "1"}]:
            with self.subTest(options), self.assertRaises(ValueError):
                CallContext(BOT, "red", "1", **options)

    def test_a_delegation_to_oneself(self):
        with self.assertRaises(ValueError):
            CallContext(ANA, "red", "1", on_behalf_of=ANA, grant_id="1")


class ExposedToTests(ReadingTests):
    def setUp(self):
        self.direct = person("ana")
        self.bot = replace(self.direct, actor=BOT)
        self.delegated = replace(self.bot, on_behalf_of=ANA, grant_id="1")

    def assertNothing(self, desk, ctx):
        self.assertIsNone(desk.describe(ctx))
        self.assertEqual(list(desk.list(ctx)), [])
        self.assertIsNone(desk.get(ctx, self.first.pk))
        for version in [1, 99]:
            outcome = self.close(desk, ctx, version=version)
            self.assertEqual(outcome.status, Status.UNAVAILABLE)
        self.assertFalse(Ticket.objects.exclude(revision=1).exists())

    def close(self, desk, ctx, **options):
        options = {"version": 1, "data": {"reason": "done"}, **options}
        return desk.execute(
            ctx, self.first.pk, operation="close", expected_revision="1", **options
        )

    def test_a_kind_of_actor_that_the_exposure_does_not_name(self):
        # The resource itself would let the bot in: it only looks at the key.
        self.assertNothing(build(), self.bot)
        self.assertTrue(self.close(build(actors=("bot",)), self.bot).ok)

    def test_a_delegated_call_where_only_direct_ones_are_expected(self):
        self.assertNothing(build(actors=("bot",)), self.delegated)

    def test_a_direct_call_where_only_delegated_ones_are_expected(self):
        desk = build(actors=("bot",), delegated=True)
        self.assertNothing(desk, self.bot)
        self.assertNothing(desk, self.direct)
        self.assertTrue(self.close(desk, self.delegated).ok)


class LogTests(ReadingTests):
    def close(self, ctx, record_id, **options):
        options = {"operation": "close", "version": 1, **options}
        return build(actors=("bot", "person"), delegated=bool(ctx.grant_id)).execute(
            ctx, record_id, expected_revision="1", **options
        )

    def test_both_identities_and_the_decision(self):
        ctx = replace(person("x"), actor=BOT, on_behalf_of=ANA, grant_id="grant-1")
        with self.assertLogs("engineroom", "INFO") as logs:
            self.close(ctx, self.first.pk, data={"reason": "done", "note": "private"})
        (record,) = logs.records
        self.assertEqual(
            {
                "actor": record.actor,
                "on_behalf_of": record.on_behalf_of,
                "grant_id": record.grant_id,
                "workspace": record.workspace,
                "correlation_id": record.correlation_id,
                "exposure": record.exposure,
                "operation": record.operation,
                "version": record.version,
                "target": record.target,
                "decision": record.decision,
            },
            {
                "actor": BOT,
                "on_behalf_of": ANA,
                "grant_id": "grant-1",
                "workspace": "red",
                "correlation_id": "call-by-x",
                "exposure": "desk",
                "operation": "tickets.close",
                "version": "1",
                "target": str(self.first.pk),
                "decision": "ok",
            },
        )
        self.assertNotIn("private", logs.output[0] + str(vars(record)))

    def test_refusals_and_crashes(self):
        with self.assertLogs("engineroom", "INFO") as logs:
            self.close(person("ana"), self.other.pk)
            self.close(person("bob"), self.first.pk)
            with self.assertRaises(RuntimeError):
                self.close(
                    person("ana"),
                    self.first.pk,
                    data={"reason": "done", "note": "crash"},
                )
        self.assertEqual(
            [record.decision for record in logs.records],
            ["unavailable", "forbidden", "crashed"],
        )

    def test_what_the_caller_made_up_can_not_forge_a_line(self):
        with self.assertLogs("engineroom", "INFO") as logs:
            self.close(person("ana"), "1\nINFO ok", operation="x\ny" * 500)
        self.assertNotIn("\n", logs.output[0])
        self.assertLess(len(logs.output[0]), 1000)
