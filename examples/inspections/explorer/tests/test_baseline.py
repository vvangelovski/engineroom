"""What the core did before this experiment, and still does. The client is built on this."""

from datetime import datetime
from unittest import mock

from django.test import TestCase
from workorders.models import Inspection
from workorders.operations import technician
from workorders.policies import may_inspect
from workorders.services import assign
from workorders.tests.base import People

from engineroom import Status


class BaselineTests(People, TestCase):
    def setUp(self):
        self.create_people()
        self.ctx = self.context(self.technician)

    def execute(self, order, revision=1):
        return technician.execute(
            self.ctx,
            order.pk,
            operation="inspect",
            version=1,
            expected_revision=revision,
            data={"result": "pass"},
        )

    def test_describe_cannot_tell_an_empty_queue_from_no_access(self):
        self.assertIsNone(technician.describe(self.ctx))
        self.assertIsNone(technician.describe(self.context(self.outsider)))
        self.work_order("Lift", self.technician)
        self.assertIsNotNone(technician.describe(self.ctx))

    def test_a_list_is_empty_for_both_too(self):
        for user in [self.technician, self.outsider]:
            self.assertEqual(list(technician.list(self.context(user))), [])

    def test_describe_asks_nobody_whether_an_operation_is_allowed(self):
        self.work_order("Lift", self.technician, status="closed")
        described = technician.describe(self.ctx)
        self.assertEqual([o["key"] for o in described["operations"]], ["inspect"])
        (job,) = technician.list(self.ctx)
        self.assertEqual(job.operations, ())

    def test_a_list_has_operations_without_inputs_and_python_values(self):
        for number in range(3):
            self.work_order(str(number), self.technician)
        page = technician.list(self.ctx, page_size=2)
        self.assertEqual((len(page), page.paginator.num_pages), (2, 2))
        self.assertEqual(page[0].operations, ({"key": "inspect", "version": 1},))
        self.assertIsInstance(page[0].fields["due_at"], datetime)
        (inspect,) = technician.get(self.ctx, page[0].id).operations
        self.assertEqual([i["key"] for i in inspect["inputs"]], ["result", "notes"])

    def test_execute_looks_again(self):
        order = self.work_order("Lift", self.technician)
        self.assertEqual(self.execute(order, 7).status, Status.CONFLICT)
        with mock.patch.object(Inspection, "full_clean") as saving:
            type(order).objects.filter(pk=order.pk).update(status="closed")
            self.assertEqual(self.execute(order).status, Status.FORBIDDEN)
            assign(
                context=self.context(self.supervisor),
                work_order=self.reopen(order),
                expected_revision=1,
                assignee=self.contractor,
            )
            self.assertEqual(self.execute(order, 2).status, Status.UNAVAILABLE)
        saving.assert_not_called()

    def reopen(self, order):
        type(order).objects.filter(pk=order.pk).update(status="open")
        return order

    def test_the_result_is_the_model_itself(self):
        outcome = self.execute(self.work_order("Lift", self.technician))
        self.assertIsInstance(outcome.result, Inspection)

    def test_the_policy_of_an_operation_needs_a_record(self):
        # So it can't answer whether someone may discover an empty queue.
        with self.assertRaises(AttributeError):
            may_inspect(self.ctx, None)
