"""
Jobs of the contractor who's looking, on a Wagtail page. An editor chooses the page and the
workspace. Who sees which jobs there, and may inspect them, is decided for every request.
"""

from contextlib import suppress

from django import forms
from django.core.exceptions import ValidationError
from frontroom.datablocks import DataBlock
from wagtail import blocks
from workorders.identities import context_for
from workorders.models import Workspace
from workorders.operations import contractor

from .forms import InspectionForm
from .workspaces import contractor_workspace


def workspace_choices():
    return Workspace.objects.order_by("name").values_list("slug", "name")


def get_ctx(value, request):
    """
    Who's asking, or ``None`` for anyone who isn't a contractor in this workspace. Kept for this
    request, because Frontroom asks several times. The service looks again before it writes.
    """
    if request is None:
        return None
    known = request.__dict__.setdefault("_contractor_ctx", {})
    slug = value["workspace"]
    if slug not in known:
        workspace = contractor_workspace(request, slug)
        known[slug] = workspace and context_for(request, workspace)
    return known[slug]


class PageFilter(forms.Form):
    """Frontroom keeps this apart for each block, as it does for a search."""

    page = forms.IntegerField(min_value=1, required=False)


class JobsBlock(DataBlock):
    heading = blocks.CharBlock(default="Your jobs", max_length=100)
    workspace = blocks.ChoiceBlock(choices=workspace_choices)

    def get_records(self, value, request, page=1):
        """A page of records with the fields of the exposure, and never a queryset."""
        ctx = get_ctx(value, request)
        return contractor.list(ctx, page=page) if ctx else []

    def get_form(self, value, request, data=None, files=None):
        form = super().get_form(value, request, data, files)
        form.ctx = get_ctx(value, request)
        return form

    def get_context(self, value, parent_context=None):
        context = super().get_context(value, parent_context)
        request = context.get("request")
        form, filters = context["form"], context["filters"]
        page = filters.is_valid() and filters.cleaned_data["page"]
        if form.ctx and page and page > 1:
            # If there's no such page, it stays the first.
            with suppress(ValidationError):
                context["records"] = self.get_records(value, request, page)
        # As it is now, also after a refusal.
        job = form.job_id and form.ctx and contractor.get(form.ctx, form.job_id)
        context.update(
            is_contractor=form.ctx is not None,
            job=job,
            changed=bool(job) and form.is_bound and form.revision != job.revision,
        )
        return context

    class Meta:
        icon = "clipboard-list"
        label = "Jobs of a contractor"
        description = "Everyone sees only their own, after they've signed in."
        template = "rooms/blocks/jobs.html"
        filter_class = PageFilter
        form_class = InspectionForm
