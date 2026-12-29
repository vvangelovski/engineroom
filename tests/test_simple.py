from types import SimpleNamespace

from django import forms
from django.core.exceptions import ImproperlyConfigured
from django.test import RequestFactory, TestCase

from engineroom import Registry, Resource, Status, operation

from .models import Queue, Ticket


class Rename(forms.Form):
    title = forms.CharField(max_length=50)


class Stale(Exception):
    pass


def save_title(ticket, user, *, title):
    if not Ticket.objects.filter(
        pk=ticket.pk, owner=user.pk, revision=ticket.revision
    ).update(title=title, revision=ticket.revision + 1):
        raise Stale
    return title


class Tickets(Resource):
    fields = ("title",)
    conflict = Stale

    def get_queryset(self, request):
        return Ticket.objects.filter(team=request.workspace)

    rename = operation(
        save_title, form=Rename, allowed=lambda obj, user: obj.owner == user.pk
    )

    def can_close(self, request, obj):
        return request.user.pk == obj.owner

    @operation
    def close(self, request, obj):
        return request.user.pk

    @operation
    def hidden(self, request, obj):
        raise AssertionError

    def can_edit(self, request, obj):
        return True

    @operation(form=Rename, version=2)
    def edit(self, request, obj, *, title):
        if title == "stale":
            raise Stale
        return request.workspace, title


class SimpleTests(TestCase):
    def setUp(self):
        self.registry = Registry()
        self.registry.register(Ticket)(Tickets)
        self.obj = Ticket.objects.create(
            queue=Queue.objects.create(name="queue"),
            team="north",
            owner="amy",
            title="old",
        )
        self.request = RequestFactory().post("/")
        self.request.workspace = "north"
        self.request.user = SimpleNamespace(
            pk="amy", is_authenticated=True, is_active=True
        )

    def test_batch(self):
        ids = [self.obj.pk, self.obj.pk, 99999]
        expected = self.registry.available_operations(self.request, self.obj)
        with self.assertNumQueries(1):
            actual = self.registry.operations_for(self.request, Ticket, ids)
        self.assertEqual(actual, {self.obj.pk: expected})
        self.assertIs(self.registry.operation_form(Ticket, "edit", version=2), Rename)
        self.request.workspace = "south"
        self.assertEqual(self.registry.operations_for(self.request, Ticket, ids), {})
        self.request.user.is_active = False
        with self.assertNumQueries(0):
            self.assertEqual(
                self.registry.operations_for(self.request, Ticket, ids), {}
            )

    def run_action(self, action="close", revision=1, **kwargs):
        return self.registry.execute(
            self.request, Ticket, self.obj.pk, action, revision=revision, **kwargs
        )

    def test_declarations_and_recheck(self):
        ops = self.registry.available_operations(self.request, self.obj)
        self.assertEqual({op["key"] for op in ops}, {"rename", "close", "edit"})
        self.assertEqual(self.run_action().result, "amy")
        self.assertEqual(self.run_action("hidden").status, Status.FORBIDDEN)
        self.assertEqual(
            self.run_action("rename", data={"title": " new "}).result, "new"
        )
        self.assertEqual(self.run_action().status, Status.CONFLICT)
        self.assertEqual(self.run_action(revision=None).status, Status.CONFLICT)
        self.obj.refresh_from_db()
        self.assertEqual(self.obj.title, "new")
        self.request.user.pk = "ben"
        self.assertEqual(self.run_action(revision=2).status, Status.FORBIDDEN)
        self.assertEqual(self.run_action("rename", revision=2).status, Status.FORBIDDEN)
        self.request.workspace = "south"
        self.assertIsNone(self.registry.available_operations(self.request, self.obj))
        self.assertEqual(self.run_action().status, Status.UNAVAILABLE)

    def test_forms_version_conflict(self):
        self.assertEqual(self.run_action("edit").status, Status.UNSUPPORTED_VERSION)
        self.assertEqual(
            self.run_action("edit", version=2, data={"title": "ok", "extra": 0}).status,
            Status.INVALID,
        )
        self.assertEqual(
            self.run_action("edit", version=2, data={"title": "stale"}).status,
            Status.CONFLICT,
        )
        self.assertEqual(
            self.run_action("edit", version=2, data={"title": " valid "}).result,
            ("north", "valid"),
        )

    def test_denies_anonymous_and_inactive(self):
        for attr in ("is_active", "is_authenticated"):
            setattr(self.request.user, attr, False)
            with self.assertNumQueries(0):
                self.assertIsNone(
                    self.registry.available_operations(self.request, self.obj)
                )
                self.assertEqual(self.run_action().status, Status.FORBIDDEN)
            setattr(self.request.user, attr, True)

    def test_registration(self):
        with self.assertRaises(ImproperlyConfigured):
            self.registry.register(Ticket)(Tickets)
        with self.assertRaises(ImproperlyConfigured):
            Registry().register(Ticket)(Resource)
        self.assertFalse(hasattr(save_title, "operation"))

    def test_documented_example(self):
        from pathlib import Path
        from unittest.mock import patch

        def close_ticket(ticket, user, workspace):
            updated = Ticket.objects.filter(
                pk=ticket.pk,
                team=workspace,
                owner=user.pk,
                state="open",
                revision=ticket.revision,
            ).update(state="closed", revision=ticket.revision + 1)
            self.assertEqual(updated, 1)

        doc = Path(__file__).resolve().parents[1] / "README.md"
        source = doc.read_text().split("```python\n")[1].split("```")[0]
        registry = Registry()
        with patch.multiple(
            "engineroom",
            register=registry.register,
            execute=registry.execute,
            available_operations=registry.available_operations,
        ):
            exec(
                compile(source, str(doc), "exec"),
                {
                    "Ticket": Ticket,
                    "ticket": self.obj,
                    "request": self.request,
                    "close_ticket": close_ticket,
                },
            )
