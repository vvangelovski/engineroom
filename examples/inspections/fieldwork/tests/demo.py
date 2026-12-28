"""
Shows the walkthrough. It isn't collected with the tests, and ``test_live`` checks the same one.
``MESSAGES=1`` also prints every request and answer::

    python manage.py test fieldwork.tests.demo --settings config.fieldwork_settings
"""

import json
import os

from .walkthrough import LiveCase, walk


class Demonstration(LiveCase):
    def test_all(self):
        print(f"\nThe real django-fieldroom at {self.live_server_url}\n")
        exchanged = walk(self, self.live_server_url, print)
        if os.environ.get("MESSAGES"):
            for method, path, body, status, text in exchanged:
                print(f"\n{method} {path} {json.dumps(body) if body else ''}")
                print(status, text)
