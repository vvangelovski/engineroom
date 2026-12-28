"""
The examples in ``explorer/examples`` are what the server really answers. After a change that's
on purpose, this writes them again::

    WRITE_EXAMPLES=1 python manage.py test explorer.tests.test_examples
"""

import json
import os
from pathlib import Path

from django.test import TestCase
from workorders.models import Inspection, MaintenanceRequest, Receipt, WorkOrder

from ..catalog import CATALOG
from .base import ExplorerCase
from .definitions import third_result, visits

FOLDER = Path(__file__).resolve().parent.parent / "examples"


class ExampleTests(ExplorerCase, TestCase):
    maxDiff = None

    def setUp(self):
        super().setUp()
        # The numbers of rows are different every time, on PostgreSQL.
        self.job = self.work_order("Lift", self.technician, id=9001)
        self.answers = {}

    def example(self, name, about, host, action, **values):
        message = {"format": 1, "action": action, **values}
        if action == "execute":
            message = {
                **message,
                "resource": "jobs",
                "id": "9001",
                "operation": "inspect",
                "version": 1,
                "revision": "1",
                "command_id": name,
                **values,
            }
        answer = json.loads(host.handle(json.dumps(message)))
        for line in answer.get("result", []):
            if line["label"] in ("Inspection", "Request"):
                self.assertTrue(line["value"].isdecimal())
                line["value"] = "1"
            if line["label"] == "Received":
                line["value"] = "2026-12-28T12:00:00+00:00"
        self.answers[name] = {"about": about, "message": message, "answer": answer}

    def make(self):
        field = self.host(self.technician)
        empty = self.host(self.other_technician)
        self.example("discover", "What a technician can find", field, "discover")
        self.example(
            "discover-nothing",
            "Someone who works elsewhere",
            self.host(self.outsider),
            "discover",
        )
        self.example(
            "list-empty",
            "A technician without jobs",
            empty,
            "list",
            resource="jobs",
            page=1,
        )
        self.example("list", "With one job", field, "list", resource="jobs", page=1)
        self.example(
            "get", "A choice and a text", field, "get", resource="jobs", id="9001"
        )
        with third_result() as catalog:
            self.example(
                "get-third-choice",
                "The same operation and version, after a choice was added on the server",
                self.host(self.technician, catalog=catalog),
                "get",
                resource="jobs",
                id="9001",
            )
        self.example(
            "get-every-type",
            "Every type of input. The second operation is only in the tests",
            self.host(self.technician, catalog=visits([])),
            "get",
            resource="jobs",
            id="9001",
        )
        self.example(
            "execute-invalid",
            "A repair without notes",
            field,
            "execute",
            answers={"result": "repair", "notes": ""},
        )
        good = {"result": "repair", "notes": "New belt"}
        self.example(
            "execute-stale",
            "The job has changed since",
            field,
            "execute",
            revision="0",
            answers=good,
        )
        self.example(
            "execute-unavailable",
            "Someone else's job, or one that isn't there",
            empty,
            "execute",
            answers=good,
        )
        self.example(
            "execute-unsupported-version",
            "A version that the server doesn't have",
            field,
            "execute",
            version=7,
            answers=good,
        )
        self.example("execute", "Saved", field, "execute", answers=good)
        self.make_service()

    def make_service(self):
        """Another resource: an asset has no revision."""
        asset = type(self.job.asset).objects.create(
            id=9002, workspace=self.north, label="Pump"
        )
        acme = self.client_of(asset)
        host = self.host(acme, grant=self.grant(acme, self.supervisor, asset))
        self.example(
            "service-get",
            "One text, and no revision",
            host,
            "get",
            resource="service",
            id="9002",
        )
        self.example(
            "service-execute",
            "Saved, with a receipt for this command_id",
            host,
            "execute",
            resource="service",
            id="9002",
            operation="request_service",
            revision=None,
            answers={"summary": "It leaks"},
        )

    def test_they_are_what_the_server_answers(self):
        self.make()
        self.assertEqual(WorkOrder.objects.get(pk=9001).revision, 2)
        self.assertEqual(Inspection.objects.count(), 1)
        self.assertEqual(MaintenanceRequest.objects.count(), 1)
        self.assertEqual(Receipt.objects.count(), 1)
        if os.environ.get("WRITE_EXAMPLES"):
            FOLDER.mkdir(exist_ok=True)
            for name, example in self.answers.items():
                text = json.dumps(example, indent=2, ensure_ascii=False)
                (FOLDER / f"{name}.json").write_text(f"{text}\n")
        found = {path.stem: json.loads(path.read_text()) for path in FOLDER.iterdir()}
        self.assertEqual(found, self.answers)

    def test_every_entry_of_the_catalog_has_one(self):
        self.make()
        used = {e["message"].get("resource") for e in self.answers.values()}
        self.assertLessEqual({entry.key for entry in CATALOG}, used)
