<img src="docs/images/logo.svg" alt="Engineroom logo" width="80" height="80">

# Engineroom

Define a business operation once in Django: who can do it, with which records, what they fill in and what can
go wrong. Every interface of the project asks the same definition, whether it's an admin, a website or an app.

**This is a prototype.** Names and behavior will change, and it isn't on PyPI.

For Django views start with [request-based operations](docs/requests.md).
Use the explicit API below for multiple audiences, delegated actors and independent exposure policies.

```python
from engineroom import ActorRef, CallContext, Engine, ModelResource, operation

engine = Engine()


@engine.register
class Jobs(ModelResource):
    key = "jobs"
    model = WorkOrder
    fields = ("asset_label", "due_at", "status")
    revision_field = "revision"

    def scope(self, ctx):
        return WorkOrder.objects.visible_to(ctx)

    @operation(key="inspect", version=1, form=InspectionInput,
               allowed=may_inspect, conflict=StaleWorkOrder)
    def inspect(self, ctx, job, values):
        return record_inspection(context=ctx, work_order=job,
                                 expected_revision=ctx.expected_revision, **values)


# Registering publishes nothing. This does, for one interface.
contractor = engine.expose(
    name="contractor", resource="jobs", actors=("user",),
    fields=("asset_label", "due_at"), operations=("inspect",),
    restrict=lambda ctx: Q(assigned_to=ctx.actor.key),
)
```

```python
# After the project has found out who that is.
ctx = CallContext(actor=ActorRef("user", "my-site", str(request.user.pk)),
                  workspace="north", correlation_id=request_id)
job = contractor.get(ctx, pk)       # its fields, its revision, and what this user can do
outcome = contractor.execute(ctx, pk, operation="inspect", version=1,
                             expected_revision="17", data={"result": "pass"})
outcome.status                      # ok, invalid, unavailable, forbidden, conflict…
outcome.record                      # as it is now, or None if this user can't see it any more
outcome.result                      # what the service returned, here the Inspection
```

`result` is for your own code. It can be a model with private fields, so make the response of it name by name, and
don't serialize an outcome as it is. A caller that needs only the result says `include_record=False`. Then the record
isn't read again after the write, and everything is checked as always.

The model, queryset, policy, form and service are ordinary Django. The service checks everything itself, because
Engineroom's answer can be old by the time something is saved.

An actor doesn't have to be a user. It can be a partner's system or a device, with permissions of its own, or a
system that acts for a user who has granted that. An exposure names the kinds that it's for, and anyone else finds
nothing there. Engineroom doesn't sign anybody in, and stores no identities or grants: the project does.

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
proven yet. [Milestone 1A](docs/milestone-1a.md) adds a partner's system over HTTP and simulated printers, with
commands for trying both. [Milestone 1B](docs/milestone-1b.md) returns what a service returned, and finds an inspection
again whose answer got lost. [Milestone 2](docs/milestone-2.md) has the same inspection in
[Backroom](https://github.com/vvangelovski/django-backroom) and on a Wagtail page with
[Frontroom](https://github.com/vvangelovski/frontroom). Both are optional, and only that example needs them.
[Milestone 3](docs/milestone-3.md) has a client that knows none of the operations, and finds out what someone can do.
[Milestone 4](docs/milestone-4.md) has the inspection in [Fieldroom](https://github.com/vvangelovski/fieldroom), which is
optional too, and says when plain Django is the better choice.

## Tests

```shell
pip install tox
tox                  # everything
tox -e py313-django61
tox -e postgres      # concurrent transactions; connects with the PG* variables
tox -e wheel         # the wheel in an empty project
tox -e rooms         # with Backroom and Frontroom, which "tox" leaves out
tox -e fieldroom     # with Fieldroom, which it leaves out as well
```
