"""
Prints how many queries each scenario of docs/milestone-1b.md takes, and of what kind. It isn't
collected with the tests, since it checks nothing. "savepoint" is a statement for a transaction
in the one of the test, which would be BEGIN or COMMIT without it::

    python manage.py test workorders.tests.measure_queries
"""

import re
from collections import Counter
from unittest import mock

import django
from django.db import connection
from django.test.utils import CaptureQueriesContext

from ..access import change_assets
from ..models import Asset
from ..operations import partner_requests
from ..submissions import submit_inspection
from . import plain_partner
from .test_partner_api import PartnerTests

SAVEPOINT = re.compile(r"(RELEASE )?SAVEPOINT|ROLLBACK TO")
NESTED = re.compile(r"\([^()]*\)")
TABLE = re.compile(r'(?:FROM|INTO|UPDATE) "(?:workorders_)?(\w+)"')


def categorize(sql):
    """Such as "lock grant": what's done, and with which table. Subqueries don't count."""
    if SAVEPOINT.match(sql):
        return "savepoint"
    verb = (
        "lock" if "FOR NO KEY UPDATE" in sql or "FOR UPDATE" in sql else sql.split()[0]
    )
    while NESTED.search(sql):
        sql = NESTED.sub("", sql)
    return f"{verb.lower()} {TABLE.search(sql)[1]}"


class Measurements(PartnerTests):
    def setUp(self):
        super().setUp()
        press = Asset.objects.create(workspace=self.north, label="Press")
        change_assets(self.acme.contract_set.get(), [self.boiler, press])

    def measure(self, name, call):
        with CaptureQueriesContext(connection) as queries:
            call()
        kinds = Counter(categorize(query["sql"]) for query in queries)
        shown = ", ".join(f"{number} {kind}" for kind, number in sorted(kinds.items()))
        print(f"{name}: {len(queries)} ({shown})")

    def assets(self, number):
        more = [Asset(workspace=self.north, label=str(n)) for n in range(number - 1)]
        assets = [self.boiler, *Asset.objects.bulk_create(more)]
        change_assets(self.acme.contract_set.get(), assets)
        change_assets(self.given, assets)

    def test_all(self):
        version = ".".join(map(str, connection.get_database_version()))
        print(f"\n{connection.vendor} {version}, Django {django.__version__}")
        for name in ["first", "repeat"]:
            self.measure(f"Engineroom write, {name}", self.write)
        with mock.patch(
            "workorders.partner_api.partner_requests", plain_partner.partner_requests
        ):
            for name in ["first", "repeat"]:
                self.measure(
                    f"Plain Django write, {name}", lambda: self.write(command_id="c-2")
                )
        job = self.work_order("Pump", self.technician)
        for name in ["first", "repeat"]:
            self.measure(
                f"Inspection from the field, {name}",
                lambda: submit_inspection(
                    context=self.command(self.technician, "inspect", "cmd-1"),
                    work_order_id=job.pk,
                    expected_revision=1,
                    data={"result": "pass"},
                ),
            )
        ctx = self.command(self.acme, grant=self.given)
        for number in [1, 10, 50]:
            self.assets(number)
            url = f"/partner/v1/assets/?page_size={number}"
            self.measure(f"Direct list of {number}", lambda url=url: self.read(url))
            self.measure(
                f"Delegated list of {number}",
                lambda: list(partner_requests.list(ctx, page_size=50)),
            )
