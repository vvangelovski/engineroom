# Request-based operations

Add `"engineroom"` to INSTALLED_APPS to discover each installed application's
`operations.py`, or import the declarations explicitly at startup.
Registration creates an internal Django-user exposure. It adds no routes.
Use [the explicit API](../README.md) to expose operations to other actors.

This example uses the test Ticket model. A trusted view sets request.workspace
from a verified team membership. The owner field stores the user's key as text.

```python
from engineroom import Resource, available_operations, execute, operation, register

@register(Ticket)
class Tickets(Resource):
    fields = ("title",)

    def get_queryset(self, request):
        return Ticket.objects.filter(team=request.workspace)

    def can_close(self, request, ticket):
        return ticket.owner == str(request.user.pk) and ticket.state == "open"

    @operation
    def close(self, request, ticket):
        return close_ticket(ticket, request.user, request.workspace)

actions = available_operations(request, ticket)
assert [action["key"] for action in actions] == ["close"]
result = execute(request, Ticket, ticket.pk, "close", revision=ticket.revision)
assert result.ok
assert available_operations(request, ticket) == []
```

Discovery reloads the record through the current queryset. It returns None
for an invisible record and an empty list when no operation is allowed.
You can also pass `available_operations(request, Ticket, pk)`.
Execution returns an Outcome without reloading a projected record.
Use result.status, result.errors and result.ok. Keep result.result internal.

Use `@operation(form=Report)` and accept cleaned fields as keyword arguments
after request and the record. Pass `data=request.POST.dict()` only after
selecting the operation inputs and removing transport fields such as CSRF.
Unknown inputs are rejected. The default version is 1. Specify version on
both declaration and execution when advancing it.

For an existing service use
`rename = operation(save_title, form=Rename, allowed=may_rename)`.
The policy receives (record, user) and the service receives
(record, user, **cleaned_fields). The attribute name supplies the operation key.
A method without an explicit policy needs can_METHOD(request, record).
Missing policies deny access. Use the method form for request-specific logic.

Use authenticated active Django users with persistent primary keys. The
workspace fallback "default" is for single-workspace applications. Always
scope the queryset and derive membership server-side. Protect browser writes
with CSRF and POST. The adapter supplies neither transactions nor retry receipts.

A non-null integer revision column named revision enables optimistic checks.
For another column set revision_field explicitly. Without a revision column
there is no automatic stale-write check. Services must recheck authorization
and update conditionally or lock inside their transaction, advancing the
revision on success. Set conflict on the resource or decorator to map your
stale-write exception to a conflict. The [tests](../tests/test_simple.py)
show service binding, form validation and how the example closes a ticket.
