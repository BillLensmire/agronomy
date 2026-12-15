"""Reminder alerts by phone push and/or email (ported from U-Pick Manager's notification_service, with the fixes its
review asked for: retries with back-off, an email-configuration check, timezone-aware scheduling)."""
import logging
from datetime import timedelta

from django.utils import timezone

from core import notify as core_notify
from core.jobs import periodic
from core.notify import notify_user

from .models import Task, TaskNotification

log = logging.getLogger("planner.notifications")
MAX_ATTEMPTS = 3
FLAGS = {"2h": "notify_2h", "1h": "notify_1h", "15m": "notify_15m"}


def email_configured() -> bool:
    return core_notify.email_configured()


def sync_for_task(task: Task) -> None:
    """(Re)create pending notifications to match the task. Called whenever a task is saved."""
    TaskNotification.objects.filter(task=task, status=TaskNotification.Status.PENDING).delete()
    due = task.due_datetime()
    if task.completed or not due or not task.due_time:
        return
    user = task.assignee or task.owner
    if user is None or not (user.email or user.push_subscriptions.exists()):
        return
    now = timezone.now()
    for kind, flag in FLAGS.items():
        if getattr(task, flag):
            when = due - TaskNotification.OFFSETS[kind]
            if when > now:
                TaskNotification.objects.update_or_create(
                    task=task, kind=kind,
                    defaults={"user": user, "scheduled_for": when, "status": TaskNotification.Status.PENDING,
                              "attempts": 0, "error": ""})


def send(n: TaskNotification) -> bool:
    t = n.task
    when = timezone.localtime(t.due_datetime())
    path = f"{t.farm.base_url}reminders/{t.pk}/edit/"
    body = (f"Reminder: {t.title}\nDue: {when:%a %b %-d, %Y at %-I:%M %p}\nFarm: {t.farm.name}\n"
            + (f"\n{t.notes}\n" if t.notes else ""))
    details = f"{when:%-I:%M %p}" + (f" · bed {t.bed.name}" if t.bed_id else f" · block {t.block.name}" if t.block_id else "") + f" · {t.farm.name}"
    # Lead with the reminder's own text, like a message preview; the phone cuts it to fit.
    note = " ".join((t.notes or "").split())
    push_body = f"{note[:160]}{'…' if len(note) > 160 else ''}\n{details}" if note else details
    try:
        notify_user(n.user, f"⏰ {t.title}", push_body, path, tag=f"task-{t.pk}",
                    email_subject=f"⏰ {t.title} ({n.get_kind_display()})", email_body=body, urgency="high")
    except Exception as exc:  # noqa: BLE001
        n.attempts += 1
        n.error = str(exc)[:2000]
        if n.attempts >= MAX_ATTEMPTS:
            n.status = TaskNotification.Status.FAILED
        else:
            n.scheduled_for = timezone.now() + timedelta(minutes=5 * n.attempts)
        n.save()
        log.warning("Notification %s failed: %s", n.pk, exc)
        return False
    n.status = TaskNotification.Status.SENT
    n.sent_at = timezone.now()
    n.save(update_fields=["status", "sent_at"])
    return True


@periodic(60)
def process_due() -> int:
    sent = 0
    due = (TaskNotification.objects.filter(status=TaskNotification.Status.PENDING, scheduled_for__lte=timezone.now())
           .select_related("task", "task__farm", "user"))
    for n in due:
        if n.task.completed:
            n.status = TaskNotification.Status.CANCELLED
            n.save(update_fields=["status"])
            continue
        sent += send(n)
    return sent


@periodic(24 * 3600)
def cleanup() -> int:
    cutoff = timezone.now() - timedelta(days=30)
    n, _ = TaskNotification.objects.exclude(status=TaskNotification.Status.PENDING).filter(
        scheduled_for__lt=cutoff).delete()
    return n
