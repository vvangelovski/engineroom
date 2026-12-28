import json

from django import forms
from django.test import SimpleTestCase
from django.utils.translation import gettext_lazy, override

from engineroom.forms import describe_form


class DescribeFormTests(SimpleTestCase):
    def test_every_type(self):
        class Input(forms.Form):
            notes = forms.CharField(required=False, min_length=2, max_length=9)
            agreed = forms.BooleanField(label="I agree")
            count = forms.IntegerField(min_value=0, max_value=5)
            due_on = forms.DateField()

        self.assertEqual(
            describe_form(Input()),
            [
                {
                    "key": "notes",
                    "type": "text",
                    "label": "Notes",
                    "required": False,
                    "max_length": 9,
                    "min_length": 2,
                },
                {
                    "key": "agreed",
                    "type": "boolean",
                    "label": "I agree",
                    "required": True,
                },
                {
                    "key": "count",
                    "type": "integer",
                    "label": "Count",
                    "required": True,
                    "max_value": 5,
                    "min_value": 0,
                },
                {"key": "due_on", "type": "date", "label": "Due on", "required": True},
            ],
        )

    def test_choices_in_groups_and_an_empty_one(self):
        class Input(forms.Form):
            size = forms.ChoiceField(
                choices=[("", "Choose"), ("Usual", [(1, "One")]), (2, "Two")]
            )

        self.assertEqual(
            describe_form(Input())[0]["choices"],
            [{"value": "1", "label": "One"}, {"value": "2", "label": "Two"}],
        )

    def test_labels_are_in_the_language_of_the_moment_and_codes_are_not(self):
        class Input(forms.Form):
            day = forms.ChoiceField(
                label=gettext_lazy("Yes"), choices=[("no", gettext_lazy("No"))]
            )

        form = Input()
        with override("de"):
            described = json.loads(json.dumps(describe_form(form)))
        self.assertEqual(described[0]["label"], "Ja")
        self.assertEqual(described[0]["choices"], [{"value": "no", "label": "Nein"}])
