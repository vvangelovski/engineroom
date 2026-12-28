"""The same two callers with Engineroom. The templates and the responses are the same too."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import redirect, render

from engineroom import Status

from .forms import InspectionInput
from .identities import context_for
from .operations import contractor, staff
from .workspaces import CONTRACTORS, STAFF, get_workspace


def get_page(exposure, ctx, request):
    try:
        page = exposure.list(ctx, page=request.GET.get("page", 1))
    except ValidationError:
        raise Http404 from None
    page.object_list = [
        {**job.fields, "pk": job.id, "can_inspect": bool(job.operations)}
        for job in page
    ]
    return page


def inspect(request, exposure, ctx, pk, template, done):
    """A page for the operation: what an adapter for browsers would do."""
    form, status = InspectionInput(), 200
    if request.method == "POST":
        outcome = exposure.execute(
            ctx,
            pk,
            operation="inspect",
            version=1,
            expected_revision=request.POST.get("revision"),
            data={name: request.POST.get(name) for name in form.fields},
            include_record=False,
        )
        if outcome.ok:
            return done()
        if outcome.status is Status.FORBIDDEN:
            raise PermissionDenied
        form = outcome.form or InspectionInput(request.POST)
        status = {Status.CONFLICT: 409, Status.INVALID: 422}.get(outcome.status, 404)
    job = exposure.get(ctx, pk)
    if job is None or status == 404:
        raise Http404
    if status == 200 and not job.operations:
        raise PermissionDenied
    return render(
        request,
        template,
        {
            "order": job.fields,
            # After a mistake it stays what they saw. It can have changed since execute().
            "revision": request.POST["revision"] if status == 422 else job.revision,
            "can_inspect": bool(job.operations),
            "form": form,
            "changed": status == 409,
        },
        status=status,
    )


@login_required
def staff_list(request, slug):
    workspace = get_workspace(request, slug, STAFF)
    ctx = context_for(request, workspace)
    return render(
        request,
        "workorders/staff_list.html",
        {"workspace": workspace, "page": get_page(staff, ctx, request)},
    )


@login_required
def staff_inspect(request, slug, pk):
    def done():
        messages.success(request, "Inspection recorded.")
        return redirect("after:staff_list", slug)

    workspace = get_workspace(request, slug, STAFF)
    ctx = context_for(request, workspace)
    return inspect(request, staff, ctx, pk, "workorders/staff_inspect.html", done)


@login_required
def contractor_list(request, slug):
    workspace = get_workspace(request, slug, CONTRACTORS)
    ctx = context_for(request, workspace)
    return render(
        request,
        "workorders/contractor_list.html",
        {"workspace": workspace, "page": get_page(contractor, ctx, request)},
    )


@login_required
def contractor_inspect(request, slug, pk):
    def done():
        messages.success(request, "Thank you, we have your inspection.")
        return redirect("after:contractor_list", slug)

    workspace = get_workspace(request, slug, CONTRACTORS)
    ctx = context_for(request, workspace)
    return inspect(
        request, contractor, ctx, pk, "workorders/contractor_inspect.html", done
    )
