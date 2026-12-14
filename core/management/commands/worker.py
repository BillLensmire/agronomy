"""Background worker: runs queued jobs and periodic tasks (reminder notifications, cleanup).

    python manage.py worker          # run forever
    python manage.py worker --once   # run what is pending, then exit
"""
import logging
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from core import jobs

log = logging.getLogger("core.worker")


class Command(BaseCommand):
    help = "Process background jobs and periodic tasks."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")
        parser.add_argument("--sleep", type=float, default=2.0)

    def handle(self, *args, once=False, sleep=2.0, **opts):
        jobs.load_handlers()
        n = jobs.reset_stuck()
        if n:
            log.info("Reset %d stuck jobs", n)
        last_run = {}
        while True:
            close_old_connections()
            now = time.monotonic()
            for seconds, fn in jobs.PERIODIC:
                if now - last_run.get(fn, -1e9) >= seconds:
                    last_run[fn] = now
                    try:
                        fn()
                    except Exception:  # noqa: BLE001
                        log.exception("Periodic task %s failed", fn.__name__)
            done = jobs.run_pending()
            if once:
                self.stdout.write(f"Ran {done} job(s).")
                return
            if not done:
                time.sleep(sleep)
