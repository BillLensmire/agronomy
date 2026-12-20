"""Audit log (STANDARD.md section D): who created, changed or deleted what, plus sign-ins.

* Every model in the project's own apps is audited, except the ones in EXCLUDE (high-volume or system-made rows,
  and rows that hold secrets). Only changes made while a person is signed in are recorded; background jobs and the
  sensor API write no rows here. `QuerySet.update()` / `bulk_create()` skip Django signals and are not recorded.
* Updates keep a before/after diff of the changed fields. Fields that look like secrets are never stored (D.3).
* The client IP comes from X-Real-IP only behind our own nginx, which overwrites it (D.4).
"""
import contextvars
import re

from django.apps import apps
from django.conf import settings
from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.db.models.signals import post_delete, post_save, pre_save

PROJECT_APPS = ["core", "accounts", "library", "garden", "inputs", "planner", "environment",
                "agronomist", "knowledge", "trials", "alerts"]
EXCLUDE = {
    "core.auditlog", "core.job", "accounts.loginfailure", "accounts.pushsubscription", "accounts.invitationevent", "accounts.loginlink",
    "environment.sensorreading", "environment.weatherdaily", "agronomist.aiusage", "agronomist.chatmessage",
    "library.chunk", "planner.tasknotification", "planner.digestlog", "alerts.alert", "knowledge.extractionrun",
}
SECRET = re.compile(r"password|token|secret|key_enc|api_key|signature|_hash$", re.I)
MAX_VALUE = 200

_request = contextvars.ContextVar("audit_request", default=None)


def client_ip(request):
    """Trust X-Real-IP only behind our own proxy, which overwrites any client-supplied value (D.4)."""
    if request is None:
        return None
    if getattr(settings, "BEHIND_HTTPS_PROXY", False):
        return request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR")
    return request.META.get("REMOTE_ADDR")


class AuditMiddleware:
    """Remembers the current request so model signals know who is acting. Place after AuthenticationMiddleware."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = _request.set(request)
        try:
            return self.get_response(request)
        finally:
            _request.reset(token)


def _actor(request=None, user=None):
    request = request or _request.get()
    if user is None and request is not None:
        u = getattr(request, "user", None)
        user = u if u is not None and u.is_authenticated else None
    return request, user


def record(action, *, request=None, user=None, farm_id=None, model="", object_id="", object_repr="", changes=None, detail=""):
    from .models import AuditLog
    request, user = _actor(request, user)
    AuditLog.objects.create(
        user=user, user_email=(user.email if user else "")[:254], farm_id=farm_id, action=action, model=model,
        object_id=str(object_id)[:40], object_repr=str(object_repr)[:200], changes=changes or {},
        detail=detail[:300], ip=client_ip(request))


def _value(v):
    if v is None or isinstance(v, (bool, int, float)):
        return v
    return str(v)[:MAX_VALUE]


def _snapshot(instance):
    """{field attname: value} for the concrete fields, minus anything secret-looking."""
    out = {}
    for f in instance._meta.concrete_fields:
        if SECRET.search(f.name) or SECRET.search(f.attname):
            continue
        out[f.attname] = _value(f.value_from_object(instance))
    return out


def _farm_of(instance):
    if instance._meta.label_lower == "accounts.farm":
        return instance.pk
    return getattr(instance, "farm_id", None)


def _pre_save(sender, instance, raw=False, **kwargs):
    if raw or _request.get() is None or instance.pk is None:
        return
    old = sender._base_manager.filter(pk=instance.pk).first()
    instance._audit_old = _snapshot(old) if old else None


def _post_save(sender, instance, created, raw=False, **kwargs):
    request, user = _actor()
    if raw or user is None:
        return
    new = _snapshot(instance)
    if created:
        changes = {k: [None, v] for k, v in new.items() if v not in (None, "", False)}
    else:
        old = getattr(instance, "_audit_old", None)
        if old is None:
            return
        changes = {k: [old.get(k), v] for k, v in new.items() if old.get(k) != v}
        if not changes:
            return
    record("create" if created else "update", request=request, user=user, farm_id=_farm_of(instance),
           model=sender._meta.label, object_id=instance.pk, object_repr=instance, changes=changes)


def _post_delete(sender, instance, **kwargs):
    request, user = _actor()
    if user is None:
        return
    record("delete", request=request, user=user, farm_id=_farm_of(instance), model=sender._meta.label,
           object_id=instance.pk, object_repr=instance, changes={k: [v, None] for k, v in _snapshot(instance).items()
                                                                  if v not in (None, "", False)})


def _logged_in(sender, request, user, **kwargs):
    record("login", request=request, user=user)


def _logged_out(sender, request, user, **kwargs):
    if user is not None:
        record("logout", request=request, user=user)


def connect():
    for label in PROJECT_APPS:
        for model in apps.get_app_config(label).get_models():
            if model._meta.label_lower in EXCLUDE:
                continue
            uid = f"audit-{model._meta.label_lower}"
            pre_save.connect(_pre_save, sender=model, dispatch_uid=uid + "-pre")
            post_save.connect(_post_save, sender=model, dispatch_uid=uid + "-save")
            post_delete.connect(_post_delete, sender=model, dispatch_uid=uid + "-del")
    user_logged_in.connect(_logged_in, dispatch_uid="audit-login")
    user_logged_out.connect(_logged_out, dispatch_uid="audit-logout")
