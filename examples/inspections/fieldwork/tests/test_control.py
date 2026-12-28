"""What's the same with and without Engineroom, and what only one of them notices."""

from contextlib import contextmanager

from django.db.models import Q
from django.test import TestCase
from workorders.forms import InspectionInput
from workorders.operations import Jobs, assigned_to_actor, technician
from workorders.policies import may_inspect
from workorders.services import StaleWorkOrder

from engineroom import Engine, operation

from ..adapter import offer
from ..consumer import Refused
from ..fieldroom import MyJobs
from .base import FieldCase, serving
from .definitions import third_result
from .direct import DirectJobs


def jobs_with(exposure, resource_class=Jobs):
    """The project's declaration with another exposure behind it, and no other change."""

    class ChangedJobs(MyJobs):
        inspect = offer(
            exposure,
            resource_class,
            key="inspect",
            version=1,
            form=InspectionInput,
            label="Inspect",
        )

    return ChangedJobs


def closed(context, work_order):
    return False


@contextmanager
def edited(function, other):
    """As if somebody had changed the function where it's written, for everyone who imported it."""
    before = function.__code__
    function.__code__ = other.__code__
    try:
        yield
    finally:
        function.__code__ = before


class ControlTests(FieldCase, TestCase):
    def setUp(self):
        super().setUp()
        self.job = self.work_order("Lift", self.technician)

    def test_the_same_answers(self):
        messages = []
        for resource in [MyJobs, DirectJobs]:
            job = self.work_order("Pump", self.technician)
            with self.subTest(resource.__name__), serving(resource):
                consumer, draft = self.draft(
                    self.technician, job, {"Result": "Needs repair"}
                )
                with self.assertRaises(Refused) as caught:
                    consumer.submit(draft)
                draft.fill({"Notes": "New belt"}.get)
                receipt = consumer.submit(draft)
                self.assertOrder(job, inspections=1, revision=2)
                (described,) = consumer.resources
                messages.append(
                    (described, caught.exception.details, receipt["revision"])
                )
        self.assertEqual(*messages)

    def test_a_change_of_the_form_or_the_policy_reaches_both(self):
        for resource in [MyJobs, DirectJobs]:
            with self.subTest(resource.__name__), serving(resource):
                with third_result():
                    _, draft = self.draft(self.technician, self.job)
                    self.assertIn("Unable to access", draft.controls[0].shown_options)
                with edited(may_inspect, closed):
                    consumer = self.consumer(self.technician)
                    self.assertEqual(consumer.records("jobs")[0]["actions"], [])
                    ctx = self.context(self.technician)
                    self.assertEqual(technician.get(ctx, self.job.pk).operations, ())
                    with self.assertRaises(Refused):
                        consumer.submit(draft)
        self.assertOrder(self.job, inspections=0, revision=1)

    def test_a_change_of_the_definition_reaches_only_engineroom(self):
        """
        Another policy at the operation, or a narrower exposure. Fieldroom's declaration names the
        old ones, so it still offers the action. Only ``execute()`` stops it.
        """

        class ClosedJobs(Jobs):
            @operation(
                key="inspect",
                version=1,
                form=InspectionInput,
                allowed=closed,
                conflict=StaleWorkOrder,
            )
            def inspect(self, ctx, job, values):
                raise AssertionError("Nobody may.")

        other = Engine()
        other.register(ClosedJobs)
        shared = {"resource": "jobs", "actors": ["user"], "fields": []}
        policy = other.expose(
            name="closed", operations=["inspect"], restrict=assigned_to_actor, **shared
        )
        engine_only = Engine()
        engine_only.register(Jobs)
        narrower = engine_only.expose(
            name="narrower",
            operations=["inspect"],
            restrict=lambda ctx: assigned_to_actor(ctx) & ~Q(asset__label="Lift"),
            **shared,
        )
        for exposure in [policy, narrower]:
            with self.subTest(exposure.name), serving(jobs_with(exposure)):
                consumer, draft = self.draft(self.technician, self.job)
                with self.assertRaises(Refused) as caught:
                    consumer.submit(draft)
                self.assertEqual(caught.exception.code, "not_allowed")
        self.assertOrder(self.job, inspections=0, revision=1)
        with serving(DirectJobs):
            consumer, draft = self.draft(self.technician, self.job)
            consumer.submit(draft)
        self.assertOrder(self.job, inspections=1, revision=2)
