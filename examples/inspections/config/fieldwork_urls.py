from django.urls import path
from fieldroom import site

from . import urls

urlpatterns = [path("fieldroom/", site.urls), *urls.urlpatterns]
