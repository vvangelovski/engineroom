from django.core.exceptions import ValidationError
from django.test import TestCase

from engineroom import Context

from .models import Queue, Ticket
from .tickets import build, mine

ANA = Context(actor="ana", workspace="red")
BOB = Context(actor="bob", workspace="red")
STRANGER = Context(actor="ana", workspace="blue")


class ReadingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.queue = Queue.objects.create(name="Front desk")
        cls.first = cls.ticket(title="First", priority=3)
        cls.second = cls.ticket(title="Second", priority=2, owner="bob")
        cls.third = cls.ticket(title="Third", state="closed")
        cls.other = cls.ticket(title="Other", team="green")

    @classmethod
    def ticket(cls, **values):
        return Ticket.objects.create(
            **{"team": "red", "owner": "ana", "queue": cls.queue, **values}
        )

    def titles(self, page):
        return [record.fields["title"] for record in page]


class DescribeTests(ReadingTests):
    def test_operations_and_inputs(self):
        described = build().describe(ANA)
        self.assertEqual(described["resource"], "tickets")
        self.assertEqual(described["fields"], ["id", "title", "queue_name", "state"])
        self.assertEqual(described["filters"], ["state"])
        (close,) = described["operations"]
        self.assertEqual((close["key"], close["version"]), ("close", 1))
        self.assertEqual(
            [i["key"] for i in close["inputs"]], ["reason", "duplicate_of", "note"]
        )

    def test_nothing_of_a_record(self):
        # The choices of "duplicate_of" are tickets.
        duplicate_of = build().describe(ANA)["operations"][0]["inputs"][1]
        self.assertEqual(duplicate_of["choices"], [])

    def test_nothing_for_an_actor_without_access(self):
        self.assertIsNone(build().describe(STRANGER))

    def test_the_restriction_counts(self):
        nobody = Context(actor="eve", workspace="red")
        self.assertIsNotNone(build().describe(nobody))
        self.assertIsNone(build(restrict=mine).describe(nobody))

    def test_only_what_is_exposed(self):
        self.assertEqual(build(operations=()).describe(ANA)["operations"], [])


class GetTests(ReadingTests):
    def test_the_exposed_fields_and_what_can_be_done(self):
        record = build().get(ANA, str(self.first.pk))
        self.assertEqual(record.resource, "tickets")
        self.assertEqual(record.id, str(self.first.pk))
        self.assertEqual(record.revision, "1")
        self.assertEqual(
            record.fields,
            {
                "id": self.first.pk,
                "title": "First",
                "queue_name": "Front desk",
                "state": "open",
            },
        )
        self.assertEqual([o["key"] for o in record.operations], ["close"])

    def test_choices_for_this_actor_and_record(self):
        record = build().get(ANA, self.first.pk)
        self.assertEqual(
            [c["label"] for c in record.operations[0]["inputs"][1]["choices"]],
            ["Second", "Third"],
        )

    def test_an_operation_that_the_policy_refuses_is_left_out(self):
        self.assertEqual(build().get(BOB, self.first.pk).operations, ())
        self.assertEqual(build().get(ANA, self.third.pk).operations, ())

    def test_records_out_of_scope_and_ids_that_make_no_sense(self):
        for record_id in [self.other.pk, 0, 10**30, "", "abc", None, ["1"]]:
            with self.subTest(record_id=record_id):
                self.assertIsNone(build().get(ANA, record_id))

    def test_a_record_outside_the_restriction(self):
        self.assertIsNone(build(restrict=mine).get(ANA, self.second.pk))


class ListTests(ReadingTests):
    def test_scope_order_and_pages(self):
        desk = build()
        page = desk.list(ANA)
        self.assertEqual(self.titles(page), ["First", "Second"])
        self.assertTrue(page.has_next())
        self.assertEqual(self.titles(desk.list(ANA, page=2)), ["Third"])
        self.assertEqual(page.paginator.count, 3)

    def test_what_can_be_done_with_each(self):
        self.assertEqual(
            [record.operations for record in build().list(ANA)],
            [({"key": "close", "version": 1},), ()],
        )

    def test_an_actor_without_access(self):
        self.assertEqual(self.titles(build().list(STRANGER)), [])

    def test_the_restriction_comes_before_the_filters_and_pages(self):
        page = build(restrict=mine).list(ANA, filters={"state": "open"})
        self.assertEqual(self.titles(page), ["First"])
        self.assertEqual(page.paginator.count, 1)

    def test_what_is_refused(self):
        for code, options in [
            ("unsupported_filter", {"filters": {"title": "First"}}),
            ("unsupported_filter", {"filters": {"state__startswith": "o"}}),
            ("unsupported_filter", {"filters": {"secret": "hush"}}),
            ("invalid_page_size", {"page_size": 51}),
            ("invalid_page_size", {"page_size": 0}),
            ("invalid_page_size", {"page_size": "many"}),
            ("invalid_page", {"page": 3}),
            ("invalid_page", {"page": 10**30}),
            ("invalid_page", {"page": "last"}),
        ]:
            with self.subTest(options), self.assertRaises(ValidationError) as caught:
                build().list(ANA, **options)
            self.assertEqual(caught.exception.error_list[0].code, code)

    def test_a_filter_value_of_the_wrong_type(self):
        desk = build(fields=("title", "priority"), filters=("priority",))
        self.assertEqual(
            self.titles(desk.list(ANA, filters={"priority": "3"})), ["First"]
        )
        with self.assertRaises(ValidationError):
            desk.list(ANA, filters={"priority": "high"})

    def test_as_many_queries_for_fifty_records_as_for_one(self):
        desk = build()
        with self.assertNumQueries(2):
            self.assertEqual(len(desk.list(ANA, page_size=1)), 1)
        for number in range(50):
            self.ticket(title=str(number), queue=Queue.objects.create(name="Q"))
        with self.assertNumQueries(2):
            page = desk.list(ANA, page_size=50)
            self.assertEqual(len(page), 50)
