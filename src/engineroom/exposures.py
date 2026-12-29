import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace

from django.core.exceptions import (
    NON_FIELD_ERRORS,
    PermissionDenied,
    ValidationError,
)
from django.core.paginator import InvalidPage, Paginator
from django.db.models import Q

from .forms import describe_form
from .outcomes import Outcome, Status
from .resources import ModelResource, get_column

logger = logging.getLogger("engineroom")


@dataclass(frozen=True)
class Record:
    """What an interface gets of one record: never the model itself."""

    resource: str
    id: str
    revision: str | None
    # Values as Python has them. How a date is written is up to the interface.
    fields: dict
    # What this actor can do with it now. Asking says nothing about a moment later.
    operations: tuple


@dataclass(frozen=True)
class Exposure:
    """What one interface gets of a resource. Made by ``Engine.expose()``."""

    name: str
    resource: ModelResource
    actors: tuple
    delegated: bool
    fields: tuple
    operations: dict  # {key: {version: Operation}}
    filters: tuple
    restrict: Callable | None

    def describe(self, ctx):
        """
        The fields, filters and operations, without any record. ``None`` if there's no
        record that the actor can see.
        """
        if not self._records(ctx).exists():
            return None
        return {
            "resource": self.resource.key,
            "fields": list(self.fields),
            "filters": list(self.filters),
            "operations": [
                self._describe_operation(ctx, operation, None)
                for operation in self._current_operations()
            ],
        }

    def list(self, ctx, *, filters=None, page=1, page_size=None):
        """
        A Django ``Page`` of records. Their operations have no inputs, since those can take
        queries for each: ``get()`` has them. A filter or page that can't be is a
        ``ValidationError``.
        """
        records = self._records(ctx).filter(**self._clean_filters(filters or {}))
        records = records.order_by(*self.resource.ordering, "pk")
        paginator = Paginator(records, self._clean_page_size(page_size))
        try:
            found = paginator.page(page)
        except InvalidPage as error:
            raise ValidationError(str(error), code="invalid_page") from None
        found.object_list = [
            self._project(
                record,
                [
                    {"key": operation.key, "version": operation.version}
                    for operation in self._allowed_operations(ctx, record)
                ],
            )
            for record in found.object_list
        ]
        return found

    def operations_for(self, ctx, record_ids):
        """Scope once per batch. Application policies and forms can still query."""
        if record_ids is None:
            raise TypeError("Supply a collection of record IDs.")
        return {
            obj.pk: [
                self._describe_operation(ctx, op, obj)
                for op in self._allowed_operations(ctx, obj)
            ]
            for obj in self._records(ctx).in_bulk(record_ids).values()
        }

    def get(self, ctx, record_id):
        """One record with what can be done with it, or ``None``."""
        record = self._find(ctx, record_id)
        if record is None:
            return None
        return self._project(
            record,
            [
                self._describe_operation(ctx, operation, record)
                for operation in self._allowed_operations(ctx, record)
            ],
        )

    def execute(
        self,
        ctx,
        record_id,
        *,
        operation,
        version,
        expected_revision=None,
        data=None,
        include_record=True,
    ):
        """
        Check everything again, and call the operation. Whatever is refused is an outcome.
        A crash isn't: it goes on to the caller, with the correlation id in its traceback.

        The outcome has the record as it is now, with the fields that are exposed, and what the
        operation returned as ``result``. With ``include_record=False`` the record isn't read
        again after the operation. Everything is still checked before it.

        Every decision goes to the log "engineroom", without the data.
        """
        decision = "crashed"
        try:
            outcome = self._execute(
                ctx,
                record_id,
                operation,
                version,
                expected_revision,
                data,
                include_record,
            )
            decision = outcome.status.value
        finally:
            self._log(ctx, record_id, operation, version, decision)
        return outcome

    def _execute(
        self,
        ctx,
        record_id,
        operation,
        version,
        expected_revision,
        data,
        include_record,
    ):
        if not self._takes(ctx):
            return Outcome(Status.UNAVAILABLE)
        versions = self.operations.get(operation)
        if versions is None:
            return Outcome(Status.UNAVAILABLE)
        if version not in versions:
            return Outcome(Status.UNSUPPORTED_VERSION)
        operation = versions[version]

        record = self._find(ctx, record_id)
        if record is None:
            return Outcome(Status.UNAVAILABLE)
        if expected_revision is not None:
            expected_revision = str(expected_revision)
        # Before the policy, which may refuse only because of what has changed. Without a
        # revision the caller can't have seen this one, so that's a conflict too.
        current = self._get_revision(record)
        if current is not None and expected_revision != current:
            return Outcome(Status.CONFLICT)
        if not operation.allowed(ctx, record):
            return Outcome(Status.FORBIDDEN)

        data = {} if data is None else data
        if not isinstance(data, Mapping):
            error = {"message": "This has to be an object.", "code": "invalid"}
            return Outcome(Status.INVALID, errors={NON_FIELD_ERRORS: [error]})
        form = self._get_form(ctx, operation, record, data)
        unknown = {
            str(name): [{"message": "There's no such input.", "code": "unknown"}]
            for name in data
            if name not in form.fields
        }
        if unknown or not form.is_valid():
            errors = {**form.errors.get_json_data(), **unknown}
            return Outcome(Status.INVALID, errors=errors, form=form)

        call = replace(ctx, expected_revision=expected_revision)
        try:
            result = operation.handler(self.resource, call, record, form.cleaned_data)
        except operation.conflict:
            return Outcome(Status.CONFLICT)
        except PermissionDenied:
            return Outcome(Status.FORBIDDEN)
        except self.resource.model.DoesNotExist:
            return Outcome(Status.UNAVAILABLE)
        except ValidationError as error:
            add_errors(form, error)
            return Outcome(
                Status.INVALID, errors=form.errors.get_json_data(), form=form
            )
        except Exception as error:
            error.add_note(
                f"In {self.resource.key}.{operation.key} version {operation.version}, "
                f"exposed as '{self.name}'. Correlation id: {ctx.correlation_id}"
            )
            raise
        record = self.get(ctx, record_id) if include_record else None
        return Outcome(Status.OK, record=record, result=result)

    def _log(self, ctx, record_id, operation, version, decision):
        # The caller can have made up these three.
        name = shorten(f"{self.resource.key}.{operation}")
        target, version = shorten(record_id), shorten(version)
        logger.info(
            "%s version %s of %s by %s for %s: %s",
            name,
            version,
            target,
            ctx.actor,
            ctx.on_behalf_of or "themselves",
            decision,
            extra={
                "actor": ctx.actor,
                "on_behalf_of": ctx.on_behalf_of,
                "grant_id": ctx.grant_id,
                "workspace": ctx.workspace,
                "correlation_id": ctx.correlation_id,
                "exposure": self.name,
                "operation": name,
                "version": version,
                "target": target,
                "decision": decision,
            },
        )

    def _takes(self, ctx):
        return ctx.actor.kind in self.actors and ctx.is_delegated == self.delegated

    def _records(self, ctx):
        if not self._takes(ctx):
            return self.resource.model._default_manager.none()
        restriction = self.restrict(ctx) if self.restrict else Q()
        return self.resource.scope(ctx).filter(restriction)

    def _find(self, ctx, record_id):
        try:
            pk = self.resource.model._meta.pk.to_python(record_id)
        except ValidationError:
            return None
        return self._records(ctx).filter(pk=pk).first()

    def _clean_filters(self, filters):
        cleaned = {}
        for name, value in filters.items():
            if name not in self.filters:
                raise ValidationError(
                    "There's no filter '%(name)s'.",
                    code="unsupported_filter",
                    params={"name": name},
                )
            cleaned[name] = get_column(self.resource.model, name).to_python(value)
        return cleaned

    def _clean_page_size(self, page_size):
        if page_size is None:
            return self.resource.page_size
        try:
            size = int(page_size)
        except (TypeError, ValueError):
            size = 0
        if not 1 <= size <= self.resource.max_page_size:
            raise ValidationError(
                "A page has 1 to %(max)s records.",
                code="invalid_page_size",
                params={"max": self.resource.max_page_size},
            )
        return size

    def _current_operations(self):
        """The newest version of each. ``execute()`` still takes the older ones."""
        return [versions[max(versions)] for versions in self.operations.values()]

    def _allowed_operations(self, ctx, record):
        return [
            operation
            for operation in self._current_operations()
            if operation.allowed(ctx, record)
        ]

    def _get_form(self, ctx, operation, record, data=None):
        kwargs = self.resource.get_form_kwargs(ctx, operation, record)
        return operation.form(data, **kwargs)

    def _describe_operation(self, ctx, operation, record):
        return {
            "key": operation.key,
            "version": operation.version,
            "inputs": describe_form(self._get_form(ctx, operation, record)),
        }

    def _get_revision(self, record):
        field = self.resource.revision_field
        return str(getattr(record, field)) if field else None

    def _project(self, record, operations):
        return Record(
            resource=self.resource.key,
            id=str(record.pk),
            revision=self._get_revision(record),
            fields={name: getattr(record, name) for name in self.fields},
            operations=tuple(operations),
        )


def shorten(value):
    """One line of at most 100 characters, for the log."""
    return "".join(c if c.isprintable() else "?" for c in str(value)[:100])


def add_errors(form, error):
    """As ``form.add_error()``, which crashes for a field that the form doesn't have."""
    if not hasattr(error, "error_dict"):
        form.add_error(None, error)
        return
    for name, errors in error.error_dict.items():
        form.add_error(name if name in form.fields else None, errors)
