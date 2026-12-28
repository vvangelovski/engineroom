import json

from workorders.identities import user_ref
from workorders.services import assign
from workorders.tests.base import People

from ..catalog import CATALOG
from ..host import Caller, Host


class ExplorerCase(People):
    """People, and what a client gets when it speaks for one of them."""

    def setUp(self):
        self.create_people()

    def host(self, actor, *, workspace=None, grant=None, catalog=CATALOG):
        return Host(
            Caller(
                actor=self.ref(actor),
                workspace=(workspace or self.north).slug,
                on_behalf_of=user_ref(grant.user) if grant else None,
                grant_id=str(grant.key) if grant else None,
            ),
            catalog,
        )

    def ask(self, host, action, **values):
        """One message and its answer, both as JSON."""
        message = {"format": 1, "action": action, **values}
        return json.loads(host.handle(json.dumps(message)))

    def execute(self, host, record_id, **changes):
        """What a client sends to inspect a job, with changes."""
        return self.ask(
            host,
            "execute",
            **{
                "resource": "jobs",
                "id": str(record_id),
                "operation": "inspect",
                "version": 1,
                "revision": "1",
                "command_id": "c-1",
                "answers": {"result": "pass", "notes": ""},
                **changes,
            },
        )

    def give(self, order, user):
        """What a supervisor does."""
        order.refresh_from_db()
        return assign(
            context=self.context(self.supervisor),
            work_order=order,
            expected_revision=order.revision,
            assignee=user,
        )

    def assertRefused(self, answer, code):
        self.assertEqual((answer["status"], answer.get("code")), ("refused", code))
        return answer
