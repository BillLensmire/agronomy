import hashlib
import hmac
import re
import secrets
from datetime import timedelta

from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.text import slugify

from core import crypto


USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{2,29}$")
RESERVED_USERNAMES = {"admin", "administrator", "root", "support", "system", "staff", "regenagro", "claude", "agronomist",
                      "noreply", "postmaster", "webmaster", "anonymous", "null", "none"}


def normalize_username(value) -> str:
    return (value or "").strip().lower()


def validate_username(value):
    """Rules for a username (case-insensitive; stored lowercase). Uniqueness is checked by the caller/form."""
    value = normalize_username(value)
    if not USERNAME_RE.match(value):
        raise ValidationError("Use 3 to 30 letters, digits, dots, dashes or underscores, starting with a letter or digit.")
    if value in RESERVED_USERNAMES:
        raise ValidationError("That username is reserved.")


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create(self, email, password, username=None, **extra):
        if not email:
            raise ValueError("Email is required")
        email = self.normalize_email(email).lower()
        user = self.model(email=email, username=normalize_username(username) or None, **extra)
        user.set_password(password)  # None makes an unusable password: people sign in with an emailed link
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, username=None, **extra):
        extra.setdefault("is_staff", False)
        extra.setdefault("is_superuser", False)
        return self._create(email, password, username, **extra)

    def create_superuser(self, username=None, email=None, password=None, **extra):
        """Called by `createsuperuser` (username, email, password): the superuser keeps a password for /admin/."""
        extra.update(is_staff=True, is_superuser=True, is_core_curator=True)
        return self._create(email, password, username, **extra)

    def get_by_natural_key(self, username):
        return self.get(username=normalize_username(username))


class User(AbstractUser):
    """Signs in with a username and an emailed link. Core Curators edit the shared Core Library; superusers manage farms.

    `username` is chosen once (when accepting an invitation, or at first sign-in for older accounts) and not changed
    by the person afterwards. It is stored lowercase, so it is unique regardless of case. NULL until chosen.
    """
    username = models.CharField(max_length=30, unique=True, null=True, blank=True, validators=[validate_username],
                                help_text="3 to 30 letters, digits, dots, dashes or underscores. Cannot be changed later.")
    email = models.EmailField(unique=True)
    display_name = models.CharField(max_length=120, blank=True)
    is_core_curator = models.BooleanField(default=False, help_text="May edit the shared Core Library.")
    last_farm = models.ForeignKey("Farm", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    alert_email = models.BooleanField("Reminder alerts by email", default=True)
    alert_push = models.BooleanField("Reminder alerts on my phone (push)", default=True,
                                     help_text="Needs notifications turned on in the app on each phone or computer.")

    USERNAME_FIELD = "username"
    REQUIRED_FIELDS = ["email"]
    objects = UserManager()

    def __str__(self):
        return self.display_name or self.username or "Member"

    def save(self, *args, **kwargs):
        self.username = normalize_username(self.username) or None
        super().save(*args, **kwargs)

    @property
    def name(self):
        return self.display_name or self.first_name or self.username or "Member"

    def can_curate(self):
        return self.is_core_curator or self.is_superuser


class Farm(models.Model):
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=60, unique=True)
    color = models.CharField(max_length=9, default="#2f6f4f")
    zip_code = models.CharField(max_length=10, blank=True)
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    timezone = models.CharField(max_length=40, default="America/Chicago")
    hardiness_zone = models.CharField(max_length=6, blank=True)
    # Average frost dates (month and day). Used to place crop seeding/transplant windows.
    last_frost = models.DateField(null=True, blank=True, help_text="Average last spring frost (year ignored).")
    first_frost = models.DateField(null=True, blank=True, help_text="Average first fall frost (year ignored).")
    default_bed_width_in = models.PositiveSmallIntegerField(default=30)
    anthropic_key_enc = models.TextField(blank=True)
    notes = models.TextField(blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name)[:50] or "farm"
            slug, n = base, 2
            while Farm.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f"{base}-{n}"
                n += 1
            self.slug = slug
        super().save(*args, **kwargs)

    @property
    def base_url(self):
        return f"/f/{self.slug}/"

    # Anthropic key: each farm brings its own (stored encrypted).
    def set_anthropic_key(self, value: str):
        self.anthropic_key_enc = crypto.encrypt(value.strip())

    def get_anthropic_key(self) -> str:
        return crypto.decrypt(self.anthropic_key_enc)

    @property
    def anthropic_key_masked(self):
        return crypto.mask(self.get_anthropic_key())

    def frost_dates_for(self, year):
        """(last_frost, first_frost) in a given year, or (None, None)."""
        lf = self.last_frost.replace(year=year) if self.last_frost else None
        ff = self.first_frost.replace(year=year) if self.first_frost else None
        return lf, ff


class Role(models.TextChoices):
    OWNER = "owner", "Owner"
    MANAGER = "manager", "Manager / Author"
    HELPER = "helper", "Helper"
    VIEWER = "viewer", "Viewer"


ROLE_RANK = {Role.VIEWER: 0, Role.HELPER: 1, Role.MANAGER: 2, Role.OWNER: 3}


class Membership(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="memberships")
    farm = models.ForeignKey(Farm, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.HELPER)
    daily_digest = models.BooleanField(default=True, help_text="Email me a morning summary for this farm")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("user", "farm")]
        ordering = ["farm__name"]

    def __str__(self):
        return f"{self.user} @ {self.farm} ({self.role})"

    def at_least(self, role) -> bool:
        return ROLE_RANK[self.role] >= ROLE_RANK[role]

    # convenience for templates
    @property
    def can_edit(self):  # manager+ : library, beds, plans, recipes
        return self.at_least(Role.MANAGER)

    @property
    def can_log(self):  # helper+ : observations, readings, harvests, tasks
        return self.at_least(Role.HELPER)

    @property
    def is_owner(self):
        return self.role == Role.OWNER


def _token():
    return secrets.token_urlsafe(32)


def _expiry():
    return timezone.now() + timedelta(days=14)


class Invitation(models.Model):
    """An invitation to join a farm. Creating one does not email it: sending is a separate, logged step."""
    farm = models.ForeignKey(Farm, on_delete=models.CASCADE, related_name="invitations")
    email = models.EmailField()
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.HELPER)
    # STANDARD.md B.1: only the SHA-256 of the link token is stored. The link itself exists only in the email, and
    # every (re)send makes a new one (`new_token`), so a database leak cannot be turned into working invite links.
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    invited_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
    created = models.DateTimeField(auto_now_add=True)
    expires = models.DateTimeField(default=_expiry)
    accepted_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    last_sent_at = models.DateTimeField(null=True, blank=True)
    send_count = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True, help_text="Why the last email attempt failed (blank if it worked)")

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return f"Invite {self.email} → {self.farm} ({self.role})"

    @property
    def is_open(self):
        """Not yet accepted or cancelled (may still be expired)."""
        return self.accepted_at is None and self.cancelled_at is None

    @property
    def is_valid(self):
        return self.is_open and self.expires > timezone.now()

    @property
    def status(self):
        if self.accepted_at:
            return "accepted"
        if self.cancelled_at:
            return "cancelled"
        if self.expires <= timezone.now():
            return "expired"
        if self.last_error:
            return "failed"
        return "sent" if self.send_count else "not_sent"

    STATUS_LABELS = {"accepted": "Accepted", "cancelled": "Cancelled", "expired": "Expired",
                     "failed": "Email failed", "sent": "Sent", "not_sent": "Not sent yet"}

    @property
    def status_label(self):
        return self.STATUS_LABELS[self.status]

    @staticmethod
    def hash_token(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def new_token(self) -> str:
        """Make a fresh link token; only its hash is kept. The caller saves `token_hash`."""
        raw = _token()
        self.token_hash = self.hash_token(raw)
        self._raw_token = raw
        return raw

    def save(self, *args, **kwargs):
        if not self.token_hash:
            self.new_token()
        super().save(*args, **kwargs)

    def accept_url(self):
        """The link for the email. Only available on the instance that just made the token."""
        from django.conf import settings
        raw = getattr(self, "_raw_token", None)
        if raw is None:
            raise ValueError("The invite link exists only when it is made (send the invitation to get a new one).")
        return f"{settings.SITE_URL}/accounts/invite/{raw}/"


class InvitationEvent(models.Model):
    """The invitation log: when it was created, each email attempt and its outcome, and how it ended."""
    class Action(models.TextChoices):
        CREATED = "created", "Created"
        SENT = "sent", "Email sent"
        FAILED = "failed", "Email failed"
        ROLE = "role", "Role changed"
        RENEWED = "renewed", "Expiry extended"
        ACCEPTED = "accepted", "Accepted"
        CANCELLED = "cancelled", "Cancelled"

    invitation = models.ForeignKey(Invitation, on_delete=models.CASCADE, related_name="events")
    action = models.CharField(max_length=12, choices=Action.choices)
    by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    at = models.DateTimeField(default=timezone.now)
    detail = models.TextField(blank=True)

    class Meta:
        ordering = ["-at", "-pk"]

    def __str__(self):
        return f"{self.invitation.email}: {self.get_action_display()} {self.at:%Y-%m-%d %H:%M}"


class PushSubscription(models.Model):
    """One browser/phone that agreed to receive push notifications for a user (Web Push)."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="push_subscriptions")
    endpoint = models.URLField(max_length=1000, unique=True)
    p256dh = models.CharField(max_length=200)
    auth = models.CharField(max_length=100)
    label = models.CharField(max_length=120, blank=True, help_text="Which device, from its browser")
    created = models.DateTimeField(auto_now_add=True)
    last_ok = models.DateTimeField(null=True, blank=True)
    failures = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return f"{self.user} · {self.label or self.endpoint[:40]}"


class LoginFailure(models.Model):
    """One failed sign-in, for the per-username lockout (accounts/throttle.py, STANDARD.md B.2)."""
    username = models.CharField(max_length=254, db_index=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    timestamp = models.DateTimeField(default=timezone.now, db_index=True)


def _link_expiry():
    return timezone.now() + timedelta(minutes=15)


class LoginLink(models.Model):
    """A single-use sign-in link emailed to a user. Only the SHA-256 of the token is stored (STANDARD.md B.1)."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="login_links")
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    created = models.DateTimeField(default=timezone.now, db_index=True)
    expires = models.DateTimeField(default=_link_expiry)
    used_at = models.DateTimeField(null=True, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    # The same sign-in as a short code to type into an installed app (phones open emailed links in the browser, whose
    # session an installed PWA may not share). Keyed hash only (the code is short); `attempts` caps wrong guesses.
    code_hash = models.CharField(max_length=64, blank=True, editable=False)
    attempts = models.PositiveSmallIntegerField(default=0)

    CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O/1/I/L
    CODE_LENGTH = 8
    MAX_ATTEMPTS = 5

    @staticmethod
    def hash_token(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    @staticmethod
    def hash_code(user_id, code: str) -> str:
        from django.conf import settings
        return hmac.new(settings.SECRET_KEY.encode(), f"login-code:{user_id}:{code}".encode(), hashlib.sha256).hexdigest()

    @classmethod
    def normalize_code(cls, text) -> str:
        """Upper-case and drop spaces/dashes. Returns "" unless it is a well-formed code."""
        code = re.sub(r"[\s-]", "", str(text or "")).upper()
        ok = len(code) == cls.CODE_LENGTH and all(c in cls.CODE_ALPHABET for c in code)
        return code if ok else ""

    @classmethod
    def issue(cls, user, ip=None):
        """Make a link for `user`, killing any older unused ones. Returns (link, raw_token); `link.raw_code` has the code."""
        cls.objects.filter(user=user, used_at=None, expires__gt=timezone.now()).update(expires=timezone.now())
        raw = _token()
        code = "".join(secrets.choice(cls.CODE_ALPHABET) for _ in range(cls.CODE_LENGTH))
        link = cls.objects.create(user=user, token_hash=cls.hash_token(raw), code_hash=cls.hash_code(user.pk, code), ip=ip)
        link.raw_code = code
        return link, raw
