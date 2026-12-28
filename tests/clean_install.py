"""
Builds the wheel by itself, and installs it with nothing but Django in an empty project, away
from this repository. Then two tickets go through an exposure there::

    python tests/clean_install.py [--django 5.2.*] [--python python3.12]
"""

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

MODELS = """
from django.db import models

class Ticket(models.Model):
    title = models.CharField(max_length=50)
    open = models.BooleanField(default=True)
"""

OPERATIONS = """
from engineroom import Engine, ModelResource, operation
from .models import Ticket

engine = Engine()

@engine.register
class Tickets(ModelResource):
    key = "tickets"
    model = Ticket
    fields = ("title", "open")

    def scope(self, ctx):
        return Ticket.objects.filter(title__startswith=ctx.workspace)

    @operation(key="close", version=1, allowed=lambda ctx, ticket: ticket.open)
    def close(self, ctx, ticket, values):
        Ticket.objects.filter(pk=ticket.pk).update(open=False)

desk = engine.expose(
    name="desk", resource="tickets", actors=("person",), fields=("title", "open"), operations=("close",)
)
"""

CHECK = """
import importlib.metadata, sys
import django, engineroom
from django.core.management import call_command
from desk.models import Ticket
from desk.operations import desk

call_command("migrate", verbosity=0)
Ticket.objects.create(title="red 1"); Ticket.objects.create(title="blue 1")
red = engineroom.CallContext(
    actor=engineroom.ActorRef("person", "desk", "ana"), workspace="red", correlation_id="1"
)
(record,) = desk.list(red)
assert record.fields == {"title": "red 1", "open": True}, record
outcome = desk.execute(red, record.id, operation="close", version=1)
assert outcome.ok and outcome.record.fields["open"] is False, outcome
other = Ticket.objects.get(title="blue 1")
assert desk.execute(red, other.pk, operation="close", version=1).status == "unavailable"
assert "site-packages" in engineroom.__file__, engineroom.__file__
installed = sorted(d.name.lower() for d in importlib.metadata.distributions())
extra = set(installed) - {"django", "engineroom", "asgiref", "sqlparse", "pip"}
assert not extra, extra
print("Python", sys.version.split()[0], "Django", django.__version__, installed)
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--django", default="")
    parser.add_argument("--python", default=sys.executable)
    options = parser.parse_args()

    def run(*command, cwd):
        subprocess.run([str(part) for part in command], cwd=cwd, check=True)

    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        pip = [options.python, "-m", "venv"]
        run(*pip, folder / "build", cwd=folder)
        run(*pip, folder / "clean", cwd=folder)
        build = folder / "build/bin/python"
        python = folder / "clean/bin/python"
        # pip builds it in an environment of its own.
        run(
            build,
            "-m",
            "pip",
            "wheel",
            "-q",
            "--no-deps",
            "-w",
            folder,
            ROOT,
            cwd=folder,
        )
        (wheel,) = folder.glob("engineroom-*.whl")
        django = f"Django=={options.django}" if options.django else "Django"
        run(python, "-m", "pip", "install", "-q", wheel, django, cwd=folder)
        # Before there are any settings.
        run(python, "-c", "import engineroom", cwd=folder)

        run(python, "-m", "django", "startproject", "empty", folder, cwd=folder)
        run(python, "manage.py", "startapp", "desk", cwd=folder)
        (folder / "desk/models.py").write_text(MODELS)
        (folder / "desk/operations.py").write_text(OPERATIONS)
        with (folder / "empty/settings.py").open("a") as settings:
            settings.write('INSTALLED_APPS += ["desk"]\n')
        run(python, "manage.py", "makemigrations", "desk", "-v", "0", cwd=folder)
        run(python, "manage.py", "shell", "-c", CHECK, cwd=folder)
        print(wheel.name)


if __name__ == "__main__":
    main()
