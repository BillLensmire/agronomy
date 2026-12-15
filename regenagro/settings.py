"""RegenAgro settings. Everything that differs between a laptop and the Linode comes from .env."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env(name, default=""):
    """A blank value in .env counts as unset, so `POSTGRES_PASSWORD=` falls back to the default like a missing line."""
    return os.environ.get(name) or default


def env_bool(name, default=False):
    return env(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def env_list(name):
    return [v.strip() for v in env(name, "").split(",") if v.strip()]


# STANDARD.md A.1 / A.2: no default for the secret key; DEBUG is off unless .env turns it on.
# For local development copy .env.dist to .env (it sets DEBUG=1 and a throw-away key).
SECRET_KEY = env("SECRET_KEY")
if not SECRET_KEY:
    from django.core.exceptions import ImproperlyConfigured
    raise ImproperlyConfigured("SECRET_KEY is not set. Copy .env.dist to .env (development) or see deploy/.")
DEBUG = env_bool("DEBUG", False)
if not DEBUG and (SECRET_KEY.startswith("dev-only") or len(SECRET_KEY) < 40):
    # .env.dist is public, so its throw-away key must never be accepted outside development.
    from django.core.exceptions import ImproperlyConfigured
    raise ImproperlyConfigured("SECRET_KEY must be long and random when DEBUG is off (openssl rand -base64 48).")

# The public domain. Changing domains = change SITE_DOMAIN (+ DNS). Nothing else.
SITE_DOMAIN = env("SITE_DOMAIN", "localhost")
SITE_SCHEME = "http" if DEBUG and SITE_DOMAIN in ("localhost", "127.0.0.1") else "https"
SITE_URL = env("SITE_URL", f"{SITE_SCHEME}://{SITE_DOMAIN}")
# A.3: explicit hosts and origins, never "*". In development (DEBUG) the local names are added for you.
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS") or ([SITE_DOMAIN, "localhost", "127.0.0.1"] if DEBUG else [])
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "core",
    "accounts",
    "library",
    "garden",
    "inputs",
    "planner",
    "environment",
    "agronomist",
    "knowledge",
    "trials",
    "alerts",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "core.limits.UploadLimitMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "core.audit.AuditMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "accounts.middleware.FarmMiddleware",
]

ROOT_URLCONF = "regenagro.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context.app_context",
            ],
        },
    },
]
WSGI_APPLICATION = "regenagro.wsgi.application"

def _database_from_url(url):
    """postgres://user:password@host:port/name (deploy/install.sh writes DATABASE_URL on the server)."""
    from urllib.parse import unquote, urlsplit
    u = urlsplit(url)
    if u.scheme not in ("postgres", "postgresql"):
        from django.core.exceptions import ImproperlyConfigured
        raise ImproperlyConfigured("DATABASE_URL must be a postgres:// URL.")
    return {"NAME": unquote(u.path.lstrip("/")), "USER": unquote(u.username or ""),
            "PASSWORD": unquote(u.password or ""), "HOST": u.hostname or "localhost", "PORT": str(u.port or 5432)}


# E.10a: the server uses DATABASE_URL (no default). Development falls back to the Docker container from ./run.sh.
if env("DATABASE_URL"):
    _db = _database_from_url(env("DATABASE_URL"))
elif DEBUG:
    _db = {"NAME": env("POSTGRES_DB", "regenagro"), "USER": env("POSTGRES_USER", "regenagro"),
           "PASSWORD": env("POSTGRES_PASSWORD", "regenagro"), "HOST": env("POSTGRES_HOST", "127.0.0.1"),
           "PORT": env("POSTGRES_PORT", "5442")}
else:
    from django.core.exceptions import ImproperlyConfigured
    raise ImproperlyConfigured("DATABASE_URL is not set.")
DATABASES = {"default": {"ENGINE": "django.db.backends.postgresql", "CONN_MAX_AGE": 60, **_db}}

AUTH_USER_MODEL = "accounts.User"
# A.8: all four validators, minimum length 12 (PASSWORD_MIN_LENGTH in .env).
PASSWORD_MIN_LENGTH = int(env("PASSWORD_MIN_LENGTH", "12"))
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
     "OPTIONS": {"min_length": PASSWORD_MIN_LENGTH}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
# B.2: lockout per username, in the auth backend so /admin/login/ is covered too (accounts/throttle.py).
LOGIN_MAX_FAILURES = int(env("LOGIN_MAX_FAILURES", "5"))
LOGIN_LOCKOUT_MINUTES = int(env("LOGIN_LOCKOUT_MINUTES", "15"))
AUTHENTICATION_BACKENDS = ["accounts.throttle.ThrottledModelBackend"]
LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/accounts/login/"

LANGUAGE_CODE = "en-us"
TIME_ZONE = env("TIME_ZONE", "America/Chicago")
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage" if not DEBUG
                    else "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

# Uploaded files (library attachments, photos, receipts) — content addressed, served through
# a permission-checked view, never directly by the web server.
DATA_DIR = Path(env("DATA_DIR", str(BASE_DIR / "data")))
FILES_DIR = DATA_DIR / "files"
# C.1: one limit for every upload (deploy/deploy.conf MAX_BODY must be at least this large).
MAX_UPLOAD_MB = int(env("MAX_UPLOAD_MB", "64"))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 30 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Email (invitations, password reset, reminder notifications, digests)
_smtp_host = env("EMAIL_HOST", "")  # env names kept familiar; Django settings use MAILERS below
# A.9: implicit TLS (EMAIL_USE_SSL, port 465) is the standard; STARTTLS (EMAIL_USE_TLS, 587) still works. Always a timeout.
_use_ssl = env_bool("EMAIL_USE_SSL", False)
_smtp = {"host": _smtp_host, "port": int(env("EMAIL_PORT", "465" if _use_ssl else "587")),
         "username": env("EMAIL_HOST_USER", ""), "password": env("EMAIL_HOST_PASSWORD", ""),
         "use_ssl": _use_ssl, "use_tls": env_bool("EMAIL_USE_TLS", not _use_ssl) and not _use_ssl,
         "timeout": int(env("EMAIL_TIMEOUT", "15"))}
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", f"RegenAgro <noreply@{SITE_DOMAIN}>")
# Django 6.1+ "mailers". Without EMAIL_HOST, mail is printed to the console (development).
MAILERS = {"default": (
    {"BACKEND": "django.core.mail.backends.smtp.EmailBackend", "OPTIONS": _smtp}
    if _smtp_host else {"BACKEND": "django.core.mail.backends.console.EmailBackend"})}

# Morning digest: sent after this hour, in each farm's own time zone
DIGEST_HOUR = int(env("DIGEST_HOUR", "6"))

# Weather (Open-Meteo: free, no key). Fetched every few hours by the worker for farms with a location.
WEATHER_ENABLED = env_bool("WEATHER_ENABLED", True)
WEATHER_REFRESH_HOURS = int(env("WEATHER_REFRESH_HOURS", "6"))

# Encryption of per-farm secrets (Anthropic API keys). Derived from SECRET_KEY unless set.
FIELD_ENCRYPTION_KEY = env("FIELD_ENCRYPTION_KEY", "")

# Web capture
HTTP_USER_AGENT = env("HTTP_USER_AGENT",
                      "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/130.0 Safari/537.36")
MONOLITH_BIN = env("MONOLITH_BIN", "monolith")

# Semantic search (local fastembed model, vectors in pgvector)
SEMANTIC_SEARCH = env_bool("SEMANTIC_SEARCH", True)
EMBEDDING_MODEL = env("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5")
EMBEDDING_CACHE_DIR = Path(env("EMBEDDING_CACHE_DIR", str(DATA_DIR / "models")))

# Web Push (phone notifications). Blank = a key pair is generated once into DATA_DIR/vapid.json.
VAPID_PRIVATE_KEY = env("VAPID_PRIVATE_KEY", "")
VAPID_SUBJECT = env("VAPID_SUBJECT", "")  # a mailto: or https: contact for push services; default SITE_URL

CLAUDE_MODEL = env("CLAUDE_MODEL", "claude-opus-5-5")

# A.4: behind nginx with TLS. nginx sets X-Forwarded-Proto and overwrites X-Real-IP (deploy/nginx-proxy.conf).
BEHIND_HTTPS_PROXY = env_bool("BEHIND_HTTPS_PROXY", False)
if BEHIND_HTTPS_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = int(env("HSTS_SECONDS", str(60 * 60 * 24 * 365)))
    # A.5: no includeSubDomains, no preload (hard to undo; breaks any non-HTTPS subdomain).
    SECURE_HSTS_INCLUDE_SUBDOMAINS = False
    SECURE_HSTS_PRELOAD = False
    SECURE_SSL_REDIRECT = True
# The two HSTS options A.5 leaves off would make `check --deploy` nag forever.
SILENCED_SYSTEM_CHECKS = ["security.W005", "security.W021"]

# A.6: browser hardening, explicit so a Django default change cannot loosen it.
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = int(env("SESSION_COOKIE_AGE", str(60 * 60 * 24)))
# Sliding window: every request renews the session, so the age above is the idle timeout, not time since sign-in.
SESSION_SAVE_EVERY_REQUEST = env_bool("SESSION_SAVE_EVERY_REQUEST", True)
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
    "loggers": {"django.db.backends": {"level": "WARNING"}},
}
