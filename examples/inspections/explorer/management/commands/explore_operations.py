import sys

from django.core.management.base import BaseCommand

from ...catalog import CATALOG
from ...client import Client
from ...host import Host
from ...profiles import PROFILES, check_demo, get_caller
from ...terminal import Terminal


class Command(BaseCommand):
    help = "Find out what someone can do here, and do it, with a client that knows none of it."

    def add_arguments(self, parser):
        parser.add_argument("--profile", required=True, choices=sorted(PROFILES))

    def handle(self, *, profile, **options):
        check_demo()
        host = Host(get_caller(profile), CATALOG)
        # A question ends in the middle of a line.
        self.stdout.ending = ""
        # Text goes in and text comes out, as it would over a network.
        Terminal(Client(host.handle), sys.stdin, self.stdout).run()
