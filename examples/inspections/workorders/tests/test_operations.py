"""What the project declares: who's offered what, without a browser."""

import json
import uuid
from unittest import mock

from django.test import TestCase

from engineroom import ActorRef, CallContext, Engine, Status

from .. import services
from ..identities import user_ref
from ..models import Inspection
from ..operations import Jobs, assigned_to_actor, contractor, staff, technician
from ..services import assign
from .base import People


class OperationTests(People, TestCase):
    def setUp(self):
        self.create_people()
        self.lift = self.work_order("Lift", self.technician)

    def inspect(self, exposure, actor, order, workspace=None, **options):
        return exposure.execute(
            self.context(actor, workspace),
            order.pk,
            **{
                "operation": "inspect",
                "version": 1,
                "expected_revision": "1",
                "data": {"result": "pass"},
                **options,
            },
        )

    def test_another_workspace_discovers_and_executes_nothing(self):
        for actor, workspace in [
            (self.outsider, self.north),
            (self.outsider, self.south),
            (ActorRef("robot", "inspections", str(self.supervisor.pk)), self.north),
            (ActorRef("user", "elsewhere", str(self.supervisor.pk)), self.north),
        ]:
            ctx = self.context(actor, workspace)
            for exposure in [staff, contractor, technician]:
                with self.subTest(actor=actor, exposure=exposure.name):
                    self.assertIsNone(exposure.describe(ctx))
                    self.assertEqual(list(exposure.list(ctx)), [])
                    self.assertIsNone(exposure.get(ctx, self.order.pk))
                    outcome = self.inspect(exposure, actor, self.order, workspace)
                    self.assertEqual(outcome.status, Status.UNAVAILABLE)
        self.assertEqual(Inspection.objects.count(), 0)

    def test_what_a_native_client_would_get(self):
        record = technician.get(self.context(self.technician), str(self.lift.pk))
        self.assertEqual(
            json.loads(json.dumps(record.operations)),
            [
                {
                    "key": "inspect",
                    "version": 1,
                    "inputs": [
                        {
                            "key": "result",
                            "type": "choice",
                            "label": "Result",
                            "required": True,
                            "choices": [
                                {"value": "pass", "label": "Pass"},
                                {"value": "repair", "label": "Needs repair"},
                            ],
                        },
                        {
                            "key": "notes",
                            "type": "text",
                            "label": "Notes",
                            "required": False,
                            "max_length": 1000,
                        },
                    ],
                }
            ],
        )

    def test_each_interface_has_its_own_fields(self):
        order = self.work_order("Pump", self.supervisor)
        ctx = self.context(self.supervisor)
        self.assertIn("assignee", staff.get(ctx, order.pk).fields)
        self.assertNotIn("assignee", contractor.get(ctx, order.pk).fields)
        self.assertNotIn("assignee", technician.get(ctx, order.pk).fields)

    def test_a_supervisor_in_the_field_gets_only_their_own_jobs(self):
        # The restriction narrows what the supervisor sees everywhere else.
        ctx = self.context(self.supervisor)
        self.assertEqual(len(staff.list(ctx)), 2)
        self.assertEqual(len(technician.list(ctx)), 0)
        outcome = self.inspect(technician, self.supervisor, self.lift)
        self.assertEqual(outcome.status, Status.UNAVAILABLE)

    def test_an_offer_does_not_outlive_the_assignment(self):
        ctx = self.context(self.technician)
        offered = technician.get(ctx, self.lift.pk)
        assign(
            context=self.context(self.dispatcher),
            work_order=self.lift,
            expected_revision=1,
            assignee=self.other_technician,
        )
        outcome = self.inspect(
            technician,
            self.technician,
            self.lift,
            expected_revision=offered.revision,
        )
        self.assertEqual(outcome.status, Status.UNAVAILABLE)
        self.assertIsNone(outcome.record)
        self.assertEqual(Inspection.objects.count(), 0)

    def test_the_service_has_the_last_word(self):
        """Reassigned after Engineroom has checked, but before the service locks."""
        lock = services.lock

        def reassign_first(*args):
            with mock.patch.object(services, "lock", lock):
                assign(
                    context=self.context(self.dispatcher),
                    work_order=self.lift,
                    expected_revision=1,
                    assignee=self.other_technician,
                )
            return lock(*args)

        with mock.patch.object(services, "lock", reassign_first):
            outcome = self.inspect(technician, self.technician, self.lift)
        self.assertEqual(outcome.status, Status.UNAVAILABLE)
        self.assertEqual(Inspection.objects.count(), 0)

    def test_repair_without_notes_has_the_same_code_as_in_the_service(self):
        outcome = self.inspect(
            technician, self.technician, self.lift, data={"result": "repair"}
        )
        self.assertEqual(outcome.status, Status.INVALID)
        self.assertEqual([e["code"] for e in outcome.errors["notes"]], ["required"])

    def test_queries_for_one_and_for_fifty(self):
        ctx = self.context(self.technician)
        with self.assertNumQueries(2):
            self.assertEqual(len(technician.list(ctx)), 1)
        for number in range(49):
            self.work_order(f"Pump {number}", self.technician)
        with self.assertNumQueries(2):
            page = technician.list(ctx, page_size=50)
            self.assertEqual([len(r.operations) for r in page], [1] * 50)


class NewCallerTests(People, TestCase):
    """The example of adding a caller in docs/milestone-2.md."""

    def test_a_kiosk(self):
        engine = Engine()
        engine.register(Jobs)
        self.create_people()

        kiosk = engine.expose(
            name="kiosk",
            resource="jobs",
            actors=("user",),
            fields=("asset_label",),
            operations=("inspect",),
            restrict=assigned_to_actor,
        )

        ctx = CallContext(
            actor=user_ref(self.contractor),
            workspace="north",
            correlation_id=str(uuid.uuid4()),
        )
        job = kiosk.get(ctx, self.order.pk)
        outcome = kiosk.execute(
            ctx,
            job.id,
            operation="inspect",
            version=1,
            expected_revision=job.revision,
            data={"result": "pass"},
            include_record=False,
        )
        self.assertTrue(outcome.ok)
        self.assertEqual(self.order.inspections.get(), outcome.result)
