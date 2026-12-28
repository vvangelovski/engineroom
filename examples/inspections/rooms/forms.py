from django.core.exceptions import ValidationError
from workorders.forms import InspectionInput
from workorders.operations import contractor

from engineroom import Status


class InspectionForm(InspectionInput):
    """
    The declared inputs in a Frontroom block. The answers have a prefix. The job, its revision
    and the block come beside them, and aren't inputs of the operation.
    """

    def __init__(self, *args, initial=None, records=None, **kwargs):
        # Frontroom also gives what the block shows, which says nothing about permission, and
        # the initial values from the address, where only the job is taken from.
        super().__init__(*args, prefix="answer", label_suffix="", **kwargs)
        self.ctx = None  # Set by the block, for the visitor of this request.
        source = self.data if self.is_bound else initial or {}
        self.job_id = source.get("job")

    @property
    def revision(self):
        """What the job was when they opened it."""
        return self.data.get("revision")

    def save(self):
        """
        Frontroom calls this for valid answers. The operation gets them as they were sent, and
        checks everything itself: a form that's valid here is no permission.
        """
        if self.ctx is None:
            raise ValidationError("Nothing was saved.")
        outcome = contractor.execute(
            self.ctx,
            self.job_id,
            operation="inspect",
            version=1,
            expected_revision=self.revision,
            data={name: self.data.get(self.add_prefix(name)) for name in self.fields},
            include_record=False,
        )
        if outcome.status is Status.INVALID:
            raise ValidationError(outcome.form.errors.as_data())
        # The block says why, from the job as this visitor can see it now.
        if not outcome.ok:
            raise ValidationError("Nothing was saved.", code=outcome.status.value)
