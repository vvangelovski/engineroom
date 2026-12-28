"""A second small domain, so that the core isn't tested through the inspections."""

from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q

from engineroom import ActorRef, CallContext, Engine, ModelResource, operation

from .models import Ticket


class Stale(Exception):
    pass


class CloseInput(forms.Form):
    reason = forms.ChoiceField(choices=[("done", "Done"), ("duplicate", "Duplicate")])
    duplicate_of = forms.ChoiceField(required=False)
    note = forms.CharField(required=False, max_length=20)

    def __init__(self, *args, others=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["duplicate_of"].choices = [(t.pk, t.title) for t in others]

    def clean(self):
        data = super().clean()
        missing = "duplicate_of" not in self.errors and not data.get("duplicate_of")
        if data.get("reason") == "duplicate" and missing:
            self.add_error(
                "duplicate_of", forms.ValidationError("Of which?", code="required")
            )
        return data


def person(name, workspace="red", **options):
    actor = ActorRef(kind="person", issuer="tests", key=name)
    options = {"correlation_id": f"call-by-{name}", **options}
    return CallContext(actor=actor, workspace=workspace, **options)


def may_close(ctx, ticket):
    return ticket.owner == ctx.actor.key and ticket.state == "open"


@transaction.atomic
def close(ticket, note):
    """Its notes are orders to fail in every way that a service can."""
    Ticket.objects.filter(pk=ticket.pk).update(
        state="closed", revision=ticket.revision + 1
    )
    match note:
        case "stale":
            raise Stale
        case "denied":
            raise PermissionDenied("because of the secret")
        case "gone":
            raise Ticket.DoesNotExist
        case "field":
            raise ValidationError(
                {"note": ValidationError("Not that note.", code="taste")}
            )
        case "private field":
            raise ValidationError({"secret": ValidationError("No.", code="nope")})
        case "plain":
            raise ValidationError("Not today.", code="holiday")
        case "crash":
            raise RuntimeError("bug")
        case "hand over":
            Ticket.objects.filter(pk=ticket.pk).update(team="elsewhere")
    return ticket


class Tickets(ModelResource):
    key = "tickets"
    model = Ticket
    fields = ("id", "title", "queue_name", "state", "priority", "secret")
    revision_field = "revision"
    ordering = ("-priority",)
    page_size = 2
    max_page_size = 50

    def scope(self, ctx):
        return Ticket.objects.filter(team=ctx.workspace).select_related("queue")

    def get_form_kwargs(self, ctx, operation, record):
        if record is None or operation.form is not CloseInput:
            return {}
        return {"others": self.scope(ctx).exclude(pk=record.pk)}

    @operation(
        key="close", version=1, form=CloseInput, allowed=may_close, conflict=Stale
    )
    def close(self, ctx, ticket, values):
        return close(ticket, values["note"])


def mine(ctx):
    return Q(owner=ctx.actor.key)


def build(resource_class=Tickets, **options):
    engine = Engine()
    engine.register(resource_class)
    return engine.expose(
        **{
            "name": "desk",
            "resource": "tickets",
            "actors": ("person",),
            "fields": ("id", "title", "queue_name", "state"),
            "operations": ("close",),
            "filters": ("state",),
            **options,
        }
    )
