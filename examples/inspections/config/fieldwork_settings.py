"""
The same example with Fieldroom, which is optional. Nothing in ``settings.py`` knows of it. The
package is in the dependency group "fieldroom"::

    python manage.py runserver --settings config.fieldwork_settings
"""

import os

from .settings import *  # noqa: F403
from .settings import BASE_DIR, DATABASES, INSTALLED_APPS

INSTALLED_APPS = [*INSTALLED_APPS, "fieldroom", "fieldwork"]
ROOT_URLCONF = "config.fieldwork_urls"

# A database of its own, so that the other one never gets the table with Fieldroom's receipts.
if DATABASES["default"]["ENGINE"].endswith("sqlite3"):
    DATABASES["default"]["NAME"] = os.environ.get(
        "SQLITE_PATH", BASE_DIR / "fieldwork.sqlite3"
    )
else:
    DATABASES["default"]["NAME"] = os.environ.get("PGDATABASE", "engineroom_fieldwork")

FIELDROOM_SITE = "fieldwork.site.Site"
# Whoever knows one of these is let in, so they only work with DEBUG. The people are those of
# "explore_demo setup".
FIELDROOM_DEVELOPMENT_TOKENS = {
    "development-technician": "explorer-technician",
    "development-south": "explorer-south-technician",
    "development-visitor": "explorer-visitor",
}
# Where each token is for. A request can't choose.
FIELDWORK_WORKSPACES = {
    "development-technician": "north",
    "development-south": "south",
    "development-visitor": "north",
}
