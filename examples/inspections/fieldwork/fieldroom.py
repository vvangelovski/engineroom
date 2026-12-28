"""
What technicians get in Fieldroom, which imports this by its name. The form, the policy, the scope
and the service are the project's own.
"""

from explorer.catalog import CATALOG
from fieldroom import Resource, site
from workorders.forms import InspectionInput
from workorders.models import WorkOrder
from workorders.operations import Jobs, assigned_to_actor, technician
from workorders.policies import may_inspect

from .adapter import offer

(JOBS,) = [entry for entry in CATALOG if entry.exposure is technician]


@site.register
class MyJobs(Resource):
    key = "jobs"
    model = WorkOrder
    label = JOBS.label
    # Fieldroom only takes columns of the model. So the exposure's asset_label and status_label,
    # which are properties, can't be here.
    fields = ("due_at", "status")
    policies = {"inspect": may_inspect}

    def get_queryset(self, request):
        """
        The scope and the restriction of the exposure, put together once more: Fieldroom wants a
        queryset, and an exposure has only records.
        """
        orders = WorkOrder.objects.visible_to(request.call)
        return orders.filter(assigned_to_actor(request.call)).order_by("due_at", "pk")

    def has_action_permission(self, request, record, action):
        policy = self.policies.get(action.key)
        return policy is not None and policy(request.call, record)

    inspect = offer(
        technician,
        Jobs,
        key="inspect",
        version=1,
        form=InspectionInput,
        label=JOBS.present("inspect").label,
    )
