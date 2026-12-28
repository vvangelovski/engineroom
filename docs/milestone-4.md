# Milestone 4: one inspection through Fieldroom

28 December 2026, from `4568666` on main, the merge of PR 6. A client that knows only Fieldroom's messages finds an empty
queue, gets a job, asks for the answers and saves an inspection. It does that through the real `django-fieldroom`, with the
form, the policy, the scope and the service that the other interfaces use. Then the server gets a third result, and the
same client asks for that too.

**Decision: for Fieldroom alone, plain Django is simpler. The core stays as it is.** Fieldroom can't show which equipment a
job is about, because that's a property of the model. This has to change in Fieldroom before a technician could work with
it. See [the end](#decision).

| | Revision |
|---|---|
| Engineroom | `45686660d7993a06680d291bcd11c88c47eac880` |
| Fieldroom | `8e358e7c05579778979865c094da8594f31d2929`, the head of its main branch on that day |
| Tried with | Python 3.13.18, Django 6.1.4, PostgreSQL 16.16, SQLite 3.55 |

## Try it

It needs Git, Python 3.12 or newer, tox 4.22 or newer, and a network the first time. From the repository's folder:

```shell
pip install "tox>=4.22"
tox -e fieldroom-demo              # MESSAGES=1 before it also shows every request and answer
```

The races need a PostgreSQL that may make a database, and the usual `PG*` variables:

```shell
DATABASE=postgres PGHOST=localhost PGUSER=postgres tox -e fieldroom
```

Without `DATABASE=postgres` that runs on SQLite and skips the races. The dependency group `fieldroom` pins Fieldroom by its
commit, and Django and what it needs by their versions. Only what builds the two packages, hatchling, isn't pinned. Nothing
else installs Fieldroom: not `tox`, not the wheel and not the ordinary tests.

This is what the demo prints, without the lines of Django's log:

```
1. A contractor, who isn't let in
  Refused: not_allowed
2. A technician without jobs
  Your jobs: 0 records
  Known in advance: Record an inspection
3. A supervisor assigns a job, and another one is already done
  {'due_at': '2027-01-05T09:00:00Z', 'status': 'open'}, can: ['inspect']
  {'due_at': '2027-01-05T09:00:00Z', 'status': 'awaiting_review'}, can: nothing
    Result (required): Pass, Needs repair
    Notes
4. The server gets a third result. The version and the consumer stay as they are
    Result (required): Pass, Needs repair, Unable to access
    Notes
5. Unable to access, without notes
  Refused: invalid_answers {'notes': ['Explain what was in the way.']}
  Still there: {'result': 'no_access', 'notes': None}
6. With notes
  accepted, revision 3
7. The same command again, as if the answer had got lost
  The same receipt: True
  {'due_at': '2027-01-05T09:00:00Z', 'status': 'awaiting_review'}, can: nothing
```

To change the form yourself, use the two changes to `models.py` in [milestone 3](milestone-3.md#change-the-form-yourself),
with `--settings config.fieldwork_settings`. This was done in a copy of the repository, with `runserver` and the consumer in
two processes. It touched **one file, and one migration that Django wrote**.

## What was shown, and how

| | Shown |
|---|---|
| Examples of messages | The [consumer](../examples/inspections/fieldwork/consumer.py) reads the explorer's three examples, [translated](../examples/inspections/fieldwork/tests/translate.py), and Fieldroom's own [copies](../examples/inspections/fieldwork/tests/protocol) |
| The real `django-fieldroom` | Yes, its views, forms, locks and receipts. No part of it is simulated |
| Django's test client | Most tests |
| HTTP on this computer | The demo, and [test_live.py](../examples/inspections/fieldwork/tests/test_live.py) which checks the same |
| Fieldroom's app, on any device | **No.** Nothing here says that it works with this server |

The consumer was committed in `ba659f8`, before there was any server for it. **It was changed once afterwards**, in `77aecb8`,
for [what a review found](#what-a-review-found). That's about whose draft it is and what counts as a receipt, and nothing in it is about the
form. So the changing form was tried again: the demo, the tests, and the two processes in a copy, where the file had the
same SHA-256 before and after the third result. It imports only Python, and a test looks for the project's words in it.

## What gets through

"Reused" is the same fact under the same or another name. "Translated" needs a rule. "Host" is something that Engineroom
rightly doesn't know. "Missing" doesn't get through.

### Manifest

| Fieldroom | Type | From | |
|---|---|---|---|
| `protocol` | Integer | Fieldroom | Host. About the messages only |
| `revision` | Text | Fieldroom, a digest of the manifest | Host. A new choice changes it, with the same action version |
| `workspace` | Text | The token, by way of [site.py](../examples/inspections/fieldwork/site.py) | Host. A command that names one is refused as a whole |
| `account` | Text id and label | The user of the token | Host |
| `development` | Boolean | The site | Host. It's `true`, since the tokens are made up |
| `resources[]` | List | Fieldroom's registry | Host. The same for everyone who's let in: [see below](#two-questions-and-fieldroom-asks-one) |
| resource `key` | Text | The declaration | Host. It's the same word as Engineroom's |
| resource `label` | Text | The explorer's catalog | Reused |
| `fields[]`, `list_display` | Names | A list in [fieldroom.py](../examples/inspections/fieldwork/fieldroom.py) | Host. A test checks that the exposure has them too |
| field `kind`, `options` | Text, list | The column of the model | Translated by Fieldroom. The options of `status` are all that there are, also those that this technician never sees |
| field `label` | Text | The column's name | "Due at", where the catalog says "Due". Fieldroom has no place for another one |
| **`asset_label`, `status_label`** | Text | Properties of the model | **Missing.** Fieldroom takes only columns. `status` with its options does for the second one, and nothing for the first |
| action `key`, `version` | Text, integer | Named again in the declaration | Reused. A test compares them with `get()` |
| action `label` | Text | The explorer's catalog | Reused |
| action `offline` | Boolean | The declaration | Host. Off |
| form `key`, `label`, `required` | Text, text, boolean | The original `InspectionInput` | Reused |
| form `kind` | Text | Its fields | Translated: `type` in Engineroom |
| form `options` | Value and label | Its fields | Translated: `choices` in Engineroom. The value is sent, and the label is shown |
| form `max_length` | Integer | Its fields | Reused |
| `help`, `multiline` | Text, boolean | The form's help and widget | Fieldroom says them and Engineroom doesn't. This form has neither |
| `photos` | | | Not supported here, and optional in Fieldroom's example, so the consumer leaves it out |
| `min_length`, `min_value`, `max_value` | Integer | | Missing in Fieldroom. The server still checks them |
| A whole number in a form | | | Missing in Fieldroom. Its checks stop the project if it's required |

### Snapshot

| Fieldroom | Type | From | |
|---|---|---|---|
| `resource`, `manifest_revision`, `workspace`, `account`, `taken_at` | Text, and an object | Fieldroom and the site | Host |
| record `id`, `revision` | Text | The key and the column `revision` | Reused. Beside the values, and never among them |
| `values.due_at` | Text, UTC with `Z` | The column | Translated by Fieldroom |
| `values.status` | Text or null | The column | Reused |
| `actions` | Keys | `may_inspect()` for each record | Reused, with no query |

### Command and what comes back

| Fieldroom | Type | Becomes | |
|---|---|---|---|
| The address | Three names | Record and operation | Reused |
| `command_id` | UUID | Nothing in Engineroom. It names Fieldroom's receipt | Host |
| `base_revision` | Text | `expected_revision` | Reused. Fieldroom compares it with the locked record, and `execute()` gets that record's |
| `action_version` | Integer | `version` | Translated. Engineroom can take several versions, and Fieldroom takes one |
| `answers` | Object | `data`, after Fieldroom's own check | Translated. A missing answer and `null` are the same |
| receipt `command_id`, `outcome` | Text | | Host. From Fieldroom's table |
| receipt `revision` | Text or null | The column, afterwards | Reused |
| `invalid_answers`: `fields`, `form` | Lists of `code` and `message` | `Outcome.errors` | Translated: `__all__` becomes `form` |
| `not_allowed` | 403 | `forbidden`, and the gate of the site | Translated |
| `not_found` | 404 | `unavailable` | Fieldroom's own check. An action has no way to say it |
| `stale_revision`, `unsupported_action_version` | 409 | `conflict`, `unsupported_version` | The same |
| `Outcome.result` | | | Missing. A receipt has no place for the number of the inspection |

**Unsupported, and could be added:** photos, whole numbers in forms, limits, offline work, what the service returned.
**Incompatible, and not by accident:** a property as a field, an input that depends on the record, and hiding one resource
from one person.

### An example

The [demo](#try-it) prints all of them with `MESSAGES=1`. All identities are made up.

```
POST /fieldroom/v1/resources/jobs/2/actions/inspect
Authorization: Bearer …

{"command_id": "aa005616-6e97-48c5-a9ab-19272a495dae", "base_revision": "2", "action_version": 1,
 "answers": {"result": "no_access"}}

422
{"error": {"code": "invalid_answers", "message": "Some answers have to be corrected.",
 "fields": {"notes": [{"message": "Explain what was in the way.", "code": "required"}]}, "form": []}}
```

## The empty queue

### What can be said in advance

A technician without jobs gets the whole manifest, with the form, and no query touches a work order. The queue is an answer
with no records. A contractor, a supervisor, someone of the other workspace and a visitor all get `not_allowed`, for the
manifest, the queue, a command and a receipt. Without a token it's `not_signed_in`.

**Engineroom's exposure can't say it in advance.** `describe()` is `None` without a record, for the technician and for the
stranger. It didn't matter here: Fieldroom wants a form class and not a description, and it gets the original one. What's
written twice because of that is [counted below](#what-its-worth).

### Two questions, and Fieldroom asks one

*Who are you* is `authenticate()`. *May you hear of this* has no place in Fieldroom: it describes every resource to everyone
who's signed in. So the site asks `may_use_technician_app()` in `authenticate()` and raises `PermissionDenied`, which becomes
a proper 403. That works while there's one resource, or the same rule for all. With two rules it would take two sites.

### Choices that depend on the record

A made-up operation offers the parts of one job. Engineroom has them in `get()`. Before there's a record, both get it wrong:

| | |
|---|---|
| `describe()` with a job in the queue | A choice without any options |
| Fieldroom, without our check | The same, and its system checks find nothing |
| The consumer | Refuses to open it, because there's nothing to choose |
| Our adapter | `ImproperlyConfigured` when the project starts |

The adapter can only tell coarsely: a resource with its own `get_form_kwargs()`, or a form with its own `__init__()`, isn't
offered. That also refuses an inspection which is the same for everyone, if another operation of its resource isn't.

**The narrowest missing capability** would be to ask an exposure for one operation without a record, and get its inputs, or
"these need a record". It isn't proposed now. Fieldroom couldn't use the description, and no project here has such a form.

## Changing and writing

| | What happens |
|---|---|
| A third result | A new manifest revision, the same action version. The consumer and the explorer both offer it, and it's saved |
| Repair without notes | The error is at the notes, the answers are still there, nothing is saved. The corrected one is a new command |
| A required type that's unknown | The consumer names it and doesn't open the form. An optional one is left out, and it says so |
| Another action version | `unsupported_action_version`, nothing saved. After a refresh the consumer has the new form with the answers that fit, and sends nothing by itself. An older version that Engineroom would still take is refused too |
| The job changed | `stale_revision`. After a refresh the same answers can be sent for the new revision |
| It's someone else's now | `not_found`, the same as for a job that never was, and gone after a refresh |
| The membership ended | `not_allowed`, and the consumer keeps nothing |
| An inspection was first | `not_allowed`, and not `stale_revision`: Fieldroom asks the permission before the revision. Engineroom does it the other way around |

**Only the role changes, and the job stays theirs.** Fieldroom refuses, because the site asks for the role with every
request. For a command it does that with the membership locked, so a role that ends at that very moment counts too. This is
a rule of the app and not of the inspection: `technician.execute()` by the same person still saves. The limitation of
milestone 3 is closed for this interface, and stays for the explorer and for `submissions.py`.

### Two orders of locks

This is what the races found. The project locks the user, the membership and then the job. Fieldroom locks the job, and
only then calls the service, which locks the user. The same technician in Fieldroom and in another interface **waited for
each other, and PostgreSQL ended one with a deadlock**: an error 500 instead of a refusal.

The site now takes the first two locks before Fieldroom takes any. For that, finding out who sends a command is in the same
transaction as the command. It uses only `urls` and `authenticate()`, which are public, and costs two queries. Fieldroom has
no hook for it, and doesn't warn about it.

On PostgreSQL, with connections of their own: Fieldroom against the office and against the same technician, each of them
first; both at once; two copies of a command; reassignment; and every way to lose the permission, in both orders. There's
always exactly one inspection, and the other gets an answer.

### Receipts

**They're Fieldroom's.** Engineroom has none, and the example's own table for inspections stays empty here.

| | |
|---|---|
| The answer is lost, and the same command comes again | One inspection, one receipt, the same answer |
| The same id with other answers or another revision | `command_id_reused` |
| Another id | A refusal, which says nothing about whether the first one was done |
| A crash in the service | No inspection and no receipt. The same command works afterwards |
| The job is someone else's now | The sender still gets the receipt: id, outcome and the revision of then. The new owner gets nothing |
| The membership has ended | `not_allowed` |

The one about someone else's job differs from `submissions.py`, where a receipt goes away with the job. Fieldroom's has nothing private in it.
The two stores don't know each other, so one command must not be sent through both.

### What a review found

Three mistakes in the consumer, and none in the server's part. Each was reproduced with a test that failed, the first two
also with the real server:

| | Before | Now |
|---|---|---|
| Another account or workspace, with the same client | An old draft could be opened again for a record with the same id, with the answers of whoever wrote it, and sent in the new account's name | A draft has its workspace and account. It can't be opened, sent or asked about for another one, or while nobody is known |
| An answer is lost, a supervisor opens the job again, and the draft is opened again | A new command, and **a second inspection** | Refused, until the first command has an answer. Sending it again gives the first receipt |
| Any JSON with status 200 | Taken for a receipt | It needs the id of this command, `accepted`, and a revision or `null`. Anything else is uncertain, and only the same command may follow |

Close to the second one: a lost command that's sent again can be refused with `not_signed_in` or `not_allowed` before the
server looks for its receipt. That says nothing about the first time, so it stays uncertain now.

What's left: the consumer stores nothing, so it doesn't stop somebody from opening the same action anew with an empty form.
And it only knows of another account after `sync()`, because a command doesn't say whose it is.

**Offline is off.** Receipts are one part of what it needs. What a device keeps, for how long, and what happens to work that
was done after a permission ended weren't looked at.

## What it's worth

The control is [direct.py](../examples/inspections/fieldwork/tests/direct.py): the same action in plain Django. Both run with the
same site, consumer and project code, and give the same manifest, errors and receipt.

| | With Engineroom | Plain Django |
|---|---|---|
| Declaration of the resource, lines | 37 | 34 |
| Adapter, lines, once for all operations | 68 | None |
| The site: sign-in, workspace, gate and locks, lines | 41 | The same 41 |
| Fields of the form declared again | 0 | 0 |
| Named again: key, version, form | Yes | Yes, but there's nothing to repeat |
| Policy named again | Yes, for the buttons | Yes, for the buttons |
| Scope and restriction put together again | Yes | Yes |
| Queries: manifest, for 0, 1 and 50 jobs | 2, 2, 2 | 2, 2, 2 |
| Queries: snapshot, for 0, 1 and 50 jobs | 3, 3, 3 | 3, 3, 3 |
| Queries: a mistake, a stale one, the same again | 7, 7, 6 | 7, 7, 6 |
| Queries: saved | 18 | 17 |
| The form is checked | 2 times | 1 time |
| The model is checked, and the service called | Once each | Once each |

Lines are without blank ones and comments. Savepoints aren't counted, and SQLite and PostgreSQL gave the same numbers. The
consumer has 313 lines with everything, and isn't part of either.

**In order, for one that's saved:** the user of the token; the locks on the user and the membership, and the gate; the receipt;
the lock on the job, then the scope, the policy, the version and the revision; Fieldroom's check of the form. Then
`execute()` finds the job once more, asks the policy and checks the form again. The service takes its locks, looks at the
scope, revision and policy, checks the model and saves. Last, Fieldroom reads the new revision and writes the receipt.

The one more query and form check, of about 30 microseconds, are what `execute()` does because it believes nobody. They stay.

| What a developer changes | With Engineroom | Plain Django |
|---|---|---|
| A choice or rule in the form | Both have it | Both have it |
| `may_inspect()` itself | Both have it | Both have it |
| A new private column | In neither | In neither |
| Another policy **at the operation**, or a narrower exposure | Still offered, and refused when it's sent | **Still offered, and saved** |

The last line is all that Engineroom adds here, besides its log. Fieldroom already has a list of fields, a policy for each
record, versions, a lock and the comparison of revisions.

```shell
python manage.py test fieldwork.tests.measure_fieldroom --settings config.fieldwork_settings
```

## Decision

**Direct Django is simpler for this use case.** The Fieldroom resource needs the queryset, the form class and the policy, and
an exposure gives none of them. What's left for it is one call, for 68 more lines. A project whose only client is Fieldroom
should call its service.

Engineroom is worth it here when the operation already has other interfaces, as in this example, and its definition can
change: another policy, a restriction, a version. Then `execute()` keeps an interface that nobody thought of from
saving what the others refuse. A second operation for Fieldroom is one more `offer()`.

**The core doesn't change:**

- **A label for operations:** milestone 3 wanted to wait for Fieldroom. Fieldroom has its own place for it, and takes the
  words from the catalog. That isn't enough reason.
- **A description without a record:** Fieldroom wouldn't use it.
- **The queryset of an exposure** is what came closest. Backroom wanted it in milestone 2, and now Fieldroom does. Both put
  the scope and the restriction together again, in one line, and a test compares the lists. A third time, or a restriction
  that somebody forgets, would be the reason.

### Next, in Fieldroom's repository

> **Let a resource show a property of its model.** `fields` takes only columns, so a work order whose equipment is another
> table can't say which equipment it is. Let a project name a property together with its kind and label, for example
> `Computed("asset_label", kind="text", label="Equipment")`. The protocol doesn't need to change: a field is a key, a kind and
> a label. Keep the checks for everything that isn't declared like this. To reproduce it, use
> [`test_a_property_cannot_be_a_field`](../examples/inspections/fieldwork/tests/test_limits.py), which gets `fieldroom.E006`. It's
> done when that resource shows the label, with as many queries for 50 records as for one.

Smaller, for the same repository: a hook before the record is locked, or at least a warning about the order of locks; who
may hear of one resource; and a check that refuses a required choice without options.

## Checks

| | |
|---|---|
| The example with Fieldroom, on PostgreSQL | 390 tests, none skipped. 85 of them are new |
| The same on SQLite | The same tests. 41 are skipped, because SQLite has no row locks |
| Python 3.12, 3.13 and 3.14, each with Django 5.2, 6.0 and 6.1, on SQLite | Passed |
| The example without Fieldroom, on PostgreSQL | 305, none skipped |
| Backroom and Frontroom, on PostgreSQL | 271, none skipped |
| The wheel in an empty project, missing migrations, Ruff, `git diff --check` | Passed |

To see whether the tests notice, 20 checks of the adapter, the site and the consumer were taken out or changed one at a time.
Three weren't noticed at first. After the review it was 9 more in the consumer, and one wasn't noticed. All four have tests
now, and all are noticed.

**Not done:** Fieldroom with other versions of Python and Django than those above, its own test suite, and anything on a
device or a Mac. The brief asks to read the repository's instructions, and there are none besides the README and these reports.

## Not proven

- **Fieldroom's app.** The consumer was written from the protocol's documentation, by whoever wrote the adapter too.
- **Signing in.** The tokens are made up and only work with `DEBUG`.
- **A technician's day.** Without the equipment's name in the list, nobody could use this.
- **A form that cleans its answers twice.** `execute()` gets what Fieldroom has cleaned, and cleans it again. That's the same
  for the types that both know, and wouldn't be for a form whose `clean()` changes a value each time.
- **More than 250 jobs.** Fieldroom refuses those. Engineroom has pages.
- **Languages**, as before.
