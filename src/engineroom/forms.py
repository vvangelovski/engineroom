"""Describe a Django form in plain data that any client can read."""

from django import forms
from django.core.exceptions import ImproperlyConfigured
from django.utils.choices import flatten_choices

# Looked up by the exact class. A subclass has rules of its own that a client wouldn't hear
# of: to Python, a DecimalField is an IntegerField and a JSONField is a CharField.
TYPES = {
    forms.CharField: "text",
    forms.BooleanField: "boolean",
    forms.IntegerField: "integer",
    forms.DateField: "date",
    forms.ChoiceField: "choice",
}
LIMITS = ["max_length", "min_length", "max_value", "min_value"]


def check_field(name, field):
    if type(field) not in TYPES:
        raise ImproperlyConfigured(
            f"The input '{name}' is a {type(field).__name__}, which can't be described. "
            f"Use one of {', '.join(sorted(t.__name__ for t in TYPES))}."
        )


def describe_field(name, field):
    check_field(name, field)
    label = field.label if field.label is not None else forms.utils.pretty_name(name)
    described = {
        "key": name,
        "type": TYPES[type(field)],
        "label": str(label),
        "required": field.required,
    }
    for limit in LIMITS:
        if getattr(field, limit, None) is not None:
            described[limit] = getattr(field, limit)
    if described["type"] == "choice":
        described["choices"] = [
            {"value": str(value), "label": str(label)}
            for value, label in flatten_choices(field.choices)
            # The empty choice is how a select shows that nothing is chosen.
            if value not in ("", None)
        ]
    return described


def describe_form(form):
    return [describe_field(name, field) for name, field in form.fields.items()]
