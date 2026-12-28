import uuid
from datetime import UTC, datetime, timedelta

from django.contrib.auth import get_user_model
from django.utils import timezone

from engineroom import ActorRef, CallContext

from ..commands import Command, CommandContext
from ..identities import registered_ref, user_ref
from ..models import (
    ApiClient,
    Asset,
    Contract,
    Device,
    Grant,
    Membership,
    WorkOrder,
    Workspace,
)

SENTINEL = "private-7f3a"
NOON = datetime(2026, 12, 28, 12, tzinfo=UTC)


class Leaky:
    """Works as what it's made of, and shows a secret wherever it's written as a whole."""

    def __init__(self, inner):
        self.inner = inner

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def __str__(self):
        return SENTINEL

    __repr__ = __str__


def leaking(service):
    """The service, with everything that it returns made leaky."""
    return lambda **options: Leaky(service(**options))


class People:
    """Two workspaces. ``self.order`` is assigned to the contractor Cora."""

    def create_people(self):
        self.north = Workspace.objects.create(name="North", slug="north")
        self.south = Workspace.objects.create(name="South", slug="south")
        Role = Membership.Role
        self.dispatcher = self.person("dana", self.north, Role.DISPATCHER)
        self.supervisor = self.person("sam", self.north, Role.SUPERVISOR)
        self.technician = self.person("tess", self.north, Role.TECHNICIAN)
        self.other_technician = self.person("tom", self.north, Role.TECHNICIAN)
        self.contractor = self.person("cora", self.north, Role.CONTRACTOR)
        self.outsider = self.person("olga", self.south, Role.SUPERVISOR)
        self.order = self.work_order("Boiler", self.contractor)

    def person(self, name, workspace, role):
        user = get_user_model().objects.create_user(name)
        Membership.objects.create(user=user, workspace=workspace, role=role)
        return user

    def work_order(self, label, assigned_to=None, workspace=None, **values):
        workspace = workspace or self.north
        return WorkOrder.objects.create(
            workspace=workspace,
            asset=Asset.objects.create(workspace=workspace, label=label),
            due_at=datetime(2027, 1, 5, 9, tzinfo=UTC),
            assigned_to=assigned_to,
            assignment_number=1 if assigned_to else 0,
            **values,
        )

    # Those that aren't people

    def client_of(self, *assets, key="acme", issuer="partners", workspace=None):
        client, _ = ApiClient.objects.get_or_create(
            issuer=issuer, key=key, defaults={"name": key}
        )
        contract = Contract.objects.create(
            client=client, workspace=workspace or self.north
        )
        contract.assets.set(assets)
        return client

    def device_on(self, asset, key, issuer="workshop"):
        return Device.objects.create(issuer=issuer, key=key, asset=asset)

    def grant(self, client, user, *assets, operations=("request_service",), days=1):
        grant = Grant.objects.create(
            client=client,
            user=user,
            workspace=self.north,
            operations=list(operations),
            expires_at=timezone.now() + timedelta(days=days),
        )
        grant.assets.set(assets)
        return grant

    def context(self, actor, workspace=None, grant=None, **options):
        """What an adapter would make once it knows who's calling."""
        if grant:
            options.setdefault("on_behalf_of", user_ref(grant.user))
            options["grant_id"] = str(grant.key)
        return CallContext(
            actor=self.ref(actor),
            workspace=(workspace or self.north).slug,
            **{"correlation_id": "call-1", **options},
        )

    def command(self, actor, operation="request_service", command_id=None, **options):
        """The same, for something that leaves a receipt."""
        ctx = self.context(actor, **options)
        command = Command(
            id=command_id or str(uuid.uuid4()),
            operation=operation,
            version=1,
            received_at=NOON,
            observed_at=NOON,
        )
        return CommandContext.of(ctx, command)

    def submit(self, exposure, ctx, record_id, data):
        """As the adapters for partners and devices do it. The result is the receipt."""
        return exposure.execute(
            ctx,
            record_id,
            operation=ctx.command.operation,
            version=ctx.command.version,
            data=data,
            include_record=False,
        )

    def ref(self, actor):
        if isinstance(actor, ActorRef):
            return actor
        if isinstance(actor, ApiClient):
            return registered_ref("api_client", actor)
        if isinstance(actor, Device):
            return registered_ref("device", actor)
        return user_ref(actor)
