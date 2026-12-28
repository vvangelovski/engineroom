# Milestone 2: one inspection through Backroom and Frontroom

28 December 2026, from `17d2411` on main, the merge of PR 3. A supervisor inspects a job in Backroom, and its contractor
inspects the same job on a Wagtail page. The first valid one counts. The other hears why theirs doesn't.

**Decision: the execution contract stays as it is.** Nothing in `src/engineroom` was changed for this. See
[the end](#decision).

| The supervisor was first, in Backroom | The contractor hears it on the website, and keeps the notes |
|---|---|
| ![Backroom's list after the inspection was recorded](images/milestone-2-backroom.webp) | ![The form on the website, refused because the job has changed](images/milestone-2-website.webp) |

## Try it

The optional part is [rooms](../examples/inspections/rooms), with settings and URLs of its own. It needs Python 3.12 or
newer, and pip 25.1 or newer for `--group`.

```shell
pip install -e . --group rooms
cd examples/inspections
export DJANGO_SETTINGS_MODULE=config.rooms_settings
python manage.py migrate
python manage.py demo_rooms
python manage.py runserver
```

This uses SQLite, in `rooms.sqlite3`. For PostgreSQL, make a database `engineroom_rooms`, set `DATABASE=postgres` and the
`PG*` variables, and do the same.

| Sign in as, with the password `demo` | Where | What |
|---|---|---|
| `supervisor` | http://localhost:8000/data/workorders/workorder/ | All jobs in North, each with a button *Inspect* |
| `contractor` | http://localhost:8000/jobs/ | Only their own, the Lift |
| `dispatcher` | http://localhost:8000/data/workorders/workorder/ | The same list without a button |
| `south-supervisor` | http://localhost:8000/data/workorders/workorder/ | Another workspace |
| `editor` | http://localhost:8000/cms/ | The page itself, and no jobs |

Sign in at http://localhost:8000/login/, with a browser profile or private window for each. To see the conflict, open the
Lift as `supervisor` and as `contractor`, and send both. All people and jobs are made up. The two older versions are
still at `/before/` and `/after/`.

### Versions

| | |
|---|---|
| Django 5.2.20, Wagtail 8.1.1, Backroom 0.1.0b9, Frontroom `2dd068bbc96d5973d8e45c1cd35cc7d2bf21e774` | The combination that Roomkit recorded as RC-3, without a substitution. They're pinned in the dependency group `rooms`. What they bring along isn't |
| Python 3.13.18 | RC-3 has 3.12 |
| PostgreSQL 16.16, SQLite 3.55 | |

## What came first: a gap in the service

Milestone 1B noted that a page could still save an inspection for someone whose membership ended at that very moment.
A new test showed it on PostgreSQL for all four older pages, before the service was changed: the change to the membership
didn't make the write wait, or the other way around.

**A permission is final once its rows are locked.** `services.lock()` now begins with `lock_authority()`: the user, the
membership, then the work order. Only then does it look at the scope, the revision and the policy.

| | |
|---|---|
| The permission is taken away first | The write waits, looks again and is refused. Nothing is saved |
| The write has its locks first | The change waits until the inspection is saved. The next attempt is refused |
| The write waits for the job itself | Its permission is already final, so the change waits too |
| The job goes to someone else first | The same answer as for a job that isn't there. Nobody hears who has it now |

`assign()` and `review()` use the same lock, so they have it as well. `submit_inspection()` had it before, and keeps its
receipts and its retries. It now takes these two rows twice, which costs two queries. The fix is a commit of its own.

The same table with `is_staff` or Backroom's permission instead of the membership isn't true: see
[what's left](#not-proven).

## The two adapters

| | Backroom | Frontroom |
|---|---|---|
| Opens the form | A row or object action that redirects to a view of the `ModelAdmin` | A link that names the block and the job |
| Who gets in | `is_staff`, the permission to view work orders, and a role in the office | Whoever is a contractor in the workspace of the block |
| Workspace | Chosen by the person, kept in the session and checked for every request | Chosen by the editor of the page, who gets no access by that |
| List | A real queryset, so it's `visible_to()` | `contractor.list()`: records, and never a model |
| Calls `execute()` | Our own view, once | `form.save()`, after Frontroom has checked the form |
| Refused | 409, 422, 403 or 404 | Always 422, which is Frontroom's. The text tells them apart |
| Success | Redirect to the list with a message | Redirect to the block, which says thanks |
| Python, without blank lines and comments | 97 | 121 for the block, the form and the page. Both use 30 more for workspaces |

**Shared, and in one place:** the inputs, who may inspect, the scope, the exposures, the revision, the locks, the service
and what each refusal means. The Backroom view even shares its function with `after.py`.

**Local, and it stays there:** getting in, choosing the workspace, templates, words, status codes, redirects, and which
job is open. Each adapter makes the `CallContext` from its own request, and no form has a say in it.

### What we found out

- **An admin wants a queryset.** An exposure has only records, so the `ModelAdmin` uses `visible_to()` and
  `may_inspect()` directly for the list and its buttons. Both are the ones that the exposure uses, and
  `execute()` decides in the end. But a `restrict` on the staff exposure wouldn't reach this list. There's none now.
- **A form that's refused by Frontroom never gets to the operation**, so nobody compares its revision. With a mistake and
  an old revision at once, the page could have put the new revision in the form without a word. The block compares it
  itself. The older `after.py` had a tiny version of this: a change between the check and the answer. That's fixed too.
- **The answers have a prefix** in the block, `answer-`. The job, the revision, the block and the token are beside them.
  `execute()` gets only the declared inputs.
- **A page editor decides where, and not who.** The block of another workspace shows nothing to someone who doesn't
  belong there, and refuses what they send.

## How often a form is checked

For one inspection, with a page that has the block twice. SQLite and PostgreSQL gave the same numbers. Savepoints aren't
counted.

| | Forms with answers | `clean()` | Checks of the model | Service | Queries |
|---|---|---|---|---|---|
| Engineroom's page: opened | 0 | 0 | 0 | 0 | 4 |
| A mistake | 1 | 1 | 0 | 0 | 5 |
| Saved | 1 | 1 | 1 | 1 | 12 |
| Backroom: opened | 0 | 0 | 0 | 0 | 6 |
| A mistake | 1 | 1 | 0 | 0 | 7 |
| Saved | 1 | 1 | 1 | 1 | 14 |
| Frontroom: opened | 0 | 0 | 0 | 0 | 23 |
| A mistake | 1 | 1 | 0 | 0 | 23 |
| Saved | **2** | **2** | 1 | 1 | 22 |

- **Transport:** Frontroom checks the form to decide whether to call `save()`. A mistake ends there.
- **Operation:** `execute()` makes a form of its own from what was sent, because it can't believe anyone that it's valid.
- **Domain:** the service checks the model, for callers without any form.

So the repetition is one more form, when it's saved. It takes about 42 microseconds here and **no query**. The five
types of input that Engineroom allows need none. A project that looks up choices in `get_form_kwargs()` would pay for
those twice. The validators have no side effects, so twice is only slower.

Most of Frontroom's 23 queries are the page of Wagtail and the two lists. Frontroom asks each block for its records twice,
once to show them and once for the form. Every block looked up the workspace four times at first, for 28 queries. It's
kept for the request now.

### Before and after the fix of the locks

| Queries for one inspection that's saved | `17d2411` | Now |
|---|---|---|
| `before.py`, staff and contractor | 10 | 12 |
| `after.py`, staff and contractor | 11 | 12 |
| From the field, first time and repeated | 12 and 4 | 14 and 4 |

Two for the locks. `after.py` gave one back, since it doesn't read the record any more before it redirects.

```shell
python manage.py test rooms.tests.measure_forms
```

## Evidence

In [the tests of the optional part](../examples/inspections/rooms/tests), unless it says `workorders`.

| | Shown by |
|---|---|
| I01 | `workorders`: `test_browser`, and all of `tox`, which installs none of the packages. `tests/clean_install.py` fails if the wheel brings anything but Django |
| I02 | `test_backroom`: `test_an_inspection`, everything under "Who gets in", `test_nothing_can_be_edited_by_hand`, `test_a_choice_is_checked_every_time` |
| I03 | `test_jobs_page`: `test_only_their_own_jobs`, and everything under "Who gets in" |
| I04 | `test_a_repair_without_notes` in `test_backroom`, `test_a_repair_without_notes_stays_in_its_block` in `test_jobs_page` |
| I05 | `test_an_inspection` in both |
| I06 | `test_races`: `OneAfterTheOtherTests` |
| I07 | `test_races`: `AtOnceTests`. PostgreSQL only |
| I08 | `test_races`: `RevokingTests`. `workorders`: `test_revoking_inspections`, for the older pages. PostgreSQL only |
| I09 | `test_jobs_page`: `test_a_repair_without_notes_stays_in_its_block`, `test_a_mistake_next_to_a_form_that_is_open`, `test_a_preview_saves_nothing` |
| I10 | `test_jobs_page`: `test_the_result_goes_nowhere` |
| I11 | `workorders`: `test_partner_api`, `test_devices`, `test_receipts`, `test_replay`, `test_submissions` |

**I07** opens both pages, reads their forms from the HTML, and sends them with two sessions and two connections to the
real addresses. They meet after both were told that it's allowed and before either has a lock. The test takes either as
the winner, and then looks at what's stored. Another one has each of them win in turn.

That's Django's test client, without a browser. **A real browser** was used separately:
[walkthrough.cjs](../examples/inspections/rooms/tests/walkthrough.cjs) opens two windows in Chromium, makes a mistake on the
website, sends the one from Backroom first and then the other, on PostgreSQL. The pictures above are from there. It has
one order, and no race. It needs a server with a new demo, and Playwright for Node:

```shell
node rooms/tests/walkthrough.cjs http://localhost:8000 FOLDER_FOR_PICTURES
```

### Checks

```shell
PGHOST=localhost PGPORT=5433 PGUSER=postgres tox
DATABASE=postgres PGHOST=localhost PGPORT=5433 PGUSER=postgres tox -e rooms
```

On 28 December 2026, before any change and at the end:

| | Before | Now |
|---|---|---|
| Python 3.12, 3.13 and 3.14, each with Django 5.2, 6.0 and 6.1, on SQLite | 101 of the package, 207 of the example | 101 and 216 |
| Of those, skipped because SQLite has no row locks | 18 | 24 |
| PostgreSQL 16.16 with Python 3.13 and Django 6.1 | 207, none skipped | 216, none skipped |
| The optional part on PostgreSQL, together with all tests of the example | | 271, none skipped |
| The wheel in an empty project, missing migrations, Ruff | Passed | Passed |
| The optional migration on a database with the demo: back to nothing, and again | | Passed |

To see whether the tests notice, 22 checks of the two adapters were taken out one at a time. Five weren't noticed at
first, among them which exposure the block uses. They have tests now, and all are noticed. Without the new lock,
tests for every page and every change fail.

**Skipped:** SQLite has no row locks, so the tests with two transactions run on PostgreSQL only. The browser walkthrough
isn't in CI, because it needs a server and Playwright. The optional part ran with one combination of versions and Python
3.13 only. The brief names an `AGENTS.md` and a roadmap, and this repository has neither: README and the reports in
this folder were used instead.

## Adding another caller

Everything that a new interface has to write, for a kiosk where people see the names of their jobs:

```python
kiosk = engine.expose(
    name="kiosk",
    resource="jobs",
    actors=("user",),
    fields=("asset_label",),
    operations=("inspect",),
    restrict=assigned_to_actor,
)

# For every request, after the project has found out who that is
ctx = CallContext(
    actor=user_ref(request.user), workspace="north", correlation_id=str(uuid.uuid4())
)
job = kiosk.get(ctx, pk)  # Show it, and keep job.revision with the form.
outcome = kiosk.execute(
    ctx,
    pk,
    operation="inspect",
    version=1,
    expected_revision=revision_from_the_form,
    data={"result": "pass"},
    include_record=False,
)
```

Then it needs its own words for each `outcome.status`. `NewCallerTests` in `workorders` runs this.

## Decision

**Keep the execution contract as it stands.** Two interfaces with forms of their own, made by others, could use it
without a change. The one repetition costs microseconds and no query. A way to say "this is already valid" would be a
claim that `execute()` has to believe, and that's worth more than 42 microseconds.

What would change this: a form whose choices take queries, with numbers that show it.

## Not proven

- **Backroom's own access isn't final.** `is_staff` and the permission to view are looked at when the request begins. If
  they're taken away during a write, that one can still be saved. The membership and the account are what counts, and
  those are locked.
- **The role of a contractor** is a rule of the page. The policy lets in anyone who's assigned, whatever their role. So
  someone who becomes a technician during a write, and still has the job, can save that one.
- **20 forms in ten minutes** from one address is Frontroom's limit, for strangers. A company behind one address could run
  into it, and there's no setting for it.
- `?sent=…` in the address makes the block say thanks, whether or not anything was sent. That's how Frontroom does it.
- Someone who was signed out while typing gets a link to sign in, and their notes are gone.
- One page has all jobs, also those that are done, 25 at a time and the earliest first.
- A public site: this has settings for your own computer.
