"""From the database of the milestone before, with something in it."""

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from ..models import (
    Asset,
    Contract,
    Inspection,
    InspectionReceipt,
    MaintenanceRequest,
    WorkOrder,
    Workspace,
)
from ..submissions import submit_inspection
from .base import NOON, People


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

    def test_an_inspection_that_was_there_has_no_receipt(self):
        self.addCleanup(call_command, "migrate", "workorders", verbosity=0)
        before = [("workorders", "0004_asset_tag")]
        executor = MigrationExecutor(connection)
        executor.migrate(before)
        old = executor.loader.project_state(before).apps

        def create(model, /, **values):
            return old.get_model("workorders", model).objects.create(**values)

        user = get_user_model().objects.create_user("tess")
        north = create("Workspace", name="North", slug="north")
        create("Membership", workspace=north, user_id=user.pk, role="technician")
        job = create(
            "WorkOrder",
            workspace=north,
            asset=create("Asset", workspace=north, label="Lift"),
            due_at=NOON,
            assigned_to_id=user.pk,
            assignment_number=1,
            status="awaiting_review",
            revision=2,
        )
        values = {"assignment_number": 1, "result": "pass", "inspected_by_id": user.pk}
        create("Inspection", work_order=job, **values)

        call_command("migrate", "workorders", verbosity=0)

        def send(command_id, revision):
            return submit_inspection(
                context=People().command(
                    user, "inspect", command_id, workspace=Workspace.objects.get()
                ),
                work_order_id=job.pk,
                expected_revision=revision,
                data={"result": "pass"},
            )

        self.assertEqual(InspectionReceipt.objects.count(), 0)
        # Nobody knows what this one was, so it's as stale as any other.
        self.assertEqual(send("cmd-1", 1)["code"], "conflict")
        WorkOrder.objects.update(status="open", assignment_number=2, revision=3)
        self.assertEqual(send("cmd-2", 3)["status"], "accepted")
        # And back, which loses the receipts and nothing else.
        call_command("migrate", "workorders", "0004", verbosity=0)
        self.assertEqual(Inspection.objects.count(), 2)
