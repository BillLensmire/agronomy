"""Per-username account lockout (STANDARD.md B.2). Drop into an app, e.g. core/throttle.py.

nginx limits login requests per IP; this limits guesses per username, which also stops an
attack spread across many addresses. Failures are stored in the database so every gunicorn
worker shares the count. Works on PostgreSQL and SQLite (no select_for_update needed). Unknown usernames are counted too, so lockout does not reveal which
accounts exist. Attempts made while locked are not counted, so hammering cannot extend a lock.

Needs this model in the app's models.py (then makemigrations):

    class LoginFailure(models.Model):
        username = models.CharField(max_length=254, db_index=True)
        ip = models.GenericIPAddressField(null=True, blank=True)
        timestamp = models.DateTimeField(default=timezone.now, db_index=True)

Needs in settings: LOGIN_MAX_FAILURES, LOGIN_LOCKOUT_MINUTES, BEHIND_HTTPS_PROXY,
AUTHENTICATION_BACKENDS = ["<app>.throttle.ThrottledModelBackend"].
Use ThrottledAuthenticationForm as the login view's authentication_form.
Audit logging of failures/lockouts is optional here; see STANDARD.md section D.
"""

from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.core.exceptions import ValidationError
from django.dispatch import receiver
from django.utils import timezone

from core import audit
from core.audit import client_ip

from .models import LoginFailure


def _key(username):
    return (username or "").strip().lower()[:254]


def _recent(username):
    since = timezone.now() - timedelta(minutes=settings.LOGIN_LOCKOUT_MINUTES)
    return LoginFailure.objects.filter(username=_key(username), timestamp__gte=since)


def is_locked(username):
    return bool(_key(username)) and _recent(username).count() >= settings.LOGIN_MAX_FAILURES


def minutes_remaining(username):
    """Whole minutes until the oldest counted failure ages out and a retry is allowed."""
    failures = list(_recent(username).order_by("timestamp").values_list("timestamp", flat=True))
    over = len(failures) - settings.LOGIN_MAX_FAILURES
    if over < 0:
        return 0
    unlock = failures[over] + timedelta(minutes=settings.LOGIN_LOCKOUT_MINUTES)
    return max(1, int((unlock - timezone.now()).total_seconds() // 60) + 1)


class ThrottledModelBackend(ModelBackend):
    """Refuses to check the password while the username is locked out.

    Living in the backend covers every login path, including /admin/login/.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None:
            username = kwargs.get(get_user_model().USERNAME_FIELD)
        if is_locked(username):
            return None
        return super().authenticate(request, username=username, password=password, **kwargs)


class ThrottledAuthenticationForm(AuthenticationForm):
    """Same lockout, with an honest message instead of "wrong password"."""

    def clean(self):
        username = self.cleaned_data.get("username")
        if is_locked(username):
            raise ValidationError(
                f"Too many failed log-in attempts. Try again in about {minutes_remaining(username)} minute(s).",
                code="locked",
            )
        return super().clean()


@receiver(user_login_failed)
def record_failure(sender, credentials, request=None, **kwargs):
    username = credentials.get("username") or credentials.get(get_user_model().USERNAME_FIELD)
    if not _key(username) or is_locked(username):
        return
    LoginFailure.objects.create(username=_key(username), ip=client_ip(request))
    count = _recent(username).count()
    if count == 1:
        audit.record("login_failed", request=request, detail=f"user {_key(username)}")
    elif count == settings.LOGIN_MAX_FAILURES:
        audit.record("lockout", request=request, detail=f"user {_key(username)} locked for {settings.LOGIN_LOCKOUT_MINUTES} minutes")
    # Old rows are useless once outside the window; trimming here avoids a cleanup job.
    LoginFailure.objects.filter(timestamp__lt=timezone.now() - timedelta(days=1)).delete()


@receiver(user_logged_in)
def clear_failures(sender, user, request=None, **kwargs):
    LoginFailure.objects.filter(username=_key(user.get_username())).delete()
