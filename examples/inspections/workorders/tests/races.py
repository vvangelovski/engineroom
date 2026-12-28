"""Two transactions in an order that the test chooses."""

import time
from concurrent.futures import ThreadPoolExecutor

from django.db import connection, transaction


def in_thread(function, *args):
    def run():
        try:
            return function(*args)
        finally:
            connection.close()

    return run


class Races:
    def race(self, first, second, *args, meanwhile=None):
        """
        ``first`` changes something in an open transaction. ``second`` starts, reads what it
        was, and waits at the lock. Only then does the first one commit. ``meanwhile`` is
        called while the second one waits.
        """
        with ThreadPoolExecutor(1) as pool:
            with transaction.atomic():
                first()
                result = pool.submit(in_thread(second, *args))
                self.wait_for_a_lock()
                if meanwhile:
                    meanwhile()
            return result.result(timeout=10)

    def wait_for_a_lock(self):
        deadline = time.monotonic() + 10
        with connection.cursor() as cursor:
            while time.monotonic() < deadline:
                cursor.execute(
                    "SELECT count(*) FROM pg_locks WHERE NOT granted "
                    "AND pg_backend_pid() = ANY(pg_blocking_pids(pid))"
                )
                if cursor.fetchone()[0]:
                    return
                time.sleep(0.02)
        self.fail("The second one doesn't wait for the first.")
