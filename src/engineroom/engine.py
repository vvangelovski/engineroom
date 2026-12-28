from django.core.exceptions import ImproperlyConfigured

from .exposures import Exposure
from .resources import check_resource, find_operations, get_column, names


class Engine:
    """
    The resources of a project, and what each interface gets of them. Both are checked right
    away, so that a mistake shows when the project starts.
    """

    def __init__(self):
        self._resources = {}
        self._exposures = set()

    def register(self, resource_class):
        """Make a resource known. Nothing can use it until it's exposed."""
        resource = resource_class()
        check_resource(resource)
        if resource.key in self._resources:
            raise ImproperlyConfigured(
                f"There's already a resource with the key '{resource.key}'."
            )
        self._resources[resource.key] = (resource, find_operations(resource))
        return resource_class

    def expose(
        self,
        *,
        name,
        resource,
        actors,
        fields,
        delegated=False,
        operations=(),
        filters=(),
        restrict=None,
    ):
        """
        Choose what an interface gets. ``actors`` are the kinds that it's for, and anyone else
        gets nothing. It takes direct calls, or with ``delegated`` only those on behalf of
        someone. ``restrict(ctx)`` returns a ``Q`` that narrows the scope of the resource, and
        can't widen it.
        """
        if name in self._exposures:
            raise ImproperlyConfigured(f"There's already an exposure named '{name}'.")
        if resource not in self._resources:
            raise ImproperlyConfigured(
                f"The exposure '{name}' is of '{resource}', which isn't registered."
            )
        declared, registered = self._resources[resource]
        actors = names(actors, f"The actors of the exposure '{name}'")
        if not actors:
            raise ImproperlyConfigured(
                f"The exposure '{name}' needs the kinds of actors."
            )
        fields = names(fields, f"The fields of the exposure '{name}'")
        operations = names(operations, f"The operations of the exposure '{name}'")
        filters = names(filters, f"The filters of the exposure '{name}'")

        def check(values, allowed, problem):
            for value in values:
                if not allowed(value):
                    raise ImproperlyConfigured(
                        f"The exposure '{name}' has '{value}', {problem}"
                    )

        check(
            fields,
            declared.fields.__contains__,
            "which isn't in the resource's fields.",
        )
        check(
            operations, registered.__contains__, "which isn't a registered operation."
        )
        check(
            filters,
            lambda value: value in fields and get_column(declared.model, value),
            "which can't be a filter: it has to be a field of the model that's exposed.",
        )
        self._exposures.add(name)
        return Exposure(
            name=name,
            resource=declared,
            actors=actors,
            delegated=delegated,
            fields=fields,
            operations={key: registered[key] for key in operations},
            filters=filters,
            restrict=restrict,
        )
