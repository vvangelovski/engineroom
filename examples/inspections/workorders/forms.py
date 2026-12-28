from django import forms

from .models import Inspection, check_notes


class InspectionInput(forms.Form):
    result = forms.ChoiceField(choices=Inspection.Result.choices)
    notes = forms.CharField(required=False, max_length=1000)

    def clean(self):
        data = super().clean()
        if "notes" in data:
            check_notes(data.get("result"), data["notes"])
        return data
