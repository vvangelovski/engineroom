# Engineroom

Define a business operation once in Django: who can do it, with which records, what they fill in and what can
go wrong. Every interface of the project asks the same definition, whether it's an admin, a website or an app.

**This is a prototype.** Names and behavior will change, and it isn't on PyPI.

```python
from engineroom import Context, Engine, ModelResource, operation

engine = Engine()


@engine.register
class Jobs(ModelResource):
    key = "jobs"
    model = WorkOrder
    fields = ("asset_label", "due_at", "status")
    revision_field = "revision"

    def scope(self, ctx):
        return WorkOrder.objects.visible_to(ctx.actor, ctx.workspace)

    @operation(key="inspect", version=1, form=InspectionInput,
               allowed=may_inspect, conflict=StaleWorkOrder)
    def inspect(self, ctx, job, values):
        return record_inspection(actor=ctx.actor, workspace=ctx.workspace, work_order=job,
                                 expected_revision=ctx.expected_revision, **values)


# Registering publishes nothing. This does, for one interface.
contractor = engine.expose(
    name="contractor", resource="jobs",
    fields=("asset_label", "due_at"), operations=("inspect",),
    restrict=lambda ctx: Q(assigned_to=ctx.actor.pk),
)
```

```python
ctx = Context(actor=request.user, workspace=workspace)
job = contractor.get(ctx, pk)       # its fields, its revision, and what this user can do
outcome = contractor.execute(ctx, pk, operation="inspect", version=1,
                             expected_revision="17", data={"result": "pass"})
outcome.status                      # ok, invalid, unavailable, forbidden, conflict…
```

The model, queryset, policy, form and service are ordinary Django, and work without Engineroom. The service
checks everything itself, because Engineroom's answer can be old by the time something is saved.

## Try it

It needs Python 3.12 or newer and Django 5.2 or newer.

```shell
pip install -e .
cd examples/inspections
python manage.py migrate
python manage.py demo
python manage.py runserver
```

Sign in as `supervisor` or `contractor`, with the password `demo`. Each has the same pages twice: in plain Django
([before.py](examples/inspections/workorders/before.py)) and with Engineroom
([after.py](examples/inspections/workorders/after.py), [operations.py](examples/inspections/workorders/operations.py)).

[What the prototype shows so far](docs/prototype.md) has the comparison, the whole public surface, and what isn't
proven yet.

## Tests

```shell
pip install tox
tox                  # everything
tox -e py313-django61
tox -e postgres      # concurrent transactions; connects with the PG* variables
tox -e wheel         # the wheel in an empty project
```
