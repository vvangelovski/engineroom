import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django import forms
from django.core.exceptions import FieldDoesNotExist, ImproperlyConfigured
from django.db import models
from django.utils.functional import cached_property

from .forms import check_field


@dataclass(frozen=True)
class Operation:
    key: str
    version: int
    form: type[forms.Form]
    allowed: Callable[[Any, Any], bool]
    conflict: type[Exception] | tuple[type[Exception], ...]
    handler: Callable


@dataclass(frozen=True)
class Service:
    declaration: Operation
    key: str | None


def operation(
    function=None, /, *, key=None, version=1, allowed=None, form=forms.Form, conflict=()
):
    """
    Make a method of a resource an operation, that an exposure can offer::

        @operation(key="inspect", version=1, form=InspectionInput,
                   allowed=may_inspect, conflict=StaleWorkOrder)
        def inspect(self, ctx, work_order, values): ...

    ``allowed`` is a policy of the project, called with the context and the record. The
    service has to check the same one. ``conflict`` is what the service raises when the record has
    changed.
    """

    def declare(fn):
        return Operation(key or fn.__name__, version, form, allowed, conflict, fn)

    def decorate(fn):
        fn.operation = declare(fn)
        return fn

    if function is None:
        return decorate
    if allowed is not None:
        # Assignment to a Resource. Do not modify a shared service function.
        return Service(declare(function), key)
    return decorate(function)


class ModelResource:
    """
    The records of a model that an actor can see, and what can be done with them. There's one
    instance for all requests, so keep nothing on it.
    """

    key = ""
    model = None
    # Everything that an exposure may choose from: fields with a value, and properties.
    fields = ()
    # Goes up with every change, so that nobody overwrites what they haven't seen.
    revision_field = None
    # The primary key always comes last, or pages could overlap.
    ordering = ()
    page_size = 25
    max_page_size = 100

    def scope(self, ctx):
        """
        The records that this caller can see, as a queryset. For a delegated call that's what
        the grant, the actor and whoever they act for all have in common.
        """
        raise NotImplementedError

    def get_form_kwargs(self, ctx, operation, record):
        """
        More for the form, such as the choices for this actor and record. The record is
        ``None`` when the operation is described without one.
        """
        return {}


def names(value, what):
    """A tuple of names. ``("inspect")`` is a string, and would be seven of them."""
    if isinstance(value, str):
        raise ImproperlyConfigured(f"{what} has to be a list or a tuple, not a string.")
    return tuple(value)


def get_column(model, name):
    """The model field with this name, if it's a value and not other records."""
    try:
        field = model._meta.get_field(name)
    except FieldDoesNotExist:
        return None
    # Django also finds the relation "queue" by the name of its column, "queue_id".
    return (
        field
        if field.concrete and not (field.is_relation and name == field.name)
        else None
    )


def is_value(model, name):
    attribute = inspect.getattr_static(model, name, None)
    return get_column(model, name) is not None or isinstance(
        attribute, property | cached_property
    )


def find_operations(resource):
    """``{key: {version: operation}}``"""
    found = {}
    for name in dir(type(resource)):
        declared = getattr(getattr(type(resource), name), "operation", None)
        if not isinstance(declared, Operation):
            continue
        if not callable(declared.allowed):
            raise ImproperlyConfigured(f"{name} needs an allowed policy.")
        versions = found.setdefault(declared.key, {})
        if declared.version in versions:
            raise ImproperlyConfigured(
                f"{type(resource).__name__} has more than one operation '{declared.key}' "
                f"version {declared.version}."
            )
        versions[declared.version] = declared
        for field_name, field in declared.form.base_fields.items():
            check_field(field_name, field)
    return found


def check_resource(resource):
    name = type(resource).__name__
    if not resource.key:
        raise ImproperlyConfigured(f"{name} needs a key.")
    if resource.model is None or not issubclass(resource.model, models.Model):
        raise ImproperlyConfigured(f"{name} needs a model.")
    if type(resource).scope is ModelResource.scope:
        raise ImproperlyConfigured(f"{name} needs a scope().")
    for field in names(resource.fields, f"{name}.fields"):
        if not is_value(resource.model, field):
            raise ImproperlyConfigured(
                f"{name}.fields has '{field}', which isn't a field with a value or a "
                f"property of {resource.model.__name__}."
            )
    if resource.revision_field and not get_column(
        resource.model, resource.revision_field
    ):
        raise ImproperlyConfigured(
            f"{name}.revision_field is '{resource.revision_field}', which isn't a field of "
            f"{resource.model.__name__}."
        )
