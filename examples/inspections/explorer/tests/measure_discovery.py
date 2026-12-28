"""
Prints the queries and the size of each answer for docs/milestone-3.md. It isn't collected with
the tests, since it checks nothing::

    python manage.py test explorer.tests.measure_discovery
"""

import json
from collections import Counter

import django
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from workorders.models import Asset, WorkOrder
from workorders.operations import technician
from workorders.tests.measure_queries import categorize

from .base import ExplorerCase


class Measurements(ExplorerCase, TestCase):
    def measure(self, name, call):
        with CaptureQueriesContext(connection) as queries:
            answer = call()
        kinds = Counter(categorize(query["sql"]) for query in queries)
        saved = kinds.pop("savepoint", 0)
        shown = ", ".join(f"{number} {kind}" for kind, number in sorted(kinds.items()))
        size = found = ""
        if isinstance(answer, dict):
            size = f", {len(json.dumps(answer).encode())} bytes"
            if "records" in answer:
                found = f", {len(answer['records'])} records of page {answer['page']}/{answer['pages']}"
        print(f"{name}: {len(queries) - saved} ({shown}){size}{found}")

    def test_all(self):
        version = ".".join(map(str, connection.get_database_version()))
        print(f"\n{connection.vendor} {version}, Django {django.__version__}")
        host = self.host(self.technician)
        ctx = self.context(self.technician)
        assets = Asset.objects.bulk_create(
            Asset(workspace=self.north, label=f"Lift {n:02}") for n in range(50)
        )
        for number in [0, 1, 10, 50]:
            WorkOrder.objects.filter(assigned_to=self.technician).delete()
            WorkOrder.objects.bulk_create(
                WorkOrder(
                    workspace=self.north,
                    asset=asset,
                    due_at=self.order.due_at,
                    assigned_to=self.technician,
                )
                for asset in assets[:number]
            )
            print(f"With {number}")
            self.measure("  discover", lambda: self.ask(host, "discover"))
            for size in [50, None]:
                values = {"page_size": size} if size else {}
                self.measure(
                    f"  list, page_size {size or 'left out'}",
                    lambda values=values: self.ask(
                        host, "list", resource="jobs", page=1, **values
                    ),
                )
            self.measure(
                "  the exposure's list",
                lambda: list(technician.list(ctx, page_size=50)),
            )
            self.measure("  describe()", lambda: str(technician.describe(ctx)))
        job = WorkOrder.objects.filter(assigned_to=self.technician).first()
        self.measure(
            "get", lambda: self.ask(host, "get", resource="jobs", id=str(job.pk))
        )
        self.measure("the exposure's get", lambda: str(technician.get(ctx, job.pk)))
        wrong = {"result": "repair", "notes": ""}
        self.measure(
            "execute, a mistake", lambda: self.execute(host, job.pk, answers=wrong)
        )
        self.measure("execute, stale", lambda: self.execute(host, job.pk, revision="9"))
        self.measure("execute", lambda: self.execute(host, job.pk))
        other = WorkOrder.objects.filter(assigned_to=self.technician, status="open")[0]
        self.measure(
            "the exposure's execute",
            lambda: str(
                technician.execute(
                    ctx,
                    other.pk,
                    operation="inspect",
                    version=1,
                    expected_revision=1,
                    data={"result": "pass"},
                    include_record=False,
                ).status
            ),
        )
