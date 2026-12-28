"""
Prints what each interface does for one inspection, as in docs/milestone-2.md: how often a form
is made and checked, by whom, and with how many queries. It isn't collected with the tests,
since it checks nothing::

    python manage.py test rooms.tests.measure_forms --settings config.rooms_settings
"""

import timeit
from collections import Counter
from contextlib import ExitStack
from unittest import mock

import django
from django.db import connection
from django.http import QueryDict
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from workorders import operations
from workorders.forms import InspectionInput
from workorders.models import Inspection
from workorders.tests.measure_queries import categorize

from ..forms import InspectionForm
from .base import Rooms


class Counting(ExitStack):
    """Counts calls while they go on as always."""

    def __enter__(self):
        super().__enter__()
        self.counts = counts = Counter()

        def count(owner, name, describe):
            function = getattr(owner, name)

            def counted(*args, **kwargs):
                counts[describe(*args, **kwargs)] += 1
                return function(*args, **kwargs)

            self.enter_context(mock.patch.object(owner, name, counted))

        def whose(form):
            return "Frontroom's" if isinstance(form, InspectionForm) else "plain"

        def made(form, *args, **kwargs):
            bound = "bound" if args and args[0] is not None else "unbound"
            return f"made {whose(form)} {bound}"

        count(InspectionInput, "__init__", made)
        count(InspectionInput, "clean", lambda form: f"clean() of {whose(form)}")
        count(Inspection, "full_clean", lambda *_, **__: "full_clean() of the model")
        count(operations, "record_inspection", lambda **_: "service")
        return self


class Measurements(Rooms, TestCase):
    def setUp(self):
        self.create_site()

    def measure(self, name, call):
        with Counting() as counting, CaptureQueriesContext(connection) as queries:
            response = call()
        kinds = Counter(categorize(query["sql"]) for query in queries)
        saving = kinds.pop("savepoint", 0)
        print(f"\n{name}: {response.status_code}, {len(queries) - saving} queries")
        for found in [counting.counts, kinds]:
            print("   ", ", ".join(f"{n} {kind}" for kind, n in sorted(found.items())))

    def openers(self):
        """{interface: (user, what opens the form, the prefix of its answers)}"""
        return {
            "Engineroom, staff": (self.supervisor, self.open_after, ""),
            "Backroom": (self.supervisor, self.open_backroom, ""),
            "Frontroom": (self.contractor, self.open_page, "answer-"),
        }

    def open_after(self, browser, order):
        form = {"revision": "1", "result": "pass", "notes": ""}
        return f"/after/staff/north/{order.pk}/", form

    def test_all(self):
        version = ".".join(map(str, connection.get_database_version()))
        print(f"\n{connection.vendor} {version}, Django {django.__version__}")
        for name, (user, open_form, prefix) in self.openers().items():
            browser = self.browser(user)
            order = self.work_order("Lift", self.contractor)
            url, form = open_form(browser, order)
            self.measure(f"{name}, opened", lambda b=browser, u=url: b.get(u))
            wrong = {**form, f"{prefix}result": "repair"}
            for what, data in [("a mistake", wrong), ("saved", form)]:
                self.measure(
                    f"{name}, {what}", lambda b=browser, u=url, d=data: b.post(u, d)
                )
        self.measure_time()

    def measure_time(self):
        data = QueryDict("result=repair&notes=Replace+the+belt")
        best = min(
            timeit.repeat(
                lambda: InspectionInput(data).is_valid(), number=500, repeat=5
            )
        )
        print(f"\nMaking and checking a form: {best / 500 * 1e6:.0f} microseconds")
