"""What doesn't get through, each with the smallest case that shows it."""

from django import forms
from django.core.checks import run_checks
from django.core.exceptions import ImproperlyConfigured
from django.test import TestCase
from fieldroom import Action
from fieldroom.development import DevelopmentSite
from workorders.forms import InspectionInput
from workorders.operations import Jobs, assigned_to_actor, technician
from workorders.policies import may_inspect

from engineroom import CallContext, Engine, operation

from ..adapter import offer
from ..consumer import Unsupported
from ..fieldroom import MyJobs
from ..site import Site, user_ref
from .base import FieldCase, command, inspect_path, serving


class PartsInput(forms.Form):
    """The parts are those of one job."""

    part = forms.ChoiceField()

    def __init__(self, *args, parts=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["part"].choices = parts


class PartsJobs(Jobs):
    def get_form_kwargs(self, ctx, operation, record):
        if operation.key != "order_part" or record is None:
            return {}
        return {"parts": [("p-1", f"A part of the {record.asset_label}")]}

    @operation(key="order_part", version=1, form=PartsInput, allowed=may_inspect)
    def order_part(self, ctx, job, values):
        raise AssertionError("Nobody can get here.")


def expose_parts():
    engine = Engine()
    engine.register(PartsJobs)
    return engine.expose(
        name="parts",
        resource="jobs",
        actors=["user"],
        fields=[],
        operations=["inspect", "order_part"],
        restrict=assigned_to_actor,
    )


class RecordDependentTests(FieldCase, TestCase):
    """Fieldroom has one form for all records. Engineroom has one for each."""

    def test_engineroom_has_the_choices_only_with_a_record(self):
        exposure, ctx = expose_parts(), self.context(self.technician)
        self.assertIsNone(exposure.describe(ctx))
        order = self.work_order("Lift", self.technician)
        for described, choices in [
            (exposure.describe(ctx)["operations"], []),
            (
                exposure.get(ctx, order.pk).operations,
                [{"value": "p-1", "label": "A part of the Lift"}],
            ),
        ]:
            (part,) = [o for o in described if o["key"] == "order_part"]
            self.assertEqual(part["inputs"][0]["choices"], choices)

    def test_the_adapter_refuses_to_offer_it(self):
        options = {"version": 1, "label": "Order a part"}
        with self.assertRaises(ImproperlyConfigured):
            offer(
                expose_parts(), PartsJobs, key="order_part", form=PartsInput, **options
            )
        # The form alone says so too.
        with self.assertRaises(ImproperlyConfigured):
            offer(technician, Jobs, key="inspect", form=PartsInput, **options)
        # This one never changes, and there's no way to ask. So it's refused as well.
        with self.assertRaises(ImproperlyConfigured):
            offer(
                expose_parts(),
                PartsJobs,
                key="inspect",
                form=InspectionInput,
                **options,
            )

    def test_fieldroom_would_offer_it_without_choices(self):
        class Unguarded(MyJobs):
            policies = {"order_part": may_inspect}
            inspect = None

            @Action(key="order_part", form=PartsInput)
            def order_part(self, request, job, cleaned_data):
                raise AssertionError("Nobody can get here.")

        order = self.work_order("Lift", self.technician)
        with serving(Unguarded):
            self.assertEqual([e for e in run_checks() if e.obj is Unguarded], [])
            consumer = self.consumer(self.technician)
            with self.assertRaises(Unsupported):
                consumer.open("jobs", str(order.pk), "order_part")
            path = inspect_path(order).replace("inspect", "order_part")
            body = command(answers={"part": "p-1"})
            answer = self.ask(self.technician, "POST", path, body)
            self.assertCode(answer, "invalid_answers")


class ManifestTests(FieldCase, TestCase):
    def test_no_static_description_without_a_record(self):
        """The inspection is the same for every job, and the exposure can't say so in advance."""
        ctx = self.context(self.technician)
        self.assertIsNone(technician.describe(ctx))
        self.assertIsNone(technician.describe(self.context(self.outsider)))

    def test_fieldroom_describes_everything_to_everyone(self):
        """Without the check in ``Site.authenticate()``. No resource can be hidden by itself."""

        class Ungated(DevelopmentSite):
            def authenticate(self, request):
                user = super().authenticate(request)
                request.call = CallContext(user_ref(user), "north", "call-1")
                return user

            get_workspace = Site.get_workspace

        with serving(MyJobs, site_class=Ungated):
            status, manifest = self.ask(self.outsider, "GET", "v1/manifest")
        self.assertEqual(status, 200)
        (action,) = manifest["resources"][0]["actions"]
        self.assertEqual(action["key"], "inspect")


class DeclarationTests(FieldCase, TestCase):
    def problems(self, resource):
        with serving(resource):
            return {e.id: e.msg for e in run_checks() if e.obj is resource}

    def test_a_property_cannot_be_a_field(self):
        """So nobody sees in Fieldroom which equipment a job is about."""

        class Labelled(MyJobs):
            fields = ("asset_label", "due_at", "status_label")

        order = self.work_order("Lift", self.technician)
        shown = technician.get(self.context(self.technician), order.pk).fields
        self.assertEqual(
            (shown["asset_label"], shown["status_label"]), ("Lift", "Open")
        )
        found = self.problems(Labelled)
        self.assertEqual(list(found), ["fieldroom.E006"])
        self.assertIn("isn't a field of WorkOrder", found["fieldroom.E006"])

    def test_a_whole_number_cannot_be_asked_for(self):
        """Engineroom can describe it. Fieldroom's checks stop the project from starting."""

        class HoursInput(forms.Form):
            hours = forms.IntegerField()

        class Hours(MyJobs):
            inspect = offer(
                technician, Jobs, key="inspect", version=1, form=HoursInput, label="x"
            )

        self.assertEqual(list(self.problems(Hours)), ["fieldroom.E015"])
