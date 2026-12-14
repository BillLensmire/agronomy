"""Shared building blocks: farm scoping, stored files, background jobs."""
from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class FarmScopedQuerySet(models.QuerySet):
    def for_farm(self, farm):
        """Rows that belong to this farm only."""
        return self.filter(farm=farm)

    def visible_to(self, farm):
        """Core rows (farm is NULL) plus this farm's own rows — for models shared from Core."""
        return self.filter(Q(farm__isnull=True) | Q(farm=farm))

    def core(self):
        return self.filter(farm__isnull=True)


class FarmScoped(models.Model):
    """Every row belongs to one farm. Farm-private data (beds, tasks, applications) uses this."""
    farm = models.ForeignKey("accounts.Farm", on_delete=models.CASCADE, related_name="+")
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    import_batch = models.CharField(max_length=60, blank=True, db_index=True,
                                    help_text="Set on seeded/imported rows so a whole batch can be removed.")

    objects = FarmScopedQuerySet.as_manager()

    class Meta:
        abstract = True


class CoreOrFarm(models.Model):
    """Shared content: farm=NULL means Core (curated, visible to every farm); otherwise farm-private.
    Farms copy Core rows into their own farm to adapt them (copied_from keeps the link)."""
    farm = models.ForeignKey("accounts.Farm", on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    import_batch = models.CharField(max_length=60, blank=True, db_index=True)
    version = models.PositiveIntegerField(default=1, help_text="Raised when Core content changes.")
    copied_version = models.PositiveIntegerField(null=True, blank=True)

    objects = FarmScopedQuerySet.as_manager()

    class Meta:
        abstract = True

    @property
    def is_core(self):
        return self.farm_id is None

    def core_updated_since_copy(self):
        src = getattr(self, "copied_from", None)
        return bool(src and self.copied_version and src.version > self.copied_version)


class StoredFile(models.Model):
    """A file on disk (content addressed). farm=NULL = Core file, readable by every signed-in user."""
    farm = models.ForeignKey("accounts.Farm", on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    path = models.CharField(max_length=500)  # relative to settings.FILES_DIR
    original_name = models.CharField(max_length=300)
    mime = models.CharField(max_length=120, blank=True)
    size = models.BigIntegerField(default=0)
    sha256 = models.CharField(max_length=64, db_index=True)
    thumb_path = models.CharField(max_length=500, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")
    created = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.original_name

    @property
    def is_image(self):
        return self.mime.startswith("image/")

    @property
    def is_pdf(self):
        return self.mime == "application/pdf"

    def url(self):
        return f"/files/{self.pk}/{self.original_name}"

    def thumb_url(self):
        return f"/files/{self.pk}/thumb" if self.thumb_path else ""


class Job(models.Model):
    """Background work (fetching pages, PDF text, embeddings, notifications), run by `manage.py worker`."""
    class Status(models.TextChoices):
        PENDING = "pending"
        RUNNING = "running"
        DONE = "done"
        FAILED = "failed"

    kind = models.CharField(max_length=40, db_index=True)
    payload = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    error = models.TextField(blank=True)
    run_after = models.DateTimeField(null=True, blank=True)
    created = models.DateTimeField(auto_now_add=True)
    started = models.DateTimeField(null=True, blank=True)
    finished = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created"]

    def __str__(self):
        return f"{self.kind} #{self.pk} ({self.status})"


class AuditLog(models.Model):
    """Who did what, when and from where (STANDARD.md D.1). Written by core/audit.py, never edited."""
    timestamp = models.DateTimeField(default=timezone.now, db_index=True)
    user = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    user_email = models.CharField(max_length=254, blank=True)  # kept even if the user row is ever removed
    # A plain number, not a foreign key: the history must survive (and never block) deleting a farm.
    farm_id = models.BigIntegerField(null=True, blank=True)
    action = models.CharField(max_length=20, db_index=True)
    model = models.CharField(max_length=60, blank=True)
    object_id = models.CharField(max_length=40, blank=True)
    object_repr = models.CharField(max_length=200, blank=True)
    changes = models.JSONField(default=dict, blank=True)  # {field: [before, after]}; never passwords or tokens (D.3)
    detail = models.CharField(max_length=300, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ["-timestamp", "-pk"]
        indexes = [models.Index(fields=["farm_id", "-timestamp"])]

    def __str__(self):
        return f"{self.timestamp:%Y-%m-%d %H:%M} {self.user_email or 'system'} {self.action} {self.model} {self.object_repr}"
