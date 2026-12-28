"""Mistakes in a declaration are found when the project starts."""

from django import forms
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from engineroom import Engine, ModelResource, operation

from .models import Ticket
from .tickets import Tickets, build, may_close


def handler(self, ctx, record, values):
    pass


class RegisterTests(SimpleTestCase):
    def refuse(self, message, **attributes):
        resource = type("Changed", (Tickets,), attributes)
        with self.assertRaisesMessage(ImproperlyConfigured, message):
            Engine().register(resource)

    def test_two_resources_with_one_key(self):
        engine = Engine()
        engine.register(Tickets)
        with self.assertRaisesMessage(ImproperlyConfigured, "'tickets'"):
            engine.register(Tickets)

    def test_engines_share_nothing(self):
        Engine().register(Tickets)
        Engine().register(Tickets)

    def test_no_key(self):
        self.refuse("key", key="")

    def test_no_model(self):
        self.refuse("model", model=None)

    def test_no_scope(self):
        class Unscoped(ModelResource):
            key = "tickets"
            model = Ticket
            fields = ("id",)

        with self.assertRaisesMessage(ImproperlyConfigured, "scope"):
            Engine().register(Unscoped)

    def test_a_field_that_does_not_exist(self):
        self.refuse("'colour'", fields=("id", "colour"))

    def test_a_relation_or_a_method_is_not_a_value(self):
        self.refuse("'queue'", fields=("queue",))
        self.refuse("'shout'", fields=("shout",))

    def test_the_id_of_a_relation_is_a_value(self):
        Engine().register(type("Changed", (Tickets,), {"fields": ("queue_id",)}))

    def test_fields_that_lost_their_comma(self):
        self.refuse("tuple", fields=("id"))

    def test_a_revision_field_that_does_not_exist(self):
        self.refuse("'edition'", revision_field="edition")

    def test_two_operations_with_one_key_and_version(self):
        again = operation(key="close", version=1, allowed=may_close)(handler)
        self.refuse("'close' version 1", again=again)

    def test_an_input_that_cannot_be_described(self):
        # DecimalField is an IntegerField to Python, and would pass for one.
        class Input(forms.Form):
            price = forms.DecimalField()

        pay = operation(key="pay", version=1, form=Input, allowed=may_close)(handler)
        self.refuse("'price'", pay=pay)


class ExposeTests(SimpleTestCase):
    def refuse(self, message, **options):
        with self.assertRaisesMessage(ImproperlyConfigured, message):
            build(**options)

    def test_a_resource_that_is_not_registered(self):
        self.refuse("'invoices'", resource="invoices")

    def test_a_field_outside_the_resource(self):
        self.refuse("'team'", fields=("id", "team"))

    def test_an_operation_that_is_not_registered(self):
        self.refuse("'reopen'", operations=("reopen",))

    def test_operations_that_lost_their_comma(self):
        self.refuse("tuple", operations=("close"))

    def test_a_filter_on_a_field_that_is_not_exposed(self):
        # It would tell which records have which secret.
        self.refuse("'secret'", filters=("secret",))

    def test_a_filter_on_a_property(self):
        self.refuse("'queue_name'", filters=("queue_name",))

    def test_two_exposures_with_one_name(self):
        engine = Engine()
        engine.register(Tickets)
        options = {"resource": "tickets", "actors": ("person",), "fields": ("id",)}
        engine.expose(name="desk", **options)
        with self.assertRaisesMessage(ImproperlyConfigured, "'desk'"):
            engine.expose(name="desk", **options)

    def test_actors_that_lost_their_comma(self):
        self.refuse("tuple", actors=("person"))

    def test_nobody(self):
        self.refuse("actors", actors=())
