"""
Two callers in plain Django: staff, and contractors on the website. They share the queryset,
the policy, the form and the service. In a real project they'd be in different apps, such as
an admin and a block on a page, so each is written by itself.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import InvalidPage, Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render

from .forms import InspectionInput
from .identities import context_for
from .models import WorkOrder
from .policies import may_inspect
from .services import StaleWorkOrder, record_inspection
from .workspaces import CONTRACTORS, STAFF, get_workspace


@login_required
def staff_list(request, slug):
    workspace = get_workspace(request, slug, STAFF)
    context = context_for(request, workspace)
    orders = WorkOrder.objects.visible_to(context)
    try:
        page = Paginator(orders.order_by("due_at", "pk"), 25).page(
            request.GET.get("page", 1)
        )
    except InvalidPage:
        raise Http404 from None
    for order in page:
        order.can_inspect = may_inspect(context, order)
    return render(
        request, "workorders/staff_list.html", {"workspace": workspace, "page": page}
    )


@login_required
def staff_inspect(request, slug, pk):
    workspace = get_workspace(request, slug, STAFF)
    context = context_for(request, workspace)
    orders = WorkOrder.objects.visible_to(context)
    order = get_object_or_404(orders, pk=pk)
    form, status = InspectionInput(), 200
    if request.method == "POST":
        form = InspectionInput(request.POST)
        if request.POST.get("revision") != str(order.revision):
            status = 409
        elif not may_inspect(context, order):
            raise PermissionDenied
        elif not form.is_valid():
            status = 422
        else:
            try:
                record_inspection(
                    context=context,
                    work_order=order,
                    expected_revision=request.POST["revision"],
                    **form.cleaned_data,
                )
            except StaleWorkOrder:
                status = 409
            except WorkOrder.DoesNotExist:
                raise Http404 from None
            except ValidationError as error:
                form.add_error(None, error)
                status = 422
            else:
                messages.success(request, "Inspection recorded.")
                return redirect("before:staff_list", slug)
        if status == 409:
            order = get_object_or_404(orders, pk=pk)
    elif not may_inspect(context, order):
        raise PermissionDenied
    return render(
        request,
        "workorders/staff_inspect.html",
        {
            "order": order,
            "revision": order.revision,
            "can_inspect": may_inspect(context, order),
            "form": form,
            "changed": status == 409,
        },
        status=status,
    )


@login_required
def contractor_list(request, slug):
    workspace = get_workspace(request, slug, CONTRACTORS)
    context = context_for(request, workspace)
    orders = WorkOrder.objects.visible_to(context)
    orders = orders.filter(assigned_to=request.user)
    try:
        page = Paginator(orders.order_by("due_at", "pk"), 25).page(
            request.GET.get("page", 1)
        )
    except InvalidPage:
        raise Http404 from None
    for order in page:
        order.can_inspect = may_inspect(context, order)
    return render(
        request,
        "workorders/contractor_list.html",
        {"workspace": workspace, "page": page},
    )


@login_required
def contractor_inspect(request, slug, pk):
    workspace = get_workspace(request, slug, CONTRACTORS)
    context = context_for(request, workspace)
    orders = WorkOrder.objects.visible_to(context)
    orders = orders.filter(assigned_to=request.user)
    order = get_object_or_404(orders, pk=pk)
    form, status = InspectionInput(), 200
    if request.method == "POST":
        form = InspectionInput(request.POST)
        if request.POST.get("revision") != str(order.revision):
            status = 409
        elif not may_inspect(context, order):
            raise PermissionDenied
        elif not form.is_valid():
            status = 422
        else:
            try:
                record_inspection(
                    context=context,
                    work_order=order,
                    expected_revision=request.POST["revision"],
                    **form.cleaned_data,
                )
            except StaleWorkOrder:
                status = 409
            except WorkOrder.DoesNotExist:
                raise Http404 from None
            except ValidationError as error:
                form.add_error(None, error)
                status = 422
            else:
                messages.success(request, "Thank you, we have your inspection.")
                return redirect("before:contractor_list", slug)
        if status == 409:
            order = get_object_or_404(orders, pk=pk)
    elif not may_inspect(context, order):
        raise PermissionDenied
    return render(
        request,
        "workorders/contractor_inspect.html",
        {
            "order": order,
            "revision": order.revision,
            "can_inspect": may_inspect(context, order),
            "form": form,
            "changed": status == 409,
        },
        status=status,
    )
