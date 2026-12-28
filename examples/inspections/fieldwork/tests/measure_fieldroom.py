"""
Prints what docs/milestone-4.md says about queries, checks and their order, for the adapter and for
the control in plain Django. It isn't collected with the tests, since it checks nothing::

    python manage.py test fieldwork.tests.measure_fieldroom --settings config.fieldwork_settings
"""

import timeit
import uuid
from collections import Counter
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

import django
from django.db import connection
from django.http import QueryDict
from django.test import TestCase
from workorders import operations, policies
from workorders.forms import InspectionInput
from workorders.models import Asset, Inspection, WorkOrder
from workorders.operations import technician
from workorders.tests.measure_queries import categorize

from .. import adapter, fieldroom, site
from ..fieldroom import MyJobs
from . import direct
from .base import FieldCase, command, inspect_path, serving
from .direct import DirectJobs


class Trace(ExitStack):
    """What happens, in its order. Everything goes on as always."""

    def __enter__(self):
        super().__enter__()
        self.events = []

        def query(execute, sql, params, many, context):
            # A snapshot numbers its rows in a subquery, which categorize() can't read.
            kind = "select snapshot" if "ROW_NUMBER" in sql else categorize(sql)
            if kind != "savepoint":
                self.events.append(kind)
            return execute(sql, params, many, context)

        self.enter_context(connection.execute_wrapper(query))
        self.watch(InspectionInput, "clean", "FORM CHECKED")
        self.watch(Inspection, "full_clean", "MODEL CHECKED")
        self.watch(operations, "record_inspection", "SERVICE")
        self.watch(direct, "record_inspection", "SERVICE")
        self.watch(type(technician), "execute", "EXECUTE")
        return self

    def watch(self, owner, name, event):
        function = getattr(owner, name)

        def watched(*args, **kwargs):
            self.events.append(event)
            return function(*args, **kwargs)

        self.enter_context(mock.patch.object(owner, name, watched))


def count_lines(module):
    lines = Path(module.__file__).read_text().splitlines()
    return sum(1 for line in lines if line.strip() and not line.strip().startswith("#"))


class Measurements(FieldCase, TestCase):
    def measure(self, name, call, order=False):
        with Trace() as trace:
            status, _ = call()
        events = trace.events
        queries = [event for event in events if event.islower()]
        checks = Counter(event for event in events if not event.islower())
        print(f"  {name}: {status}, {len(queries)} queries, {dict(checks)}")
        if order:
            print("     ", " > ".join(events))

    def test_all(self):
        version = ".".join(map(str, connection.get_database_version()))
        print(f"\n{connection.vendor} {version}, Django {django.__version__}")
        self.token(self.technician)
        for resource in [MyJobs, DirectJobs]:
            print(resource.__name__)
            with serving(resource):
                self.measure_reading()
                self.measure_writing()
        ctx = self.context(self.technician)
        with Trace() as trace:
            technician.list(ctx, page_size=50)
        print("The exposure's own list of 50:", trace.events)
        for module in [site, adapter, fieldroom, direct, policies]:
            print(f"{Path(module.__file__).name}: {count_lines(module)} lines")
        data = QueryDict("result=repair&notes=Replace+the+belt")
        best = min(
            timeit.repeat(
                lambda: InspectionInput(data).is_valid(), number=500, repeat=5
            )
        )
        print(f"Making and checking a form: {best / 500 * 1e6:.0f} microseconds")

    def measure_reading(self):
        for number in [0, 1, 50]:
            WorkOrder.objects.filter(assigned_to=self.technician).delete()
            assets = Asset.objects.bulk_create(
                Asset(workspace=self.north, label=f"Lift {n}") for n in range(number)
            )
            WorkOrder.objects.bulk_create(
                WorkOrder(
                    workspace=self.north,
                    asset=asset,
                    due_at=self.order.due_at,
                    assigned_to=self.technician,
                )
                for asset in assets
            )
            for path in ["v1/manifest", "v1/resources/jobs"]:
                self.measure(
                    f"{number} jobs, {path}",
                    lambda path=path: self.ask(self.technician, "GET", path),
                )

    def measure_writing(self):
        order = self.work_order("Lift", self.technician)
        command_id = str(uuid.uuid4())
        for name, body in [
            ("a mistake", command(command_id, answers={"result": "repair"})),
            ("stale", command(command_id, base_revision="9")),
            ("saved", command(command_id)),
            ("the same again", command(command_id)),
        ]:
            self.measure(
                name,
                lambda body=body: self.ask(
                    self.technician, "POST", inspect_path(order), body
                ),
                order=name == "saved",
            )
