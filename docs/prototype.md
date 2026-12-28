# The prototype: milestones 0 and 1

28 December 2026. Two callers in plain Django, the core package, and the same two callers with it. Nothing here is
stable yet.

## Before and after

The [example](../examples/inspections) has one operation, inspecting a work order, for staff and for contractors.
[before.py](../examples/inspections/workorders/before.py) is plain Django and
[after.py](../examples/inspections/workorders/after.py) uses Engineroom. They use the same templates, and
[the same tests](../examples/inspections/workorders/tests/test_browser.py) run against both.

**Django already shares** the scoped queryset, the policy, the form and the service. Engineroom didn't change any
of those four, and none of them imports it.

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

Not here. Without blank lines and comments:

| | Lines |
|---|---|
| `before.py` | 148 |
| `after.py` | 87 |
| `operations.py`, which `after.py` needs | 63 |

So it's 148 against 150. The two inspection views in `before.py` are nearly the same, and sharing them in a
function would take off about 45 lines more. For two browser pages in one project, that function is the better
choice. What it can't give is the description of the inputs, versions, and a list of fields that doesn't grow with
the model. Those only start to matter with a caller that isn't a Django view, which is milestone 3.

## Public surface

Everything that `engineroom` exports:

| | |
|---|---|
| `Engine()` | `.register(resource_class)`, also as a decorator, and `.expose(name, resource, fields, operations, filters, restrict)`. Mistakes are `ImproperlyConfigured` when the module is loaded |
| `ModelResource` | `key`, `model`, `fields`, `revision_field`, `ordering`, `page_size`, `max_page_size`, `scope(ctx)`, `get_form_kwargs(ctx, operation, record)` |
| `@operation` | `key`, `version`, `allowed`, `form`, `conflict` |
| `Context` | `actor`, `workspace`, `correlation_id`, `expected_revision` |
| `Outcome` | `status`, `ok`, `record`, `errors`, `form` |
| `Status` | `ok`, `invalid`, `unavailable`, `forbidden`, `conflict`, `unsupported_version` |

An exposure, from `engine.expose()`, has the four calls of the design:

| | Returns |
|---|---|
| `describe(ctx)` | A `dict` for JSON, or `None` if the actor can't see any record |
| `list(ctx, filters, page, page_size)` | A Django `Page` of records. `ValidationError` for a filter or page that can't be |
| `get(ctx, record_id)` | A record with `id`, `revision`, `fields` and `operations`, or `None` |
| `execute(ctx, record_id, operation, version, expected_revision, data)` | An `Outcome` |

## Where the design left a choice

- **The policy is called with the actor and the record**, `may_inspect(actor, work_order)`, and not with the
  context. That way the service calls the very same function, without knowing of Engineroom.
- **Services raise what Django has:** `ValidationError`, `PermissionDenied`, and the model's `DoesNotExist`. Only a
  conflict has no exception in Django, so the operation names the project's own with `conflict=`.
- **A service has to undo its own work before it raises**, which `@transaction.atomic` does. Engineroom opens no
  transaction. It turns the exception into an outcome, so a transaction around it goes on and commits.
- **The revision is compared twice.** `execute()` does it before the policy, for the right message. The service does
  it with the row locked, and that's the one that counts. No revision at all is a conflict too.
- **What the service returns isn't passed on.** The outcome has the record as it is now, with the exposed fields, or
  nothing if the actor can't see it any more.
- **A crash isn't an outcome.** It goes on as an exception, so that Django reports it, with the operation and the
  correlation id added to its traceback. The interface shows that id.
- **Inputs are looked up by the exact class of the field.** To Python, `DecimalField` is an `IntegerField`, and a
  client would be told the wrong thing. Any other field is refused when the project starts.
- **Old versions keep working** for as long as the resource has them, and only the newest is offered.

## Checks

All of it is in `tox`, and passed on 28 December 2026:

| | |
|---|---|
| Python 3.12, 3.13 and 3.14, each with Django 5.2.20, 6.0.11 and 6.1.4 | 62 tests of the package and 53 of the example on SQLite, and no missing migrations |
| PostgreSQL 16, with Python 3.13 and Django 6.1.4 | All 57 tests of the example. Four of them have transactions at the same time |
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
- **The third result**, "Unable to access", on every interface. That's the demonstration of milestone 3.
- **An empty inbox.** `describe()` gives nothing to a technician without any jobs today, the same as to a stranger.
  An app that builds its screens from it may need to tell those apart.
- **Labels of choices.** `status` is a code in the record, and a browser wants the label. The example adds a
  property for it.
- **`restrict` across a many-to-many** can find a record twice. The scope then needs an `Exists()`.
- The public form for maintenance requests is not there, since no operation is shared with it.
