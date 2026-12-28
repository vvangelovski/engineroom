"""From the database of the milestone before, with something in it."""

from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from ..models import Asset, Contract, MaintenanceRequest


class UpgradeTests(TransactionTestCase):
    def test_requests_and_contracts_that_were_there(self):
        self.addCleanup(call_command, "migrate", "workorders", verbosity=0)
        executor = MigrationExecutor(connection)
        executor.migrate([("workorders", "0001_initial")])
        old = executor.loader.project_state([("workorders", "0001_initial")]).apps

        def create(model, /, **values):
            return old.get_model("workorders", model).objects.create(**values)

        north = create("Workspace", name="North", slug="north")
        client = create("ApiClient", name="Acme", issuer="partners", key="acme")
        create("Contract", client=client, workspace=north)
        # Twice the same fault, and two assets without a tag: both were fine then.
        for label in ["Boiler", "Lift"]:
            asset = create("Asset", workspace=north, label=label)
            for _ in range(2):
                create(
                    "MaintenanceRequest",
                    asset=asset,
                    reason="jam",
                    requested_by={"kind": "device", "issuer": "x", "key": "y"},
                    correlation_id="1",
                )

        call_command("migrate", "workorders", verbosity=0)

        self.assertTrue(Contract.objects.get().is_active)
        self.assertEqual(set(Asset.objects.values_list("tag", flat=True)), {""})
        requests = MaintenanceRequest.objects.all()
        self.assertEqual(
            [(r.reason, r.fault_code, r.resolved_at) for r in requests],
            [("jam", "", None)] * 4,
        )
