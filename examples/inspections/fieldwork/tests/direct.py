"""
The control: the same operation for Fieldroom in plain Django, without Engineroom's exposure. It
only takes the project's ``CallContext``, as ``before.py`` does.
"""

from explorer.catalog import CATALOG
from fieldroom import Action, Resource
from workorders.forms import InspectionInput
from workorders.models import WorkOrder
from workorders.policies import may_inspect
from workorders.services import record_inspection

JOBS = CATALOG[0]


class DirectJobs(Resource):
    key = "jobs"
    model = WorkOrder
    label = JOBS.label
    fields = ("due_at", "status")

    def get_queryset(self, request):
        orders = WorkOrder.objects.visible_to(request.call)
        return orders.filter(assigned_to=request.user).order_by("due_at", "pk")

    def has_action_permission(self, request, record, action):
        return action.key == "inspect" and may_inspect(request.call, record)

    @Action(
        key="inspect",
        label=JOBS.present("inspect").label,
        version=1,
        form=InspectionInput,
    )
    def inspect(self, request, job, cleaned_data):
        record_inspection(
            context=request.call,
            work_order=job,
            expected_revision=job.revision,
            **cleaned_data,
        )
