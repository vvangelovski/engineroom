# Milestone 3: a client that knows none of the operations

28 December 2026, from `55b4719` on main, the merge of PR 4. A technician without jobs opens a generic client and finds
an empty queue. A supervisor assigns a job. After a refresh the client finds the inspection, asks for the answers, shows
the server's correction and saves it. Then the server gets a third result, "Unable to access", and the same client asks
for that too.

**Decision: the core stays as it is.** Nothing in `src/engineroom` was changed. See [the end](#decision).

## Try it

```shell
pip install -e .
cd examples/inspections
python manage.py migrate
python manage.py explore_demo setup
python manage.py explore_operations --profile technician-demo
```

In another terminal, while that one is open:

| `python manage.py explore_demo …` | What happens |
|---|---|
| `assign` | A supervisor gives the technician a job. Once more, and the job has a new revision |
| `take-away` | The job goes to the contractor |
| `leave` | The technician's membership ends. `setup` gives it back |

The other profiles are `south-technician-demo` in the other workspace, `visitor-demo` who belongs nowhere, and
`partner-demo`, which is Acme for the supervisor. **A profile is a name instead of signing in.** Both commands refuse to
run without `EXPLORER_DEMO = True`, which only the example's settings have.

## A real run

From a terminal, with SQLite. Only the line about the other terminal was added.

```
What you can find here
  1  Your jobs
Number, r refresh, q quit: 1

Your jobs, page 1 of 1
Nothing here now.
r refresh, b back, q quit:
    [another terminal] $ python manage.py explore_demo assign
r

Your jobs, page 1 of 1
  1  Compressor | 2026-12-29T11:40:24+00:00 | Open | (Record an inspection)
Number, r refresh, b back, q quit: 1

Asset: Compressor
Due: 2026-12-29T11:40:24+00:00
Status: Open
  1  Record an inspection
Number, r refresh, b back, q quit: 1

Record an inspection
Enter keeps what's in brackets, /clear takes it out, /cancel goes back.
Result (required)
  1  Pass
  2  Needs repair
Number: 2
Notes (at most 1000 characters):
Send it? (y/n) y
This wasn't saved:
  Notes: Describe the repair.
Result (required)
  1  Pass
  2  Needs repair
Number [Needs repair]:
Notes (at most 1000 characters): New belt
Send it? (y/n) y
Saved.
  Inspection: 1
  Result: Needs repair
```

## Change the form yourself

In [models.py](../examples/inspections/workorders/models.py), and nowhere else:

```python
class Result(models.TextChoices):
    PASS = "pass"
    REPAIR = "repair", "Needs repair"
    NO_ACCESS = "no_access", "Unable to access"

# and at the end of check_notes(), which the form and the service share
if result == Inspection.Result.NO_ACCESS and not notes:
    raise ValidationError(
        {"notes": ValidationError("Explain what was in the way.", code="required")}
    )
```

Then `python manage.py makemigrations workorders`, `migrate`, and start the client again. This was done in a copy of the
repository, and the client had the new choice, refused it without notes and saved it with them. The project itself still
has two results. The tests put the same change in place for as long as they run.

To see that a permission counts more than what's on the screen, fill in the form, stop at *Send it?*, run
`explore_demo leave` in the other terminal, and answer `y`. Nothing is saved.

## Who does what

| | |
|---|---|
| [catalog.py](../examples/inspections/explorer/catalog.py) | Everything that a client can ever reach: two exposures, who may find each, which fields go out, and the words |
| [host.py](../examples/inspections/explorer/host.py) | Takes JSON and gives JSON. Binds a message to an exposure of the catalog and calls it. It keeps nothing between two messages |
| [client.py](../examples/inspections/explorer/client.py) | The messages, five types of input, and a form that someone is filling in. Only Python itself, and no output |
| [terminal.py](../examples/inspections/explorer/terminal.py) | Shows that at a terminal, with any input and output |
| [profiles.py](../examples/inspections/explorer/profiles.py) | Which made-up person it is |

They have 61, 188, 168, 267 and 43 lines, without blank ones and comments. A test reads the source of the client and fails if
it imports anything but Python, or if a resource, operation, field, input, choice or label of the project is in it.

### Four questions

| | Decided by |
|---|---|
| May they hear of the resource? | `may_discover` in the catalog. It's `may_use_technician_app()` or `may_act_for_someone()` in [policies.py](../examples/inspections/workorders/policies.py), next to the others |
| Which records may they read? | `visible_to()` and the `restrict` of the exposure |
| What can they do with this one? | The policy of the operation, each time it's read |
| May they do it now? | `execute()` asks the last two again, and the service once more with its locks |

**The first is asked for every message**, so a resource that's hidden stays hidden if someone knows its name, also when
it has records. A yes gives nothing: with a policy that lets in everyone, strangers get an empty list, and every record
and operation is refused.

**The technician's queue is for the role of technician**, as the page for contractors is for theirs. A supervisor who
has a job uses the staff page. A membership alone would have been the other reading: anyone who works here can be
assigned a job.

**What the client can infer:** how to ask for an answer, how to show it, and that an operation was offered a moment ago.
**What it has to ask:** whether an answer is required or allowed together with the others, whether it may still be
done, and what came of it. It shows "required" and limits as hints, and checks neither.

## The messages

This is one of [14 examples](../examples/inspections/explorer/examples), without the layout. All identities are made
up, and there are none in it.

```json
{"format": 1, "action": "execute", "resource": "jobs", "id": "9001", "operation": "inspect", "version": 1,
 "revision": "1", "command_id": "execute-invalid", "answers": {"result": "repair", "notes": ""}}
```

```json
{"format": 1, "status": "refused", "code": "invalid",
 "errors": {"notes": [{"message": "Describe the repair.", "code": "required"}]}}
```

**The format is an experiment**, and not a protocol. A test makes every example with the real server and compares it. Three
numbers mean three things: `format` is about the messages, `version` about what the answers to an operation mean, and
`revision` about this record. A new choice leaves the version alone, since the old answers still mean the same.

A message has exactly these names. One with a workspace or an actor in it is refused as a whole.

### What the client does with a refusal

| Code | Means | The client |
|---|---|---|
| `invalid` | An answer is wrong | Shows it at the field, and keeps the rest |
| `stale` | The job has changed | Offers to refresh. Then it shows the job as it is now and the answers that still fit, and waits for another *Send it?* |
| `command_reused` | The server knows this `command_id` with other answers | Keeps the answers, and sends them as a new command. Seeing the record again wouldn't help |
| `unsupported_version` | The operation is a newer one now | Offers to refresh, and begins with an empty form, since the same answer can mean something else |
| `unavailable`, `forbidden` | They can't see it any more, or can't do this | Says so. The answers are gone |
| `internal_error`, or no answer | Nobody knows whether it was saved | Offers to send the very same message again |

**The two conflicts do need different words.** Both are `Status.CONFLICT` to the core. The catalog says which one an
operation has, as `partner_api.py` and `devices.py` already did for theirs. An operation that can have both would need
more, and there's none.

**A lost answer** is found again for the partner's request, by its receipt. The generic client doesn't use the receipts
for inspections of milestone 1B. So a second attempt there is `stale`, which saves nothing twice, and the client says
that it can be what they sent before. That sentence came from a test: at first it said that nothing was saved, and that
was wrong.

**An input of an unknown type** stops the operation if it's required, and the client names it. If it's optional, it says
that it's left out. The core can't describe such an input today, so this is tested with a changed example.

## A new operation, and no new client

This one is [in the tests](../examples/inspections/explorer/tests/definitions.py), and has every type of input:

```python
class VisitInput(forms.Form):
    hours = forms.IntegerField(label="Hours spent", min_value=0, max_value=12)
    finished = forms.BooleanField(required=False)
    next_visit = forms.DateField(required=False)
    parts = forms.ChoiceField(choices=[("0", "None"), ("belt", "Belt")], required=False)
    remark = forms.CharField(required=False, max_length=20)


@operation(key="log_visit", version=1, form=VisitInput, allowed=may_inspect)
def log_visit(self, ctx, job, values): ...
```

With `log_visit` among the operations of the exposure, the client offers it. Zero hours, *no* and an empty date get to
the service as `0`, `False` and `None`. The catalog can add a better label than "Log visit" and say what to show of the
result. Without that, the client only hears that it worked.

## How many queries

Django 6.1.4 with Python 3.13. PostgreSQL 16.16 and SQLite 3.55 gave the same numbers, without savepoints.

| | The exposure alone | Through the host | Answer |
|---|---|---|---|
| Discover | | 1 | 83 bytes |
| List, no jobs | 1 | 2 | 251 bytes |
| List, 1 job | 2 | 3 | 463 bytes |
| List, 10 jobs | 2 | 3 | 2,392 bytes |
| List, 50 jobs on a page of 50 | 2 | 3 | 10,999 bytes |
| List, 50 jobs with the usual page of 25 | 2 | 3 | 5,624 bytes, 25 of them |
| One job with its inputs | 1 | 2 | 526 bytes |
| A mistake, or an old revision | | 2 | 133 and 51 bytes |
| An inspection that's saved | 9 | 10 | 118 bytes |

- **One query more, everywhere**, is the price of asking who may find the resource. For the partner it's three: the
  contract, the grant and the membership of whoever gave it.
- **A list has no inputs**, and asks nothing for each row. A page has at most 100 records.
- `describe()` isn't used. It takes one query, and says nothing for an empty queue.
- **Before and after:** every number of `workorders.tests.measure_queries` is the same on `55b4719` and now.

```shell
python manage.py test explorer.tests.measure_discovery
```

## Evidence

In [the tests of the explorer](../examples/inspections/explorer/tests).

| | Shown by |
|---|---|
| Before | `test_baseline` has what the brief says about the core at `55b4719`, and all of it is true |
| D01 | `test_host`: `test_an_empty_queue`, `test_who_does_not_find_it`, `test_hidden_even_when_there_are_records` |
| D02 | `test_terminal`: `test_from_an_empty_queue_to_an_inspection` |
| D03 | `test_host`: `test_workspaces_and_people_in_turn` |
| D04 | `test_terminal`: the one of D02, and `test_the_same_client_after_the_form_changed` |
| D05 | Both of D04 count one inspection, and one revision for it |
| D06 | `test_host`: `test_what_changed_since_it_was_shown`. `test_terminal`: everything under "What changes between showing the form and sending it". `test_races`, at the same moment, on PostgreSQL only |
| D07 | `test_host`: `test_a_message_that_was_edited`, `test_discovery_permits_nothing`, `test_an_operation_that_is_exposed_and_not_allowed` |
| D08 | `test_client`: `CapabilityTests`, `test_another_version_begins_anew`. `test_terminal`: `test_the_version_is_gone`, `test_a_required_type_that_is_unknown` |
| D09 | `test_host`: `test_nothing_private_gets_out`, `test_words_that_would_give_away_the_model`. `test_terminal`: `test_nothing_private_is_shown` |
| D10 | `test_terminal`: `test_another_resource`, `test_an_answer_that_got_lost`, `test_a_new_operation` |
| D11 | `test_host`: `test_as_many_queries_for_fifty`, `test_nothing_is_read_after_the_write` |
| D12 | See below |

### Checks

```shell
PGHOST=localhost PGPORT=5433 PGUSER=postgres tox
DATABASE=postgres PGHOST=localhost PGPORT=5433 PGUSER=postgres tox -e rooms
```

On 28 December 2026, before any change and at the end:

| | Before | Now |
|---|---|---|
| Python 3.12, 3.13 and 3.14, each with Django 5.2, 6.0 and 6.1, on SQLite | 101 of the package, 216 of the example | 101 and 305 |
| Of those, skipped because SQLite has no row locks | 24 | 29 |
| PostgreSQL 16.16 with Python 3.13 and Django 6.1.4 | 216, none skipped | 305, none skipped |
| Backroom and Frontroom on PostgreSQL | 271, none skipped | 271, none skipped |
| The wheel in an empty project with only Django, missing migrations, Ruff | Passed | Passed |

To see whether the tests notice, 35 checks of the policies, the host and the client were taken out one at a time. Seven
weren't noticed at first. They have tests now, and all are noticed.

**Skipped:** the browser walkthrough of milestone 2, since no page was changed. The brief asks to read the repository's
instructions, and there are still none besides the README and these reports. Roomkit's comparison couldn't be read from
here, so what this says of it is from the brief.

## Decision

**Keep the core unchanged.** A project can say today who finds an empty queue, in one policy of five lines and one
check in its host. A policy in `expose()` would save that check. It would also bring back a second meaning of `None`:
`describe()` without records would have to give choices and labels that depend on a record, and those belong to `get()`.

The host reads nothing private of the core. It uses `list()`, `get()`, `execute()` and `Outcome`. The catalog names
fields once more than the exposure does, for their labels and so that a new field doesn't go out by itself.

**What came closest to a change** is the label of an operation. The core gives a key and a version, and labels for
everything else. Two hosts that both need words for an operation would be the reason to add `label=` to `@operation`.
Fieldroom would be the second, so this waits for it. A predicate for discovery should wait for the same evidence.

**For Fieldroom:** the smallest useful fixture is the pair
[get.json](../examples/inspections/explorer/examples/get.json) and
[get-third-choice.json](../examples/inspections/explorer/examples/get-third-choice.json). They have the same operation
and version, with two and three choices. A client that shows both without a change passes. Add
[execute-invalid.json](../examples/inspections/explorer/examples/execute-invalid.json) for errors at a field. Fieldroom
wasn't changed, and this says nothing about whether it can show them.

## Not proven

- **A network, signing in, a queue or a phone.** The client and the host are in one process, with JSON text between
  them.
- **A technician who becomes something else during a write**, and still has the job, can save that one. The role is a
  rule of the app, as it is for the contractor's page. Losing the membership, the account or the job is final.
- **Rules between inputs** only show when the server refuses. The client can't mark the notes as required as soon as
  someone chooses a repair.
- **Languages.** Labels are in the language of the server.
- **Whether a new operation can be shown at all** is only known when a record is opened. A client that wants to know
  that in advance, as one without reception would, has nothing to ask.
