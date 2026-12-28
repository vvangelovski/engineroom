"""Between any Fieldroom resource and an exposure. Nothing here is about inspections."""

from django import forms
from django.core.exceptions import (
    ImproperlyConfigured,
    PermissionDenied,
    ValidationError,
)
from fieldroom import Action

from engineroom import ModelResource, Status


def offer(exposure, resource_class, *, key, version, form, label):
    """
    An ``Action`` that calls an operation of the exposure. Its form and version are named here
    again, because an exposure describes an operation only together with a record.
    """
    action = Action(
        key=key, version=version, label=label, form=static_form(resource_class, form)
    )

    @action
    def perform(resource, request, record, cleaned_data):
        execute(
            exposure,
            request.call,
            record,
            operation=action.key,
            version=action.version,
            data=cleaned_data,
        )

    return action


def static_form(resource_class, form):
    """
    The form, if it's the same for everyone and every record. Fieldroom describes it before there
    is a record, from the class alone. It would show a choice without its options, and crash
    when an answer comes.
    """
    if (
        resource_class.get_form_kwargs is not ModelResource.get_form_kwargs
        or form.__init__ is not forms.Form.__init__
    ):
        raise ImproperlyConfigured(
            f"{form.__name__} can depend on the caller or the record, so it can't be described "
            "in a manifest."
        )
    return form


def execute(exposure, ctx, record, *, operation, version, data):
    """
    What the action does. Fieldroom has locked the record and compared its revision with
    the one of the command, so the record's own is what the device saw.
    """
    outcome = exposure.execute(
        ctx,
        record.pk,
        operation=operation,
        version=version,
        expected_revision=str(record.revision),
        data=data,
        include_record=False,
    )
    if outcome.status is Status.INVALID:
        raise ValidationError(
            {
                name: [ValidationError(e["message"], code=e["code"]) for e in errors]
                for name, errors in outcome.errors.items()
            }
        )
    if outcome.status in (Status.FORBIDDEN, Status.UNAVAILABLE):
        raise PermissionDenied
    if not outcome.ok:
        # A method can't tell Fieldroom that a record is stale, or a version gone. Fieldroom has
        # checked both, so this is a mistake in the project. Everything is undone.
        raise RuntimeError(f"Fieldroom let through what is {outcome.status} here.")
