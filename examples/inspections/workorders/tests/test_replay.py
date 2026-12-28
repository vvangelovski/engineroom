"""The simulator, with a process for every step and a database of its own."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.test import TransactionTestCase

FARM = Path(settings.BASE_DIR) / "print_farm"


class ReplayTests(TransactionTestCase):
    def setUp(self):
        self.env = {**os.environ, "PYTHON": sys.executable}
        if connection.vendor == "postgresql":
            name = f"{connection.settings_dict['NAME']}_replay"
            self.sql(f'CREATE DATABASE "{name}"')
            self.addCleanup(self.sql, f'DROP DATABASE "{name}"')
            self.env["PGDATABASE"] = name
        else:
            folder = tempfile.TemporaryDirectory()
            self.addCleanup(folder.cleanup)
            self.env["SQLITE_PATH"] = str(Path(folder.name) / "replay.sqlite3")

    def sql(self, statement):
        with connection.cursor() as cursor:
            cursor.execute(statement)

    def run_it(self, *command):
        done = subprocess.run(
            command,
            cwd=settings.BASE_DIR,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def test_the_whole_story(self):
        for command in ["migrate", "demo"]:
            self.run_it(sys.executable, "manage.py", command)
        story = self.run_it("sh", str(FARM / "replay.sh"))
        self.assertEqual(story, (FARM / "replay.txt").read_text())
