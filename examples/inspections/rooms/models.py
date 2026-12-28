from django.utils.cache import add_never_cache_headers
from frontroom.datablocks import DataPageMixin
from wagtail import blocks
from wagtail.admin.panels import FieldPanel
from wagtail.fields import StreamField
from wagtail.models import Page

from .blocks import JobsBlock


class JobsPage(DataPageMixin, Page):
    body = StreamField(
        [("text", blocks.RichTextBlock()), ("jobs", JobsBlock())], blank=True
    )

    content_panels = [*Page.content_panels, FieldPanel("body")]
    template = "frontroom/page.html"

    def serve(self, request, *args, **kwargs):
        """Everyone gets another page at the same address."""
        response = super().serve(request, *args, **kwargs)
        add_never_cache_headers(response)
        return response
