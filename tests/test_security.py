"""Security standard checks (app-hardening/STANDARD.md sections A to D). Complements tests/test_tenancy.py."""
import re

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import URLPattern, URLResolver, get_resolver

from core.csvutil import safe_cell

User = get_user_model()

# B.3: URLs an anonymous visitor may open. Keep this short; each entry says why.
PUBLIC = {
    "login": "the sign-in page",
    "password_reset": "start a password reset", "password_reset_done": "reset: confirmation page",
    "password_reset_confirm": "reset: emailed link (token checked)", "password_reset_complete": "reset: done page",
    "accept_invite": "invitation link (single-use token, hashed)",
    "manifest": "PWA manifest", "service_worker": "PWA service worker", "offline": "PWA offline page",
    "help": "user documentation", "help_page": "user documentation",
    "sensor_readings": "sensor API: its own bearer token, answers 401 without one",
    "capture": "bookmarklet popup: shows a sign-in notice, saves nothing unauthenticated",
    "home": "redirects to sign-in",
}
CONVERTERS = {"int": "1", "slug": "x", "str": "x", "path": "x/y", "uuid": "00000000-0000-0000-0000-000000000001"}


def routes(patterns=None, prefix=""):
    for p in patterns if patterns is not None else get_resolver().url_patterns:
        route = str(p.pattern)
        if isinstance(p, URLResolver):
            if p.app_name == "admin":
                continue
            yield from routes(p.url_patterns, prefix + route)
        elif isinstance(p, URLPattern):
            yield prefix + route, p.name


def concrete(route):
    return "/" + re.sub(r"<(?:(\w+):)?\w+>", lambda m: CONVERTERS.get(m.group(1) or "str", "x"), route)


@pytest.mark.django_db
def test_every_url_refuses_anonymous_visitors():
    """B.3: a new view added without a login or role check fails here, because it answers an anonymous request."""
    client, open_urls = Client(), []
    for route, name in routes():
        if name in PUBLIC or route.startswith(("^", "(")):
            continue
        url = concrete(route)
        for method in (client.get, client.post):
            r = method(url)
            if r.status_code == 302 and "/accounts/login/" in r["Location"]:
                continue
            if r.status_code in (401, 403, 404, 405, 410):
                continue
            open_urls.append((method.__name__.upper(), url, r.status_code))
    assert open_urls == []


@pytest.mark.django_db
def test_public_entries_are_all_real_url_names():
    names = {name for _, name in routes() if name}
    assert set(PUBLIC) <= names


def test_logout_needs_post(client, db):
    """B.6."""
    client.force_login(User.objects.create_user("u@x.test", "pw-12345-long-x"))
    assert client.get("/accounts/logout/").status_code == 405


# ---- A: settings -------------------------------------------------------------------------------------------
def test_browser_hardening_settings():
    assert settings.SESSION_COOKIE_HTTPONLY and settings.SECURE_CONTENT_TYPE_NOSNIFF
    assert settings.SESSION_COOKIE_SAMESITE == "Lax" and settings.CSRF_COOKIE_SAMESITE == "Lax"
    assert settings.X_FRAME_OPTIONS == "DENY" and settings.SECURE_REFERRER_POLICY == "same-origin"
    assert settings.SECURE_CROSS_ORIGIN_OPENER_POLICY == "same-origin"
    assert settings.SESSION_COOKIE_AGE <= 60 * 60 * 24
    assert settings.SESSION_SAVE_EVERY_REQUEST  # sliding idle timeout


def test_hsts_never_preloads_or_includes_subdomains():
    """A.5."""
    assert not getattr(settings, "SECURE_HSTS_PRELOAD", False)
    assert not getattr(settings, "SECURE_HSTS_INCLUDE_SUBDOMAINS", False)


def test_password_validators_and_hosts():
    names = {v["NAME"].rsplit(".", 1)[1] for v in settings.AUTH_PASSWORD_VALIDATORS}
    assert names == {"UserAttributeSimilarityValidator", "MinimumLengthValidator", "CommonPasswordValidator",
                     "NumericPasswordValidator"}
    assert settings.PASSWORD_MIN_LENGTH >= 12
    assert "*" not in settings.ALLOWED_HOSTS and "*" not in settings.CSRF_TRUSTED_ORIGINS


# ---- B.2: lockout ------------------------------------------------------------------------------------------
def test_lockout_after_repeated_failures_even_for_the_right_password(client, db):
    User.objects.create_user("lock@x.test", "Right-pass-12345!")
    for _ in range(settings.LOGIN_MAX_FAILURES):
        client.post("/accounts/login/", {"username": "lock@x.test", "password": "wrong"})
    r = client.post("/accounts/login/", {"username": "lock@x.test", "password": "Right-pass-12345!"})
    assert r.status_code == 200 and "Too many failed" in r.content.decode()
    assert "_auth_user_id" not in client.session


def test_lockout_covers_the_admin_login_and_unknown_users(client, db):
    User.objects.create_superuser("boss@x.test", "Right-pass-12345!")
    for _ in range(settings.LOGIN_MAX_FAILURES):
        client.post("/admin/login/", {"username": "boss@x.test", "password": "wrong"})
    client.post("/admin/login/", {"username": "boss@x.test", "password": "Right-pass-12345!"})
    assert "_auth_user_id" not in client.session
    for _ in range(settings.LOGIN_MAX_FAILURES + 2):  # unknown usernames are counted the same way
        client.post("/accounts/login/", {"username": "ghost@x.test", "password": "x"})
    r = client.post("/accounts/login/", {"username": "ghost@x.test", "password": "x"})
    assert "Too many failed" in r.content.decode()


# ---- C ------------------------------------------------------------------------------------------------------
def test_csv_formula_text_is_neutralised():
    for text in ("=1+1", "+cmd", "-2+3", "@SUM(A1)", "\tx"):
        assert safe_cell(text).startswith("'")
    for value in ("Big Beef", "", 12, -3, None, 1.5):
        assert safe_cell(value) == value


def test_oversized_upload_is_refused_before_parsing(client, db, settings):
    settings.MAX_UPLOAD_BYTES = 1000
    r = client.post("/accounts/login/", {"username": "a", "password": "b" * 5000})
    assert r.status_code == 413


def test_markdown_cannot_inject_html_or_script_links():
    from core.markdown import render
    out = render('<script>alert(1)</script> <img src=x onerror=alert(1)> [x](javascript:alert(1)) ![y](data:text/html,hi)')
    assert "<script" not in out and "<img src=x" not in out
    assert 'href="javascript' not in out and 'src="data' not in out


def test_library_note_markup_is_escaped_on_the_item_page(login, users, farm_a):
    from library.models import Item
    item = Item.objects.create(farm=farm_a, title="t", notes="<script>alert(1)</script> **bold**")
    html = login(users["manager"]).get(f"/f/farm-a/library/?item={item.pk}").content.decode()
    assert "<script>alert(1)" not in html


# ---- D: audit ----------------------------------------------------------------------------------------------
def test_changes_are_audited_with_user_ip_and_diff(login, users, farm_a):
    from core.models import AuditLog
    c = login(users["owner"])
    r = c.post("/f/farm-a/settings/", {"name": "Renamed Farm", "color": "#2f6f4f", "zip_code": "53036",
                                       "timezone": "America/Chicago", "default_bed_width_in": 30})
    assert r.status_code == 302
    entry = AuditLog.objects.get(action="update", model="accounts.Farm", farm_id=farm_a.pk)
    assert entry.user_email == "owner@a.test" and entry.ip
    assert entry.changes == {"name": ["Farm A", "Renamed Farm"]}
    assert AuditLog.objects.filter(action="login", user_email="owner@a.test").exists()


def test_create_and_delete_are_audited_for_a_signed_in_user_only(rf, users, farm_a):
    from core import audit
    from core.models import AuditLog
    from garden.models import Block
    Block.objects.create(farm=farm_a, name="by a job")  # no request, no person: not recorded
    assert not AuditLog.objects.filter(model="garden.Block").exists()
    req = rf.post("/")
    req.user = users["manager"]
    token = audit._request.set(req)
    try:
        block = Block.objects.create(farm=farm_a, name="North field")
        block.delete()
    finally:
        audit._request.reset(token)
    made = AuditLog.objects.get(action="create", model="garden.Block")
    gone = AuditLog.objects.get(action="delete", model="garden.Block")
    assert made.user_email == gone.user_email == "manager@a.test" and made.farm_id == farm_a.pk
    assert made.changes["name"] == [None, "North field"] and gone.changes["name"] == ["North field", None]


def test_secrets_never_reach_the_audit_log(db):
    from core import audit
    u = User(email="s@x.test", password="pbkdf2$secret-hash")
    snap = audit._snapshot(u)
    assert "password" not in snap and "secret-hash" not in str(snap)
    from accounts.models import Farm
    assert "anthropic_key_enc" not in audit._snapshot(Farm(name="f", anthropic_key_enc="sk-secret"))


def test_login_and_failures_are_logged_once_per_streak(client, db):
    from core.models import AuditLog
    User.objects.create_user("log@x.test", "Right-pass-12345!")
    for _ in range(settings.LOGIN_MAX_FAILURES + 2):
        client.post("/accounts/login/", {"username": "log@x.test", "password": "wrong"})
    actions = list(AuditLog.objects.values_list("action", flat=True))
    assert actions.count("login_failed") == 1 and actions.count("lockout") == 1


def test_successful_login_and_logout_are_logged(client, db):
    from core.models import AuditLog
    User.objects.create_user("in@x.test", "Right-pass-12345!")
    client.post("/accounts/login/", {"username": "in@x.test", "password": "Right-pass-12345!"})
    client.post("/accounts/logout/")
    got = set(AuditLog.objects.filter(user_email="in@x.test").values_list("action", flat=True))
    assert {"login", "logout"} <= got


def test_client_ip_ignores_x_real_ip_unless_behind_the_proxy(rf, settings):
    from core.audit import client_ip
    req = rf.get("/", HTTP_X_REAL_IP="6.6.6.6", REMOTE_ADDR="10.0.0.1")
    settings.BEHIND_HTTPS_PROXY = False
    assert client_ip(req) == "10.0.0.1"
    settings.BEHIND_HTTPS_PROXY = True
    assert client_ip(req) == "6.6.6.6"


def test_activity_page_is_owner_only(login, users):
    assert login(users["owner"]).get("/f/farm-a/audit/").status_code == 200
    for who in ("manager", "helper", "viewer"):
        assert login(users[who]).get("/f/farm-a/audit/").status_code == 403
    assert login(users["b_owner"]).get("/f/farm-a/audit/").status_code == 404


def test_activity_page_shows_only_this_farms_entries(login, users, farm_a, farm_b):
    from core import audit
    from core.models import AuditLog
    AuditLog.objects.create(action="update", farm_id=farm_a.pk, object_repr="visible-a", user_email="x@a.test")
    AuditLog.objects.create(action="update", farm_id=farm_b.pk, object_repr="hidden-b", user_email="x@b.test")
    html = login(users["owner"]).get("/f/farm-a/audit/").content.decode()
    assert "visible-a" in html and "hidden-b" not in html


def test_stored_files_may_be_framed_by_this_site_only(login, users, farm_a):
    """The Library previews PDFs in same-origin iframes; the site-wide DENY would blank them (nginx /files/ location)."""
    from core import files
    f = files.save_bytes(b"%PDF-1.4 test", "t.pdf", farm_a, mime="application/pdf", user=users["manager"])
    r = login(users["viewer"]).get(f"/files/{f.pk}/t.pdf")
    assert r.status_code == 200 and r["X-Frame-Options"] == "SAMEORIGIN"


def test_the_public_dev_secret_key_is_refused_in_production():
    """.env.dist is published, so its key must not work with DEBUG off (checked in a fresh interpreter)."""
    import os
    import subprocess
    import sys

    from django.conf import settings
    env = {**os.environ, "SECRET_KEY": "dev-only-throwaway-key-not-for-the-server-0123456789", "DEBUG": "0",
           "DATABASE_URL": "postgres://u:p@localhost/d", "DJANGO_SETTINGS_MODULE": "regenagro.settings"}
    r = subprocess.run([sys.executable, "-c", "import regenagro.settings"], env=env, cwd=settings.BASE_DIR,
                       capture_output=True, text=True)
    assert r.returncode != 0 and "SECRET_KEY must be long and random" in r.stderr


@pytest.mark.django_db
def test_session_expiry_slides_with_activity(client):
    from django.contrib.sessions.models import Session
    from django.utils import timezone
    from datetime import timedelta
    client.force_login(User.objects.create_user("slide@x.test", "pw-12345-long-x"))
    key = client.session.session_key
    Session.objects.filter(session_key=key).update(expire_date=timezone.now() + timedelta(hours=1))
    client.get("/accounts/profile/")
    assert Session.objects.get(session_key=key).expire_date > timezone.now() + timedelta(hours=20)
