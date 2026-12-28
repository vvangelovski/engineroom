# Milestone 1A: a partner's system and two printers

28 December 2026, from `2f795cf` on main, which has the same files as `c70f49f`. A partner's system uses the
[example](../examples/inspections) over HTTP, and simulated printers send it their faults. The core package didn't
change. There's no AGENTS.md in the repository, so there were no instructions to read there.

**Recommendation: one change to the core, and nothing else yet.** `Outcome` should have what the service returned.
Both new callers need it, and both have to read it from the database again. See [the end](#did-it-earn-its-place).

*Since then, [milestone 1B](milestone-1b.md) has made this change, and the delegated list and the retry of an inspection
work too. What's below is as it was measured in 1A.*

## Try it

In `examples/inspections`, with a new database:

```shell
python manage.py migrate
python manage.py demo        # prints a token and a grant for the partner Acme, once
python manage.py runserver
```

```shell
TOKEN=…  GRANT=…  API=http://localhost:8000/partner/v1/assets
curl $API/ -H "Authorization: Bearer $TOKEN"
curl $API/9/ -H "Authorization: Bearer $TOKEN"
curl $API/9/requests/ -H "Authorization: Bearer $TOKEN" -H "Grant-Id: $GRANT" \
  -H "Content-Type: application/json" \
  -d '{"command_id": "acme-1", "version": 1, "summary": "The nozzle leaks"}'
```

The last one answers with 201 and the number of the request. Send it again and the answer is the same, with no
second request. Without `Grant-Id` it's a 403.

The printers need no server. [replay.sh](../examples/inspections/print_farm/replay.sh) has a process for every step:

```shell
python manage.py print_farm send print_farm/evt-1042.json --connection controller-a --drop-ack
python manage.py print_farm send print_farm/evt-1042.json --connection controller-a
python manage.py print_farm status
sh print_farm/replay.sh      # the whole story, with a clock of its own; needs a new database
```

[replay.txt](../examples/inspections/print_farm/replay.txt) is what it prints, and a test compares the two.

## For partners

| | |
|---|---|
| `GET /partner/v1/assets/` | `{"assets": [{"id", "label"}], "page", "pages"}`, with `?page=` and `?page_size=` up to 100 |
| `GET /partner/v1/assets/{id}/` | `{"id", "label"}` |
| `POST /partner/v1/assets/{id}/requests/` | Takes `command_id`, `version` and `summary`. Answers with `command_id`, `status`, `request` and `received_at` |

There's no public status, because an asset has none of its own.

Everything else is `{"error": {"code", "retryable"}}`, and `fields` for what's wrong with the values. `retryable` is
about the same command, unchanged. Every answer has a `Request-Id`, which is the correlation id in the log.

| | |
|---|---|
| 400 | `malformed`, `invalid_page`, `invalid_page_size`, `unsupported_filter` |
| 401 | `unauthenticated`: no token, a wrong one, one that was revoked, or a client that's switched off |
| 403 | `no_contract`, `grant_required`, `grant_not_valid`, `forbidden` |
| 404 | `not_found`: there's no such asset, or it isn't theirs |
| 405, 413, 415 | `method_not_allowed`, `too_large`, `not_json` |
| 409 | `command_reused` |
| 422 | `invalid`, `unsupported_version` |
| 500 | `internal_error`, the only one that's worth sending again |

The token says who the client is and in which workspace. `Grant-Id` only names a grant, and whom it's for comes from
our own row. The setting `PARTNER_CREDENTIALS` names the function that reads the token.

**For production** that function has to be replaced: tokens that expire and that partners can renew, limits on
attempts and on requests, HTTPS, and a record of who read what.

## Once, however often it's sent

A receipt belongs to a workspace, a caller, whoever it acts for, and the id that the caller chose. A unique constraint
has all of these. For a direct call the second party is empty and not null, because a constraint takes any number of
nulls. A new token or a new grant is still the same caller.

- **The same** means the same operation, version, asset and values, after the form has cleaned them, and for a device
  the moment when it saw it. Who's calling with what, and when it came, doesn't count.
- **Together:** the service saves the request and the receipt in one transaction, or neither.
- **Copies at the same moment** wait for each other at the row of the client or device. The constraint is there for
  code that forgets this lock. It would be a crash and a retry, not a second request.
- **Refused** is final, and `retryable` is false. It leaves no receipt, so the id can be used again for a corrected
  command. **A crash** saves nothing, and `retryable` is true.
- **A copy is checked like a new one.** Someone who has lost the permission gets a refusal, and nothing about the
  receipt.
- **The answer** is made of the receipt alone. Renaming the asset doesn't change it. Changing its `tag` does matter
  to devices, because that's what they call it.

### Late, or new?

A device says when it saw something. That's kept apart from when it came in. For the same fault of the same asset:

| Seen | |
|---|---|
| While a request is open | Added to it |
| At or before the moment when one was resolved | Late. Kept with that request, which stays resolved |
| After that | A new request. The old one is never opened again |

Resolving takes someone from the office, a reason, and the moment when it was fixed. A copy of an event is none of
these three: it just gets its receipt again.

This trusts the clock of the device. One that's more than five minutes ahead is refused, and one that's behind can
make a new fault look late. That's for a person to notice: `print_farm status` shows it, and no page does yet.

**Receipts are kept for good.** They're the history of a request too. Whoever deletes old ones has to know that no
device or partner will send these again, because then it would be new.

## When a permission is final

When the service has locked the rows that it depends on. [access.py](../examples/inspections/workorders/access.py) has
the order: client, contracts, grant, user, membership, device. Then come the asset and the receipt. The policy is only
asked after the locks.

| | |
|---|---|
| Revoked before that | The write waits, and is refused |
| Revoked after that | Revoking waits until the write is saved. The next attempt is refused, and a copy of this one too |
| Changed with `save()`, `update()`, `delete()` or in an admin | The same, because each of them locks the row |
| The assets of a contract or grant | Only with `change_assets()`. They're in another table, and changing that directly doesn't wait |
| A grant that expires | Good if it was when the policy was asked, by the clock of the server. It can run out before the commit |

It also means that the writes of one client in all workspaces go one after another. Reading locks nothing.

## Nothing, or not allowed?

A partner whose contract has no equipment yet gets 200 and an empty list. One without a contract gets a 403 for every
address, also for assets that don't exist. The view asks a policy of the project, `may_use_partner_api()`, before it
asks the exposure anything.

`describe()` still can't tell these two apart: it's `None` for both, and
[a test](../examples/inspections/workorders/tests/test_partner_api.py) shows that. **It doesn't have to change now.**
The project could say it safely in one line of its own, and neither of the new callers uses `describe()`. If Fieldroom
builds its screens from it, this would be the smallest change:

```python
class ModelResource:
    def discoverable(self, ctx):
        """Whether to describe this without a record to show. None is as now: only with one."""
        return None
```

It would be about the resource only. Which records there are is up to `scope()`, and what can be done with each is up
to its policy.

## Evidence

All in [tests](../examples/inspections/workorders/tests).

| | Shown by |
|---|---|
| A01 | `test_partner_api`: `test_partners_and_workspaces_are_apart` |
| A02 | `test_partner_api`: `test_the_same_key_from_another_issuer`. `test_actors`: the same for a user, client and device. `test_receipts`: `test_the_same_id_from_others` |
| A03 | `test_partner_api`: `WritingTests`, above all `test_a_partner_alone_reads_and_does_not_write`, `test_for_a_user_who_granted_it`, `test_a_grant_that_is_not_good`, `test_a_grant_for_something_else` |
| A04 | `test_partner_api`: `DiscoveryTests` |
| A05 | `test_devices`: `test_another_printer`, `test_saying_that_it_is_another_one` |
| A06 | `test_replay`: `test_the_whole_story`, with separate processes |
| A07 | `test_revoking`: `test_eight_copies`, `test_the_same_id_for_two_things`. PostgreSQL only |
| A08 | `test_revoking`: `test_the_change_is_first`, `test_the_write_is_first`, each for 12 ways to lose a permission. PostgreSQL only. `test_receipts`: `AccessTests` |
| A09 | `test_receipts`: `AtomicTests`. `test_partner_api` and `test_devices`: `test_a_crash_is_worth_another_try` |
| A10 | `test_receipts`: `ObservationTests`. `test_replay` |
| A11 | `test_browser`, `test_races`, `test_operations`, `test_services`, `test_actors` and the tests of the package |

`test_migrations` starts from the database of the last milestone, with requests in it, and upgrades it.

### Checks

```shell
PGHOST=localhost PGPORT=5433 PGUSER=postgres tox
```

Before any change, and again at the end, on 28 December 2026:

| | Before | Now |
|---|---|---|
| Python 3.12, 3.13 and 3.14, each with Django 5.2, 6.0 and 6.1, on SQLite | 74 of the package, 83 of the example | 74 and 166 |
| Of those, skipped because SQLite has no row locks | 4 | 9 |
| PostgreSQL 16 with Python 3.13 and Django 6.1 | 83, none skipped | 166, none skipped |
| The wheel in an empty project, missing migrations, Ruff | Passed | Passed |

In the tests of transactions, the second one is known to wait for the first before that commits: PostgreSQL is asked
who blocks whom. No test counts on a sleep being long enough.

31 checks were taken out one at a time, on PostgreSQL, to see whether a test notices. Two weren't noticed at first.
For the lock of the user, the test had taken a wait in another database for its own. For the transaction in
`submit()`, the test failed too early to say anything. Both tests are better now, and all 31 are noticed.

**Logs.** The tests look for tokens, summaries and messages in everything that's logged, also after a crash, and so
did a look at the output of `runserver`. One thing remains: when a constraint fails, PostgreSQL's own message can have
values of the row in it, and that's in the traceback.

## Did it earn its place?

[plain_partner.py](../examples/inspections/workorders/tests/plain_partner.py) has the partner's write in plain Django,
with the same policy, form, service and receipts. The tests for writing run against both.

| For this one operation | Plain Django | Engineroom |
|---|---|---|
| Checks of who may do it, outside of the service | 3, in code: the kind of caller, the scope, the policy | The same 3, declared |
| Places that describe the arguments | 1, the form | 1, the form |
| Unknown arguments | Has to be thought of | Refused |
| Refusals by the service to turn into an outcome | 4 `except` clauses | `conflict=` |
| Outcomes to turn into HTTP | 1 table of 5 | The same |
| Branches that belong to the adapter: credentials, contract, grant, JSON, size, command id | All | All |
| Lines, without blanks and comments | 45 | 19 for `submit()`, which the printers use too, and about 20 to declare it |
| Queries for the first time and for a copy | 18 and 16 | 22 and 20 |
| Queries to list 1 or 50 assets | not written | 4 and 4 |
| The same if the policy takes a query, as for a delegated list | not written | 4 and 102 |

**The second caller is where it helps.** The printers needed an operation, an exposure and one more table of
refusals. In plain Django that's a second copy of those 45 lines, or a function that all of them share, which would be
a small Engineroom. No caller could forget the kind of actor or an unknown argument.

**Most of the work was elsewhere.** Locks, receipts, late events, credentials and reading JSON are about 380 lines, and
Engineroom has no part in them. They'd be the same without it.

**Where it got in the way:**

- `execute()` doesn't pass on what the service returned. Both callers answer with the receipt, so `submit()` reads it
  again, and needs a transaction around that.
- It reads the record again and asks the policy again after every write, for `outcome.record`. Neither caller uses
  that. These two are the 4 extra queries.
- Values are for a form, which makes text of anything. `{"summary": ["x"]}` would be fine, a version of `true` is 1,
  and one of `[]` crashes. Callers that take JSON have to check types themselves, as `messages.py` does.
- There's no place for the id of a command. A subclass of `CallContext` works, because `execute()` keeps the class.

**What it can't do yet.** A copy only gets as far as its receipt if the operation is still allowed. That's right here,
where asking for maintenance never makes asking impossible. After an inspection, though, the revision is another one
and the work order waits for a review, so a copy would be a conflict. For Fieldroom's queue the receipt has to be found before
`execute()`, after a check of who may see it.

### Recommendation

Make one change: **`Outcome.result`, with whatever the service returned**, for the adapter and never for the client as
it is. Then `submit()` can go. In the same change, `record` can be read only when someone asks for it. Both new callers
need this, and `after.py` wouldn't notice. It isn't done here, since it's a decision about the public surface.

Leave everything else as it is, and don't freeze it. `describe()`, filters, revisions and the inputs of operations
weren't used by either new caller. If Fieldroom doesn't use `describe()` either, take it out.

**Stays with the project:** credentials, grants, contracts, which rows to lock, receipts, what's late, how a
refusal looks to a client, and how long anything is kept.

**Never in the core:** credentials, tables, HTTP or MQTT, retries, clocks of devices, and anything that operates
equipment.

## Not proven

- Real printers, brokers and partners. Everything here is made up and local.
- Many devices at once, and how long the locks are held then.
- A page where someone resolves requests or sees late reports. There's only the command.
- A gateway that sends for several devices, or the same event by two routes.
