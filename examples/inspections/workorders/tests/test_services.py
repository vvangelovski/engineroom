"""The business by itself: nothing here knows of Engineroom or of a request."""

from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from ..models import Inspection, Membership, WorkOrder
from ..services import StaleWorkOrder, assign, record_inspection, review
from .base import People


class ServiceTests(People, TestCase):
    def setUp(self):
        self.create_people()

    def inspect(self, actor=None, order=None, revision=1, workspace=None, **values):
        return record_inspection(
            actor=actor or self.contractor,
            workspace=workspace or self.north,
            work_order=order or self.order,
            expected_revision=revision,
            **{"result": "pass", **values},
        )

    def assign(self, assignee, revision=1, actor=None):
        assign(
            actor=actor or self.dispatcher,
            workspace=self.north,
            work_order=self.order,
            expected_revision=revision,
            assignee=assignee,
        )

    def review(self, approve, revision=2, actor=None):
        review(
            actor=actor or self.supervisor,
            workspace=self.north,
            work_order=self.order,
            expected_revision=revision,
            approve=approve,
        )

    def assertRefused(self, exception, **options):
        before = list(WorkOrder.objects.values())
        with self.assertRaises(exception) as caught:
            self.inspect(**options)
        self.assertEqual(Inspection.objects.count(), 0)
        self.assertEqual(list(WorkOrder.objects.values()), before)
        return caught.exception

    def test_an_inspection(self):
        inspection = self.inspect(result="repair", notes="Replace belt", revision="1")
        self.assertEqual(inspection.inspected_by, self.contractor)
        self.assertEqual(
            (inspection.result, inspection.notes), ("repair", "Replace belt")
        )
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "awaiting_review")
        self.assertEqual(self.order.revision, 2)

    def test_who_can_inspect(self):
        self.inspect(actor=self.supervisor)
        self.assertEqual(Inspection.objects.count(), 1)

    def test_who_can_not(self):
        self.assertRefused(PermissionDenied, actor=self.dispatcher)
        for actor in [self.technician, self.outsider, AnonymousUser()]:
            with self.subTest(actor):
                self.assertRefused(WorkOrder.DoesNotExist, actor=actor)
        self.assertRefused(WorkOrder.DoesNotExist, workspace=self.south)

    def test_someone_who_left(self):
        Membership.objects.filter(user=self.contractor).delete()
        self.assertRefused(WorkOrder.DoesNotExist)

    def test_someone_whose_account_is_off(self):
        self.contractor.is_active = False
        self.assertRefused(WorkOrder.DoesNotExist)

    def test_the_input_is_checked_without_the_form(self):
        error = self.assertRefused(ValidationError, result="repair")
        self.assertEqual(error.error_dict["notes"][0].code, "required")
        error = self.assertRefused(ValidationError, result="maybe")
        self.assertEqual(error.error_dict["result"][0].code, "invalid_choice")

    def test_an_old_revision(self):
        self.assign(self.contractor)
        with self.assertRaises(StaleWorkOrder):
            self.inspect(revision=1)
        self.assertEqual(Inspection.objects.count(), 0)

    def test_after_it_was_assigned_to_someone_else(self):
        # It says nothing of the revision, since the contractor can't see it any more.
        self.assign(self.technician)
        with self.assertRaises(WorkOrder.DoesNotExist):
            self.inspect(revision=1)
        self.assertEqual(Inspection.objects.count(), 0)

    def test_twice(self):
        self.inspect()
        with self.assertRaises(PermissionDenied):
            self.inspect(revision=2)
        self.assertEqual(Inspection.objects.count(), 1)

    def test_the_database_allows_one_inspection_per_assignment(self):
        self.inspect()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Inspection.objects.create(
                work_order=self.order,
                assignment_number=1,
                result="pass",
                inspected_by=self.contractor,
            )

    def test_review(self):
        self.inspect()
        with self.assertRaises(PermissionDenied):
            self.review(approve=True, actor=self.dispatcher)
        self.review(approve=True)
        self.order.refresh_from_db()
        self.assertEqual((self.order.status, self.order.revision), ("closed", 3))

    def test_a_rejected_inspection_can_be_done_again(self):
        self.inspect()
        self.review(approve=False)
        self.inspect(revision=3)
        self.assertEqual(Inspection.objects.count(), 2)

    def test_only_the_office_assigns_and_only_to_members(self):
        with self.assertRaises(PermissionDenied):
            self.assign(self.contractor, actor=self.contractor)
        with self.assertRaises(ValidationError):
            self.assign(self.outsider)
