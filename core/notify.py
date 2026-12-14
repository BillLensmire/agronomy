"""Tell a person something on every channel they chose: phone/computer push and/or email.

Push goes to each of the person's subscribed devices (accounts.PushSubscription); dead subscriptions are removed.
From a web request use `notify_later`, which queues the work for `manage.py worker` so the page stays fast.
"""
import logging
import re

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from . import webpush
from .jobs import enqueue, handler

log = logging.getLogger("core.notify")
MAX_FAILURES = 5


def email_configured() -> bool:
    return "default" in getattr(settings, "MAILERS", {})


def _topic(tag: str) -> str:
    """Push 'Topic' header: up to 32 URL-safe characters; a newer message with the same topic replaces the old."""
    return re.sub(r"[^A-Za-z0-9_-]", "-", tag)[:32]


def push_to_user(user, title: str, body: str = "", url: str = "", tag: str = "", urgency: str = "normal") -> int:
    """Send to every device the user subscribed. Returns how many accepted it."""
    from accounts.models import PushSubscription
    ok = 0
    data = {"title": title, "body": body, "url": url or "/", "tag": tag}
    for sub in PushSubscription.objects.filter(user=user):
        try:
            webpush.send(sub.endpoint, sub.p256dh, sub.auth, data, urgency=urgency, topic=_topic(tag) if tag else "")
        except webpush.Gone:
            log.info("Push subscription %s gone; removing", sub.pk)
            sub.delete()
            continue
        except Exception as exc:  # noqa: BLE001 — a bad device must not stop the others
            log.warning("Push to %s failed: %s", sub.pk, exc)
            sub.failures += 1
            if sub.failures >= MAX_FAILURES:
                sub.delete()
            else:
                sub.save(update_fields=["failures"])
            continue
        sub.failures = 0
        sub.last_ok = timezone.now()
        sub.save(update_fields=["failures", "last_ok"])
        ok += 1
    return ok


def wants_push(user) -> bool:
    return bool(user.alert_push and user.push_subscriptions.exists())


def wants_email(user) -> bool:
    return bool(user.alert_email and user.email and email_configured())


def notify_user(user, title: str, body: str = "", url: str = "", tag: str = "", *, email_subject: str = "",
                email_body: str = "", urgency: str = "normal") -> dict:
    """Push and/or email, by the user's preferences. Raises only if every chosen channel failed.

    Returns {"push": devices reached, "email": bool}."""
    out = {"push": 0, "email": False}
    tried = []
    if wants_push(user):
        tried.append("push")
        out["push"] = push_to_user(user, title, body, url, tag, urgency)
    if wants_email(user):
        tried.append("email")
        link = f"\n\nOpen: {settings.SITE_URL}{url}" if url and url.startswith("/") else ""
        send_mail(email_subject or title, (email_body or body) + link, settings.DEFAULT_FROM_EMAIL, [user.email])
        out["email"] = True
    if tried == ["push"] and not out["push"]:
        raise RuntimeError("No device accepted the push notification")
    return out


@handler("notify")
def _notify_job(job):
    from accounts.models import User
    user = User.objects.filter(pk=job.payload["user_id"], is_active=True).first()
    if user is None:
        return
    p = job.payload
    notify_user(user, p["title"], p.get("body", ""), p.get("url", ""), p.get("tag", ""),
                email_subject=p.get("email_subject", ""), email_body=p.get("email_body", ""))


def notify_later(user, title: str, body: str = "", url: str = "", tag: str = "", **kw):
    """Queue a notification for the worker (use from web requests)."""
    if not (user.alert_push or user.alert_email):
        return None
    return enqueue("notify", user_id=user.pk, title=title, body=body, url=url, tag=tag, **kw)
