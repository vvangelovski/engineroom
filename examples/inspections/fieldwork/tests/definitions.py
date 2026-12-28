"""Changes that a developer would make on the server, without making them."""

from contextlib import contextmanager
from unittest import mock

from explorer.tests.definitions import CHOICES, check_all_notes
from workorders.forms import InspectionInput
from workorders.models import Inspection


@contextmanager
def third_result():
    """
    "Unable to access", with a reason. In the project that's one line in ``Inspection.Result``
    and one rule in ``check_notes()``. Everyone who uses the form gets it from there.
    """
    column = Inspection._meta.get_field("result")
    field = InspectionInput.base_fields["result"]
    before = column.choices, field.choices
    with (
        mock.patch("workorders.forms.check_notes", check_all_notes),
        mock.patch("workorders.models.check_notes", check_all_notes),
    ):
        column.choices = field.choices = CHOICES
        try:
            yield
        finally:
            column.choices, field.choices = before
