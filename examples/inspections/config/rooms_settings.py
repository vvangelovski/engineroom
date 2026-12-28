"""
The same example with Backroom and Frontroom, which are optional. Nothing in ``settings.py``
knows of them. The packages are in the dependency group "rooms"::

    python manage.py runserver --settings config.rooms_settings
"""

import os

from .settings import *  # noqa: F403
from .settings import BASE_DIR, DATABASES, MIDDLEWARE

INSTALLED_APPS = [
    # The order matters: the templates of the first ones win.
    "rooms",
    "workorders",
    "frontroom",
    "backroom",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "wagtail.users",
    "wagtail.snippets",
    "wagtail.documents",
    "wagtail.images",
    "wagtail.search",
    "wagtail.admin",
    "wagtail",
    "modelcluster",
    "taggit",
]
MIDDLEWARE = [*MIDDLEWARE, "django.middleware.clickjacking.XFrameOptionsMiddleware"]
ROOT_URLCONF = "config.rooms_urls"
STATIC_URL = "/static/"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

# A database of its own, so that the other one never gets the tables of these packages.
if DATABASES["default"]["ENGINE"].endswith("sqlite3"):
    DATABASES["default"]["NAME"] = os.environ.get(
        "SQLITE_PATH", BASE_DIR / "rooms.sqlite3"
    )
else:
    DATABASES["default"]["NAME"] = os.environ.get("PGDATABASE", "engineroom_rooms")

WAGTAIL_SITE_NAME = "Inspections"
WAGTAILADMIN_BASE_URL = "http://localhost:8000"
# Both ask other servers from the browser.
WAGTAIL_ENABLE_UPDATE_CHECK = False
WAGTAIL_GRAVATAR_PROVIDER_URL = None
FRONTROOM = {"DATA_LABEL": "Work orders"}
BACKROOM = {"STYLES": ["frontroom/backroom-theme.css", "/look.css"]}
