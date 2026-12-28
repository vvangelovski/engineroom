from django.contrib import admin
from frontroom.urls import site_patterns

from . import urls

admin.site.site_header = admin.site.site_title = "Inspections"

# The pages of the example keep their addresses. Backroom is at /data/ and Wagtail's admin at
# /cms/. Wagtail answers what's left, so it comes last.
urlpatterns = [*urls.urlpatterns, *site_patterns(admin.site)]
