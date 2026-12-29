"""Request-based declarations compiled to normal, internal user exposures."""

from dataclasses import dataclass, field
from uuid import uuid4

from django.core.exceptions import ImproperlyConfigured
from django.db import models
from django.http import HttpRequest

from .context import ActorRef, CallContext
from .engine import Engine
from .outcomes import Outcome, Status
from .resources import ModelResource, Operation, Service, get_column, operation


@dataclass(frozen=True, slots=True, kw_only=True)
class _RequestContext(CallContext):
    request: HttpRequest = field(repr=False, compare=False)


def _context(request):
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated or not user.is_active or user.pk is None:
        return None
    workspace = getattr(request, "workspace", "default")
    if not isinstance(workspace, str) or not workspace:
        raise ImproperlyConfigured("request.workspace must be a nonempty string.")
    return _RequestContext(
        ActorRef("user", "django", str(user.pk)),
        workspace,
        str(uuid4()),
        request=request,
    )


class Resource:
    """Declare get_queryset(request) and operations. No HTTP routes are installed."""

    fields = ()
    revision_field = "auto"
    conflict = ()

    def get_queryset(self, request):
        raise NotImplementedError


def _bind(cls, name, spec, service):
    key = (service.key or name) if service else spec.key

    def policy(ctx, obj):
        if spec.allowed is not None:
            return spec.allowed(obj, ctx.request.user)
        check = getattr(cls(), "can_" + name, None)
        return check is not None and check(ctx.request, obj)

    @operation(
        key=key,
        version=spec.version,
        form=spec.form,
        allowed=policy,
        conflict=spec.conflict or cls.conflict,
    )
    def invoke(self, ctx, obj, values):
        if service:
            return spec.handler(obj, ctx.request.user, **values)
        return spec.handler(cls(), ctx.request, obj, **values)

    return invoke


def _compile(model, cls):
    if not issubclass(cls, Resource) or cls.get_queryset is Resource.get_queryset:
        raise ImproperlyConfigured("A Resource needs get_queryset(request).")
    revision = cls.revision_field
    if revision == "auto":
        column = get_column(model, "revision")
        if column is not None and (
            not isinstance(column, models.IntegerField) or column.null
        ):
            raise ImproperlyConfigured(
                "Specify revision_field explicitly for this model."
            )
        revision = "revision" if column is not None else None

    def scope(self, ctx):
        rows = cls().get_queryset(ctx.request)
        if getattr(rows, "model", None) is not model:
            raise ImproperlyConfigured("get_queryset must select the registered model.")
        return rows

    attrs = {
        "model": model,
        "key": model._meta.label_lower,
        "fields": cls.fields,
        "revision_field": revision,
        "scope": scope,
    }
    keys = []
    for name in dir(cls):
        value = getattr(cls, name)
        service = value if isinstance(value, Service) else None
        spec = value.declaration if service else getattr(value, "operation", None)
        if not isinstance(spec, Operation):
            continue
        if type(spec.version) is not int or spec.version < 1:
            raise ImproperlyConfigured(
                "An operation version must be a positive integer."
            )
        if spec.allowed is not None and not callable(spec.allowed):
            raise ImproperlyConfigured("An explicit policy must be callable.")
        bound = _bind(cls, name, spec, service)
        attrs["_operation_" + name] = bound
        keys.append(bound.operation.key)
    resource = type(cls.__name__, (ModelResource,), attrs)
    engine = Engine()
    engine.register(resource)
    return engine.expose(
        name=resource.key,
        resource=resource.key,
        actors=("user",),
        fields=cls.fields,
        operations=keys,
    )


class Registry:
    def __init__(self):
        self._exposures = {}

    def register(self, model):
        def decorate(cls):
            if model in self._exposures:
                raise ImproperlyConfigured(
                    f"{model._meta.label} is already registered."
                )
            self._exposures[model] = _compile(model, cls)
            return cls

        return decorate

    def execute(
        self, request, model, record_id, action, *, revision=None, data=None, version=1
    ):
        ctx = _context(request)
        if ctx is None:
            return Outcome(Status.FORBIDDEN)
        if type(version) is not int:
            return Outcome(Status.UNSUPPORTED_VERSION)
        return self._exposures[model].execute(
            ctx,
            record_id,
            operation=action,
            version=version,
            expected_revision=revision,
            data=data,
            include_record=False,
        )

    def operation_form(self, model, key, *, version=1):
        """Look up a declared form for an explicit adapter, never permission."""
        return self._exposures[model].operations[key][version].form

    def operations_for(self, request, model, record_ids):
        """Return descriptions by native primary key. Omit invisible records."""
        ctx = _context(request)
        if ctx is None:
            return {}
        exposure = self._exposures[model]
        return exposure.operations_for(ctx, record_ids)

    def available_operations(self, request, instance_or_model, record_id=None):
        """Re-read through scope even when given an instance. None means invisible."""
        ctx = _context(request)
        if ctx is None:
            return None
        model = instance_or_model
        if isinstance(model, models.Model):
            record_id = model.pk
            model = type(model)
        record = self._exposures[model].get(ctx, record_id)
        return list(record.operations) if record else None


default_registry = Registry()
register = default_registry.register
execute = default_registry.execute
available_operations = default_registry.available_operations
operations_for = default_registry.operations_for
operation_form = default_registry.operation_form
