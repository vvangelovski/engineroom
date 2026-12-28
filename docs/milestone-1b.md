# Milestone 1B: results, fewer queries, and an answer that got lost

28 December 2026, from `3df3d1e` on main, where CI had passed. An operation now gives its caller what the service
returned. A delegated list asks once what may be done, and not for every asset. A technician who never heard whether
an inspection was saved can send it again.

**Recommendation: Backroom and Frontroom next.** Nothing here has to be fixed before that. See [the end](#what-next).

## What a caller gets

```python
outcome = partner_requests.execute(
    ctx, asset_id, operation="request_service", version=1, data=data, include_record=False
)
if outcome.ok:
    return JsonResponse(write_receipt(outcome.result), status=201)
```

| | |
|---|---|
| `outcome.result` | The very object that the service returned, also if that's `None`, `False`, `0` or empty. Always `None` if anything was refused |
| `include_record=False` | The record isn't read again after the write. Everything before the write is the same: scope, revision, policy, form and service |
| `outcome.record is None` | If the caller left it out, that says nothing. Otherwise the actor can't see the record any more |

**The result is for the adapter and not for the client.** It can be a model with private fields. It isn't in `repr()`,
in comparisons or in the log. `dataclasses.asdict()` does have it, so no outcome should be serialized as it is.
[partner_api.py](../examples/inspections/workorders/partner_api.py) and
[devices.py](../examples/inspections/workorders/devices.py) each have a `write_receipt()` that names what goes out.

This is the only change to the package. `submit()` in the example is gone: it was a transaction around the write and
a second look at the receipt, and neither is needed now. The service's own transaction has both the request and the
receipt.

## How many queries

Savepoints aren't counted, as in 1A. The two databases have the same numbers: PostgreSQL 16.16 and SQLite 3.55, with
Django 6.1.4 and Python 3.13.

| | 1A | Result returned | Permission with the asset |
|---|---|---|---|
| Partner's write, first time and copy | 22 and 20 | 18 and 16 | 15 and 13 |
| The same in plain Django | 18 and 16 | 18 and 16 | 15 and 13 |
| Direct list of 1, 10 or 50 assets | 4 | 4 | 4 |
| Delegated list of 1, 10 or 50 assets | 4, 22 and 102 | 4, 22 and 102 | 2 |

All numbers of 1A came out the same again. With savepoints, a write in 1A was 26 and 24, and in plain Django 22 and
20. It's 17 and 15 now for both.

- **The result:** 4 queries less. One was the receipt. The other three read the record for nobody: the asset, the
  grant and the role. There's no difference to plain Django left.
- **The permission:** the check before the write takes 2 less, for the grant and the role. The check in the service
  takes 2 less too, and 1 more to read the asset again: see below. Plain Django has the same policy and
  service, so it gains as much.
- **The direct list** has a query each for the credential, the contract, the count and the page. The delegated one is
  measured without HTTP, and has only the last two.

An inspection from the field is new: 12 queries for the first time and 4 for a copy.

```shell
cd examples/inspections
python manage.py test workorders.tests.measure_queries                     # SQLite
DATABASE=postgres python manage.py test workorders.tests.measure_queries   # with the PG* variables
```

That prints every number with its kinds of queries. For the first column it ran on `3df3d1e`, where plain Django has to
be put in place of `workorders.partner_api.submit`. The tests have their own limits, and don't depend on these totals.

## A list that asks once

The policy looked up the grant and the user's role for each asset, and both are the same for the whole list. Now
`Asset.objects.visible_to(ctx)` brings them along with each asset, as it already did with the role for work orders.
`may_request_service()` is still the only policy, and doesn't need a query. Nothing is kept anywhere between two calls.

**The policy has to get an asset from `visible_to()` with the same context.** One without these two facts is a crash,
and not a yes.

**A list never permits a write.** The service locks the rows of the permission, then the asset, and then reads the
asset again. The last step is new and needed: waiting for the asset can take a while, and what came with the first
query could be from before a grant expired. A test holds the asset for that long.

## An inspection that's sent again

[submissions.py](../examples/inspections/workorders/submissions.py) has `submit_inspection()`, for an app that sends a
command again until it hears something. It's called by tests only. It uses the technician's exposure and the service
as they were.

| Sent | Answer |
|---|---|
| For the first time | The inspection and a receipt are saved together. `command_id`, `status`, `inspection` and `received_at` |
| The same again, also when the job is waiting for a review, closed or open again | The same answer, and nothing is done |
| The same id with other answers, another revision, job, version or operation | `command_reused` |
| A new id with the old revision | `conflict`, as for everyone |
| The same again, after the job went to someone else or the technician left | `unavailable`, as if there had never been a receipt |

**Who sees the receipt** is another question than who may inspect. It's whoever sent the command, in the same
workspace, for as long as the technician's exposure still shows them the job. So a job that's done still gives an
answer, and one that belongs to someone else doesn't. An id alone finds nothing.

**The same** is about the answers after the form has cleaned them. No notes, `null`, empty ones and spaces are all the
same, since the service saves the same for them. An operation where a missing value means "leave it as it is" would
have to compare which names were sent too. The correlation id and the time don't count.

**The receipt has a table of its own**, `InspectionReceipt`. The one for maintenance needs a request, and an
inspection has none. Migration `0005` only adds this table. Inspections from before have no receipt, so sending one of
those again is still a conflict.

### Copies at the same moment

1. The user and the membership are locked first, as in [access.py](../examples/inspections/workorders/access.py). Then
   come the work order and the receipt.
2. Copies have the same user, so the second waits there, and then finds the receipt of the first.
3. If one came without that lock, it waits for the work order, or at the unique constraint. Its own inspection is
   undone, and it looks for the receipt again. Two tests take the lock away to show that.

The writes of one technician go one after another because of this.

**No receipt doesn't mean that it didn't happen.** The first attempt can still be on its way. Sending the same command
again is always safe. Making a new one instead isn't, and nothing here does that. There's no way to cancel one.

## What's in which transaction

| | |
|---|---|
| Partners and devices | The service's own: locks, policy, request and receipt. The answer is made after the commit |
| Inspection from the field | The one of `submit_inspection()`: locks, looking for the receipt, the service, saving the receipt |
| It fails before the commit | Nothing is left: no receipt, no inspection or request, and the same revision |
| The answer is lost after the commit | Everything stays. A connection that breaks undoes nothing |

If a caller opens a transaction of its own around any of this, the commit is theirs, and so is waiting with the answer.

**The core leaves these to the adapter:** receipts and who sees them, what makes two commands the same, transactions,
locks, how a result is shown, and checking ids and types that come from outside. `submit_inspection()` trusts its
caller with the last one, as `messages.py` does that for JSON.

## Evidence

In [tests of the package](../tests) and [of the example](../examples/inspections/workorders/tests).

| | Shown by |
|---|---|
| B01 | `test_execute`: `test_success_returns_the_record_as_it_is_now`, `test_success_that_moves_the_record_out_of_sight` |
| B02 | `test_execute`: `ResultTests`, and `assertRefused()` in every refusal |
| B03 | `test_execute`: `WithoutRecordTests`, which has all tests of `execute()` again. `test_partner_api`: `test_a_write_reads_nothing_after_it`. `test_devices`: `test_nothing_is_read_after_the_write` |
| B04 | `test_partner_api` and `test_devices`, with the simulator: `test_the_receipt_itself_is_nowhere`. `test_submissions`: `test_the_answer_and_the_logs_have_nothing_private`. `test_execute`: `test_it_is_not_shown_or_compared`, `test_it_is_not_in_the_log`, `test_asdict_does_have_it` |
| B05 | `test_delegated_lists`: `test_as_many_queries_for_fifty`. Every list in there is compared with `get()` |
| B06 | `test_delegated_lists`: `test_callers_in_turn`, `test_a_list_is_no_permission`. `test_revoking`, with `test_a_grant_that_expires_while_the_write_waits`. PostgreSQL only |
| B07 | `test_submissions`: `LostAnswerTests`, `RetryTests` |
| B08 | `test_submissions`: `test_the_same_id_for_something_else`, `test_a_new_id_with_the_old_revision` |
| B09 | `test_submissions`: `RaceTests`. PostgreSQL only |
| B10 | `test_submissions`: `AtomicTests`, `DisclosureTests`, and the three `test_revoked_…`. `test_receipts`: `AtomicTests`. `test_partner_api`: `LostAnswerTests` |
| B11 | `test_browser`, `test_partner_api` with `PlainWritingTests`, `test_devices`, `test_replay`, `test_migrations`, `tests/clean_install.py` |

`test_nothing_is_left_when_the_answer_fails` made the second look at the receipt fail, and there's no such look any
more. In its place, one test fails when both rows are in the database and the service isn't done, and another when the
caller's transaction fails after that.

### Checks

```shell
PGHOST=localhost PGPORT=5433 PGUSER=postgres tox
```

Before any change, and again at the end, on 28 December 2026:

| | Before | Now |
|---|---|---|
| Python 3.12, 3.13 and 3.14, each with Django 5.2.20, 6.0.11 and 6.1.4, on SQLite | 74 of the package, 166 of the example | 101 and 207 |
| Of those, skipped because SQLite has no row locks | 9 | 18 |
| PostgreSQL 16.16 with Python 3.13 and Django 6.1.4 | 166, none skipped | 207, none skipped |
| The wheel in an empty project, missing migrations, Ruff | Passed | Passed |

26 checks were taken out one at a time, to see whether a test notices. Four weren't noticed at first: that devices
leave out the record, and that the workspace, the kind and the issuer belong to the id of a command. They have tests
now, and all 26 are noticed.

## What next

**Integrate Backroom and Frontroom.** Every kind of caller now gets what it needs from `execute()`, and the
other open points of the core, `describe()` above all, are about what a client can discover. More work on this example
wouldn't answer those, and other people's forms and pages will.

- Frontroom validates the form before it saves, and `execute()` does that again. That's the first thing to try, since it
  could be the next change to `execute()`.
- Both can use `result` for a message or a link, and leave out the record if they redirect.

**Leave receipts in the project.** There are two kinds now, with the same idea of whose command it is. What
they compare, and above all who sees them, is different, so a shared one would have more settings than code.

## Not proven

- A real app that's offline: queues, how long to try again, and what it shows for `unavailable`.
- The pages for inspections don't lock the membership, as before. Someone whose membership ends at the very moment
  of a write can still save that one. `submit_inspection()` doesn't have this gap. [Milestone 2](milestone-2.md) closed it.
- How long receipts are kept. As in 1A, a command whose receipt was deleted is new again.
- Other isolation levels than read committed, which is PostgreSQL's default. A copy that waited needs to see what was
  committed in the meantime.
