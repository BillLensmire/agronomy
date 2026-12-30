"""Emailed sign-in links: ask for one with a username, then open it once within 15 minutes.

Nobody has a password (except the superuser, for /admin/). A link is bound to one user, single use, and only its hash
is stored. Asking for a new link kills the older ones. The page that asks never says whether the username exists.
"""
import hmac
import logging
from datetime import timedelta
from urllib.parse import quote

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme

from core import audit
from core.audit import client_ip

from django.db.models import F

from .models import LoginLink, User, normalize_username

log = logging.getLogger("accounts.loginlinks")
MAX_PER_HOUR = 5


def safe_next(request, value):
    ok = value and url_has_allowed_host_and_scheme(value, allowed_hosts={request.get_host()},
                                                   require_https=request.is_secure())
    return value if ok else ""


def send_link(user, request=None, next_url="") -> bool:
    """Email a fresh link to `user`. False if rate limited or the email failed."""
    hour_ago = timezone.now() - timedelta(hours=1)
    if LoginLink.objects.filter(user=user, created__gte=hour_ago).count() >= MAX_PER_HOUR:
        audit.record("login_link_limited", request=request, user=user, detail=f"user {user.username or user.email}")
        return False
    link, raw = LoginLink.issue(user, ip=client_ip(request) if request else None)
    url = f"{settings.SITE_URL}/accounts/signin/{raw}/" + (f"?next={quote(next_url)}" if next_url else "")
    try:
        send_mail(
            "Your RegenAgro sign-in link",
            f"Hello {user.name},\n\nOpen this link to sign in to RegenAgro. It works once and expires in 15 minutes:\n"
            f"{url}\n\nOr, in the installed app, enter this code on the sign-in screen: "
            f"{link.raw_code[:4]}-{link.raw_code[4:]}\n\nIf you didn't ask for it, ignore this email: nobody can sign in without the link.\n",
            settings.DEFAULT_FROM_EMAIL, [user.email], fail_silently=False)
    except Exception as e:  # SMTP trouble must not change what the visitor sees
        log.warning("Sign-in link to user %s failed: %s", user.pk, e)
        link.expires = timezone.now()
        link.save(update_fields=["expires"])
        audit.record("login_link_failed", request=request, user=user, detail=f"{type(e).__name__}"[:100])
        return False
    audit.record("login_link_sent", request=request, user=user, detail=f"user {user.username or user.email}")
    return True


def request_link(username, request, next_url="") -> None:
    """Look the username up (case-insensitive) and email its link. Always returns quietly."""
    name = normalize_username(username)[:30]
    user = User.objects.filter(username=name, is_active=True).first() if name else None
    if user is None:
        audit.record("login_link_unknown", request=request, detail=f"username {name or '(blank)'}")
        return
    send_link(user, request, next_url)


def consume(token):
    """Single use (like invites.accept): the conditional UPDATE is the lock. Returns the User or None."""
    now = timezone.now()
    h = LoginLink.hash_token(token)
    won = LoginLink.objects.filter(token_hash=h, used_at__isnull=True, expires__gt=now).update(used_at=now)
    if won != 1:
        return None
    user = LoginLink.objects.select_related("user").get(token_hash=h).user
    return user if user.is_active else None


def is_valid(token) -> bool:
    return LoginLink.objects.filter(token_hash=LoginLink.hash_token(token), used_at__isnull=True,
                                    expires__gt=timezone.now()).exists()


def consume_code(username, code, request=None):
    """Sign in with the emailed code instead of the link. Returns the User or None, and never says why it failed.

    Guessing is capped per link, not per address: the code is checked only against that user's one live link; every try
    (right or wrong) is counted before it is compared; after MAX_ATTEMPTS the link is dead. With 5 links an hour per
    user that is at most 25 guesses an hour against 31^8 (~8.5e11) codes. Compared in constant time.
    """
    name = normalize_username(username)[:30]
    clean = LoginLink.normalize_code(code)
    user = User.objects.filter(username=name, is_active=True).first() if name else None
    now = timezone.now()
    link = (LoginLink.objects.filter(user=user, used_at__isnull=True, expires__gt=now, attempts__lt=LoginLink.MAX_ATTEMPTS)
            .order_by("-created").first()) if user else None
    # Same work whether or not the user or link exists, so timing does not reveal accounts.
    expected = LoginLink.hash_code(user.pk if user else 0, clean or "x") if not link else link.code_hash
    got = LoginLink.hash_code(user.pk if user else 0, clean or "invalid")
    counted = bool(link) and LoginLink.objects.filter(
        pk=link.pk, used_at__isnull=True, attempts__lt=LoginLink.MAX_ATTEMPTS).update(attempts=F("attempts") + 1) == 1
    match = hmac.compare_digest(expected, got) and bool(clean) and counted and link.code_hash != ""
    if match and LoginLink.objects.filter(pk=link.pk, used_at__isnull=True, expires__gt=timezone.now()).update(used_at=now) == 1:
        audit.record("login_code_used", request=request, user=user, detail=f"user {user.username}")
        return user
    audit.record("login_code_failed", request=request, user=user, detail=f"user {name or '(blank)'}"[:100])
    return None
