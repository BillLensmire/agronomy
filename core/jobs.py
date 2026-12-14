"""Tiny database-backed job queue (ported from HealthResearch library/jobs.py).

Apps register handlers with @handler("kind"); `manage.py worker` runs them, plus periodic tasks.
"""
import logging
import traceback
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .models import Job

log = logging.getLogger("core.jobs")
MAX_ATTEMPTS = 3
HANDLERS = {}
PERIODIC = []  # (seconds, fn)


class PermanentError(Exception):
    """Raise from a handler when retrying cannot help."""


def handler(kind):
    def deco(fn):
        HANDLERS[kind] = fn
        return fn
    return deco


def periodic(seconds):
    def deco(fn):
        PERIODIC.append((seconds, fn))
        return fn
    return deco


def enqueue(kind: str, **payload) -> Job:
    return Job.objects.create(kind=kind, payload=payload)


def claim_next() -> Job | None:
    now = timezone.now()
    with transaction.atomic():
        job = (Job.objects.select_for_update(skip_locked=True)
               .filter(status=Job.Status.PENDING)
               .exclude(run_after__gt=now).order_by("created").first())
        if job is None:
            return None
        job.status = Job.Status.RUNNING
        job.started = now
        job.attempts += 1
        job.save(update_fields=["status", "started", "attempts"])
    return job


def load_handlers():
    import library.processors  # noqa: F401
    import environment.weather  # noqa: F401
    import planner.notifications  # noqa: F401
    import planner.scheduler  # noqa: F401
    import agronomist.jobs  # noqa: F401
    import knowledge.services  # noqa: F401
    import core.notify  # noqa: F401
    import alerts.jobs  # noqa: F401
    import inputs.reorder  # noqa: F401


def run(job: Job) -> bool:
    load_handlers()
    fn = HANDLERS.get(job.kind)
    try:
        if fn is None:
            raise PermanentError(f"Unknown job kind {job.kind!r}")
        fn(job)
    except Exception as exc:  # noqa: BLE001
        log.warning("Job %s failed: %s", job, exc)
        retry = job.attempts < MAX_ATTEMPTS and not isinstance(exc, PermanentError)
        Job.objects.filter(pk=job.pk).update(
            status=Job.Status.PENDING if retry else Job.Status.FAILED,
            error=traceback.format_exc()[-4000:],
            run_after=timezone.now() + timedelta(minutes=2 ** job.attempts) if retry else None,
            finished=None if retry else timezone.now())
        return False
    Job.objects.filter(pk=job.pk).update(status=Job.Status.DONE, finished=timezone.now(), error="")
    return True


def run_pending(limit: int = 50) -> int:
    n = 0
    while n < limit:
        job = claim_next()
        if job is None:
            break
        run(job)
        n += 1
    return n


def reset_stuck() -> int:
    return Job.objects.filter(status=Job.Status.RUNNING).update(status=Job.Status.PENDING)
