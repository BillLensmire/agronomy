import hashlib
import secrets
from datetime import timedelta

from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models
from django.utils import timezone
from django.utils.text import slugify

from core import crypto


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create(self, email, password, **extra):
        if not email:
            raise ValueError("Email is required")
        email = self.normalize_email(email).lower()
        user = self.model(email=email, username=email, **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra):
        extra.setdefault("is_staff", False)
        extra.setdefault("is_superuser", False)
        return self._create(email, password, **extra)

    def create_superuser(self, email, password=None, **extra):
        extra.update(is_staff=True, is_superuser=True, is_core_curator=True)
        return self._create(email, password, **extra)


class User(AbstractUser):
    """Signs in with email. Core Curators edit the shared Core Library; superusers manage farms."""
    email = models.EmailField(unique=True)
    display_name = models.CharField(max_length=120, blank=True)
    is_core_curator = models.BooleanField(default=False, help_text="May edit the shared Core Library.")
    last_farm = models.ForeignKey("Farm", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    alert_email = models.BooleanField("Reminder alerts by email", default=True)
    alert_push = models.BooleanField("Reminder alerts on my phone (push)", default=True,
                                     help_text="Needs notifications turned on in the app on each phone or computer.")

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []
    objects = UserManager()

    def __str__(self):
        return self.display_name or self.email

    @property
    def name(self):
        return self.display_name or self.first_name or self.email.split("@")[0]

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
