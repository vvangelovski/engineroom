import json
import uuid
from datetime import UTC
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from engineroom import CallContext

from ...devices import read_time, receive
from ...identities import user_ref
from ...maintenance import resolve_request
from ...models import Device, MaintenanceRequest, Receipt

ISSUER = "print-farm"


def moment(value):
    parsed = read_time(value)
    if parsed is None:
        raise ValueError
    return parsed


class Command(BaseCommand):
    help = (
        "Printers that report what's wrong with them, without any printers. Every call is a "
        "process of its own, and nothing is kept between them except in the database."
    )

    def add_arguments(self, parser):
        actions = parser.add_subparsers(dest="action", required=True)
        # What a broker would know about the connection, and the message can't change.
        connection = {"required": True, "help": "The device, such as controller-a"}
        at = {"type": moment, "help": "Instead of now, such as 2026-12-28T10:00:00Z"}

        send = actions.add_parser("send", help="Send the message in a file")
        send.add_argument("file", type=Path)
        send.add_argument("--connection", **connection)
        send.add_argument("--at", **at)
        send.add_argument(
            "--drop-ack",
            action="store_true",
            help="Save it, and stop before the answer",
        )

        resolve = actions.add_parser("resolve", help="Say that a fault was fixed")
        resolve.add_argument("request", type=int)
        resolve.add_argument("--resolution", required=True)
        resolve.add_argument("--username", default="supervisor")
        resolve.add_argument("--at", **at)

        revoke = actions.add_parser("revoke", help="Take a device off its printer")
        revoke.add_argument("--connection", **connection)

        actions.add_parser("status", help="What there is in the database")

    def handle(self, *, action, **options):
        getattr(self, action)(**options)

    def send(self, *, file, connection, at, drop_ack, **options):
        answer = receive(
            file.read_bytes(),
            issuer=ISSUER,
            key=connection,
            received_at=at or timezone.now(),
        )
        if drop_ack:
            raise CommandError("The connection was lost before the answer.")
        self.stdout.write(json.dumps(answer))

    def resolve(self, *, request, resolution, username, at, **options):
        request = MaintenanceRequest.objects.get(pk=request)
        ctx = CallContext(
            actor=user_ref(get_user_model().objects.get(username=username)),
            workspace=request.asset.workspace.slug,
            correlation_id=str(uuid.uuid4()),
        )
        resolve_request(
            context=ctx, request=request, resolution=resolution, resolved_at=at
        )
        self.stdout.write(f"Request {request.pk} is resolved.")

    def revoke(self, *, connection, **options):
        found = Device.objects.filter(issuer=ISSUER, key=connection).update(asset=None)
        if not found:
            raise CommandError("There's no such device.")
        self.stdout.write(f"{connection} is on nothing now.")

    def status(self, **options):
        requests = MaintenanceRequest.objects.select_related("asset").order_by("pk")
        for request in requests:
            when = request.resolved_at
            state = f"resolved {when.astimezone(UTC):%H:%M}" if when else "open"
            self.stdout.write(f"request {request.pk}: {request}, {state}")
        for receipt in Receipt.objects.order_by("pk"):
            seen = receipt.observed_at
            seen = f", seen {seen.astimezone(UTC):%H:%M}" if seen else ""
            self.stdout.write(
                f"  {receipt.command_id}{seen}: {receipt.effect}, "
                f"request {receipt.request_id}"
            )
