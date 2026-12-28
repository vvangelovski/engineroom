"""
Changes that a developer would make on the server, without making them. Each is a catalog for a
``Host``, and the client isn't told.
"""

from contextlib import contextmanager
from dataclasses import replace
from unittest import mock

from django import forms
from django.core.exceptions import ValidationError
from workorders.forms import InspectionInput
from workorders.models import Inspection, check_notes
from workorders.operations import Jobs, assigned_to_actor
from workorders.policies import may_inspect
from workorders.services import StaleWorkOrder, record_inspection

from engineroom import Engine, operation

from ..catalog import CATALOG

CHOICES = [*Inspection.Result.choices, ("no_access", "Unable to access")]


def jobs_with(resource_class, operations):
    """The catalog's jobs, with another definition behind them."""
    engine = Engine()
    engine.register(resource_class)
    exposure = engine.expose(
        name="changed",
        resource="jobs",
        actors=("user",),
        fields=("asset_label", "due_at", "status_label"),
        operations=operations,
        restrict=assigned_to_actor,
    )
    (jobs,) = [entry for entry in CATALOG if entry.key == "jobs"]
    return [replace(jobs, exposure=exposure)]


class ThirdResultInput(InspectionInput):
    result = forms.ChoiceField(choices=CHOICES)


class ThirdResultJobs(Jobs):
    @operation(
        key="inspect",
        version=1,
        form=ThirdResultInput,
        allowed=may_inspect,
        conflict=StaleWorkOrder,
    )
    def inspect(self, ctx, job, values):
        return record_inspection(
            context=ctx,
            work_order=job,
            expected_revision=ctx.expected_revision,
            **values,
        )


def check_all_notes(result, notes):
    check_notes(result, notes)
    if result == "no_access" and not notes:
        raise ValidationError(
            {"notes": ValidationError("Explain what was in the way.", code="required")}
        )


@contextmanager
def third_result():
    """
    "Unable to access", with a reason. In the project that's one line in ``Inspection.Result``
    and one rule in ``check_notes()``, which the form and the service share.
    """
    column = Inspection._meta.get_field("result")
    before = column.choices
    with (
        mock.patch("workorders.forms.check_notes", check_all_notes),
        mock.patch("workorders.models.check_notes", check_all_notes),
    ):
        column.choices = CHOICES
        try:
            yield jobs_with(ThirdResultJobs, ["inspect"])
        finally:
            column.choices = before


class VisitInput(forms.Form):
    """Every type of input that the core can describe."""

    hours = forms.IntegerField(label="Hours spent", min_value=0, max_value=12)
    finished = forms.BooleanField(required=False)
    next_visit = forms.DateField(required=False)
    # A choice can be called "0" too.
    parts = forms.ChoiceField(choices=[("0", "None"), ("belt", "Belt")], required=False)
    remark = forms.CharField(required=False, max_length=20)


def visits(saved):
    """A new operation next to the inspection. It only remembers what it was called with."""

    class VisitedJobs(Jobs):
        @operation(key="log_visit", version=1, form=VisitInput, allowed=may_inspect)
        def log_visit(self, ctx, job, values):
            saved.append(values)

    return jobs_with(VisitedJobs, ["inspect", "log_visit"])


def second_version():
    """The same inspection, where version 1 isn't taken any more."""

    class NewerJobs(Jobs):
        @operation(key="inspect", version=2, form=InspectionInput, allowed=may_inspect)
        def inspect(self, ctx, job, values):
            raise AssertionError("Nobody has asked for this one.")

    return jobs_with(NewerJobs, ["inspect"])
