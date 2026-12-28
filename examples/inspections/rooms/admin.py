"""
Staff inspect in Backroom. Two things have to hold: Backroom's own permission to see work orders,
which only opens the door, and a role in the current workspace, which decides what's behind it.
Backroom needs a queryset, so the list asks for the same one as the operation's scope. What
can be done comes from the exposure for staff, and from the policy for a whole list of buttons.
"""

from backroom.actions import action
from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from workorders.after import inspect
from workorders.identities import context_for
from workorders.models import WorkOrder
from workorders.operations import staff
from workorders.policies import may_inspect

from .workspaces import CHOSEN, current_office, offices

LIST = "admin:workorders_workorder_changelist"


class WorkspaceForm(forms.Form):
    workspace = forms.ModelChoiceField(None, to_field_name="slug", empty_label=None)

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["workspace"].queryset = offices(user)


@admin.register(WorkOrder)
class WorkOrderAdmin(admin.ModelAdmin):
    # The fields of the exposure, and no more. Nothing of it can be edited here.
    list_display = ["asset", "due_at", "status", "assigned_to"]
    fields = list_display
    ordering = ["due_at", "pk"]
    actions = None
    row_actions = object_actions = ["inspect"]

    def get_queryset(self, request):
        workspace = current_office(request)
        if workspace is None:
            return WorkOrder.objects.none()
        orders = WorkOrder.objects.visible_to(context_for(request, workspace))
        return orders.order_by(*self.ordering)

    def has_view_permission(self, request, obj=None):
        allowed = super().has_view_permission(request, obj)
        return allowed and current_office(request) is not None

    def has_module_permission(self, request):
        return self.has_view_permission(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_inspect_permission(self, request, obj=None):
        """For the button only. The operation asks again."""
        if not self.has_view_permission(request, obj):
            return False
        ctx = context_for(request, current_office(request))
        return obj is None or may_inspect(ctx, obj)

    @action(description="Inspect", permissions=["inspect"])
    def inspect(self, request, obj):
        return redirect("admin:rooms_inspect", obj.pk)

    def get_list_links(self, request):
        links = super().get_list_links(request)
        if offices(request.user).count() > 1:
            label = f"Workspace: {current_office(request)}"
            links = [*links, (label, reverse("admin:rooms_workspace"))]
        return links

    def get_urls(self):
        view = self.admin_site.admin_view
        return [
            path("<int:pk>/inspect/", view(self.inspect_view), name="rooms_inspect"),
            path("workspace/", view(self.workspace_view), name="rooms_workspace"),
            *super().get_urls(),
        ]

    def inspect_view(self, request, pk):
        if not self.has_view_permission(request):
            raise PermissionDenied

        def done():
            messages.success(request, "Inspection recorded.")
            return redirect(LIST)

        ctx = context_for(request, current_office(request))
        return inspect(request, staff, ctx, pk, "rooms/inspect.html", done)

    def workspace_view(self, request):
        """Choose which one to work in."""
        if not self.has_view_permission(request):
            raise PermissionDenied
        form = WorkspaceForm(
            request.POST or None,
            user=request.user,
            initial={"workspace": current_office(request).slug},
        )
        if form.is_valid():
            request.session[CHOSEN] = form.cleaned_data["workspace"].slug
            return redirect(LIST)
        return TemplateResponse(
            request,
            "rooms/workspace.html",
            {"title": "Workspace", "form": form},
            status=422 if form.is_bound else 200,
        )
