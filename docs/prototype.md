# The prototype: milestones 0 and 1

28 December 2026, for revision 0.2 of the design. Two callers in plain Django, the core package, and the same two
callers with it. A partner's system and a device use the core too, in tests. Nothing here is stable yet.
[Milestone 1A](milestone-1a.md) came after this, and has some of what's missing below.

## Before and after

The [example](../examples/inspections) has one operation, inspecting a work order, for staff and for contractors.
[before.py](../examples/inspections/workorders/before.py) is plain Django and
[after.py](../examples/inspections/workorders/after.py) uses Engineroom. They use the same templates, and
[the same tests](../examples/inspections/workorders/tests/test_browser.py) run against both.

**Django already shares** the scoped queryset, the policy, the form and the service. Engineroom adds nothing to
those four. Since revision 0.2 they do take its `CallContext`, so `before.py` makes one as well: see below.

| What each caller in `before.py` repeats | With Engineroom |
|---|---|
| Compare the revision before asking the policy, or "someone was first" looks like "you can't" | `execute()` |
| Ask the policy for the button, again for the page, and again when it's sent | `get()`, `list()` and `execute()` |
| Turn four kinds of refusal by the service into something to show | One outcome with a status |
| Which filter comes on top of the scope, for the list and for the page | `restrict`, once for each exposure |
| Give the template a whole model, and trust it to show only some of it | Only the fields that are exposed |

**Different on purpose**, and still in the callers: who may open the pages at all, templates, columns, messages,
redirects and status codes.

### Is it less code?

No. Without blank lines and comments:

| | Lines |
|---|---|
| `before.py` | 151 |
| `after.py` | 92 |
| `operations.py`, which `after.py` needs | 74, of which 8 are for partners |

So it's 151 against 158 for the same pages. The two inspection views in `before.py` are nearly the same, and sharing
them in a function would take off about 45 lines more. For two browser pages in one project, that function is the
better choice. What it can't give is the description of the inputs, versions, a list of fields that doesn't grow
with the model, and one place that says which kind of caller gets what.

The part that partners and devices need is mostly not in Engineroom. Who they are, what's in their contract and
whether a grant is valid are the project's: `models.py`, `policies.py` and `identities.py` of the example grew from
130 lines to 323, mostly for them. Engineroom refuses the wrong kind of caller, carries both identities to the
service, and logs them.

## Public surface

Everything that `engineroom` exports:

| | |
|---|---|
| `Engine()` | `.register(resource_class)`, also as a decorator, and `.expose(name, resource, actors, fields, delegated, operations, filters, restrict)`. Mistakes are `ImproperlyConfigured` when the module is loaded |
| `ModelResource` | `key`, `model`, `fields`, `revision_field`, `ordering`, `page_size`, `max_page_size`, `scope(ctx)`, `get_form_kwargs(ctx, operation, record)` |
| `@operation` | `key`, `version`, `allowed`, `form`, `conflict` |
| `ActorRef` | `kind`, `issuer`, `key`: strings that aren't empty |
| `CallContext` | `actor`, `workspace`, `correlation_id`, `on_behalf_of`, `grant_id`, `expected_revision`, `is_delegated` |
| `Outcome` | `status`, `ok`, `record`, `errors`, `form`, and since [milestone 1B](milestone-1b.md) `result` |
| `Status` | `ok`, `invalid`, `unavailable`, `forbidden`, `conflict`, `unsupported_version` |

An exposure, from `engine.expose()`, has the four calls of the design:

| | Returns |
|---|---|
| `describe(ctx)` | A `dict` for JSON, or `None` if the actor can't see any record |
| `list(ctx, filters, page, page_size)` | A Django `Page` of records. `ValidationError` for a filter or page that can't be |
| `get(ctx, record_id)` | A record with `id`, `revision`, `fields` and `operations`, or `None` |
| `execute(ctx, record_id, operation, version, expected_revision, data)` | An `Outcome`. Since [milestone 1B](milestone-1b.md) it also takes `include_record` |

## What changed for revision 0.2

| In the first version | Now |
|---|---|
| `Context(actor=user, workspace=workspace)` | `CallContext`, with an `ActorRef` and the key of the workspace |
| A correlation id was made up if there was none | The caller has to give one |
| `allowed(actor, record)` | `allowed(ctx, record)`, because a grant matters too |
| `expose()` was for everyone | `actors=` is required. Delegated calls need an exposure with `delegated=True` |
| Nothing was logged | Every decision by `execute()` goes to the log `engineroom` |
| In the example: `visible_to(user, workspace)`, and services with `actor` and `workspace` | `visible_to(context)`, and services with `context` |

There are no aliases for the old names, since nothing was released. The forms, the templates and the rules for
people are the same. Of their tests, only the way in which they say who's calling had to change.

## Who's calling

Tested, with identities that the example keeps in its own tables:

| | |
|---|---|
| A client by itself | Reads the public status of what's in its contract, and can't use what's for users, also not by naming a user |
| A client for a user | Needs a live grant for these two, this workspace, this operation and this asset. It never gets more than the client and the user each have. Both are saved with the request, and logged |
| A device | Reports a fault of the asset that it's on, and of nothing else |
| The same key with another issuer, or of another kind | Someone else |
| Revoked, expired, switched off, gone or moved after the offer | Refused by `execute()`, and by the service when it's called directly |

The service request and the fault were only in the tests then. Since milestone 1A they're in the example, in
[maintenance.py](../examples/inspections/workorders/maintenance.py). To see
whether the tests notice a missing check, 17 checks were taken out one at a time. The first round found one that
nothing tested: without it, a client could have inspected a work order that's assigned to nobody. That has a test
now, and removing any of the 17 fails.

## Where the design left a choice

- **An exposure names the kinds of actors**, which isn't in the design's example of `expose()`. The design wants
  unknown kinds to be denied by default. If only `scope()` did that, a resource that forgets to look at the kind
  would let in client 7 as user 7. In the same way, one that forgets about grants never sees a delegated call.
- **Services depend on `CallContext`**, as the design has them. They can still be called from anywhere, but not
  without a package that has this class. That's the price of having both identities in the service.
- **Half a delegation can't be made:** `on_behalf_of` and `grant_id` go together. A chain can't be written down.
- **Services raise what Django has:** `ValidationError`, `PermissionDenied`, and the model's `DoesNotExist`. Only a
  conflict has no exception in Django, so the operation names the project's own with `conflict=`.
- **A service has to undo its own work before it raises**, which `@transaction.atomic` does. Engineroom opens no
  transaction. It turns the exception into an outcome, so a transaction around it goes on and commits.
- **The revision is compared twice.** `execute()` does it before the policy, for the right message. The service does
  it with the row locked, and that's the one that counts. No revision at all is a conflict too.
- **What the service returns isn't passed on.** The outcome has the record as it is now, with the exposed fields, or
  nothing if the actor can't see it any more. [Milestone 1B](milestone-1b.md) changed that: it's in `result`.
- **A crash isn't an outcome.** It goes on as an exception, so that Django reports it, with the operation and the
  correlation id added to its traceback. The interface shows that id.
- **Inputs are looked up by the exact class of the field.** To Python, `DecimalField` is an `IntegerField`, and a
  client would be told the wrong thing. Any other field is refused when the project starts.
- **Old versions keep working** for as long as the resource has them, and only the newest is offered.

## Checks

All of it is in `tox`, and passed on 28 December 2026:

| | |
|---|---|
| Python 3.12, 3.13 and 3.14, each with Django 5.2.20, 6.0.11 and 6.1.4 | 74 tests of the package and 79 of the example on SQLite, and no missing migrations |
| PostgreSQL 16, with Python 3.13 and Django 6.1.4 | All 83 tests of the example. Four of them have transactions at the same time |
| The wheel, with Python 3.13 and Django 6.1.4, and by hand with 3.12 and 5.2.20 | Built by itself and installed in an empty project with only Django. It can be imported before there are settings |
| Ruff | Style, and its rules for Django and security |

The concurrency tests hold one transaction open until the other waits for its lock. Without
`select_for_update()` in the service all four fail, and the database constraint still stops the second inspection.

SQLite has no row locks, so those four are skipped there. The example has its transactions start as writers, and
that wasn't tested with two at once.

## The other projects

Read, and neither installed nor run:

| | Revision | |
|---|---|---|
| Backroom | `d3ed156`, version 0.1.0b9 | The one that the design links to. Its row and object actions can return any response, so a link to a form of our own still fits |
| Frontroom | `4f14425` | Newer than the one in the design. `get_records(value, request)`, `get_form(value, request, data, files)` and `ValidationError` from `save()` are still as the design describes |
| Fieldroom | `a256670` | Only its design so far, so there's nothing to connect to |

## Not proven yet

- **That it earns its place.** Both callers are Django views in one project. See above.
- **Backroom and Frontroom.** Frontroom validates the form before it calls `save()`, and `execute()` would do that
  again. That's safe, but the form is built twice.
- **Clients that aren't browsers.** The technician's exposure is only used in tests. There's no HTTP, no queue, no
  receipt, and a retry after a lost response gets a conflict.
- **Revoking at the very same moment.** The service looks at the grant when it has locked the asset, and doesn't lock
  the grant. One that's revoked between that and the commit still counts.
- **Partners and devices for real:** signing in, credentials, HTTP, receipts, sending the same event twice and late
  events. That's milestone 1A. Now a device that sends a fault twice gets two requests.
- **Keeping the log.** It goes through Python's logging, where a project has to pick it up. Reading isn't logged.
- **The third result**, "Unable to access", on every interface. [Milestone 3](milestone-3.md) shows it with a
  generic client, and only in its tests.
- **An empty inbox.** `describe()` gives nothing to a technician without any jobs today, the same as to a stranger.
  An app that builds its screens from it may need to tell those apart. [Milestone 3](milestone-3.md) has the project
  decide that.
- **Labels of choices.** `status` is a code in the record, and a browser wants the label. The example adds a
  property for it.
- **`restrict` across a many-to-many** can find a record twice. The scope then needs an `Exists()`.
- The public form for maintenance requests is not there, since no operation is shared with it.
