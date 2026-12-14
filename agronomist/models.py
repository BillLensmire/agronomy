"""AI Agronomist: chat, lab-test interpretation, plan generation and photo diagnosis.

Every row belongs to one farm. Claude runs in the background worker (core.jobs), so each AI request has a
status the page polls. Anything Claude proposes (tasks, plantings) stays a Proposal until a manager approves it.
"""
from decimal import Decimal

from django.conf import settings
from django.db import models

from core.models import FarmScoped, StoredFile


class Feature(models.TextChoices):
    CHAT = "chat", "Chat"
    LAB = "lab", "Test interpretation"
    PLAN = "plan", "Plan generation"
    PHOTO = "photo", "Photo diagnosis"
    CLAIMS = "claims", "Claim extraction"


class RunStatus(models.TextChoices):
    PENDING = "pending", "Waiting"
    RUNNING = "running", "Thinking…"
    DONE = "done", "Done"
    FAILED = "failed", "Failed"


class AIUsage(FarmScoped):
    """One Claude API call: who, which feature, tokens and estimated cost (billed to the farm's own key)."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="+")
    feature = models.CharField(max_length=10, choices=Feature.choices)
    model = models.CharField(max_length=60)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    cache_read_tokens = models.PositiveIntegerField(default=0)
    cache_write_tokens = models.PositiveIntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=10, decimal_places=4, default=Decimal("0"))
    ok = models.BooleanField(default=True)
    error = models.CharField(max_length=500, blank=True)
    request_id = models.CharField(max_length=80, blank=True)

    class Meta:
        ordering = ["-created"]
        verbose_name = "AI usage"
        verbose_name_plural = "AI usage"

    def __str__(self):
        return f"{self.get_feature_display()} {self.created:%Y-%m-%d} ${self.cost_usd}"


class ChatSession(FarmScoped):
    """A conversation with the agronomist. Private to its owner unless shared with the farm."""
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    title = models.CharField(max_length=200, blank=True)
    shared = models.BooleanField(default=False, help_text="Everyone on the farm can read this conversation")

    class Meta:
        ordering = ["-updated"]

    def __str__(self):
        return self.title or f"Chat {self.pk}"

    def url(self):
        return f"{self.farm.base_url}agronomist/chat/{self.pk}/"

    @classmethod
    def visible_to(cls, farm, user):
        return cls.objects.for_farm(farm).filter(models.Q(owner=user) | models.Q(shared=True))


class ChatMessage(models.Model):
    class Role(models.TextChoices):
        USER = "user", "You"
        ASSISTANT = "assistant", "Agronomist"

    session = models.ForeignKey(ChatSession, on_delete=models.CASCADE, related_name="messages")
    role = models.CharField(max_length=10, choices=Role.choices)
    content = models.TextField(blank=True)
    # [{"n": 1, "label": "Library: …", "url": "/f/…"}] — the sources given to Claude for this answer
    sources = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=10, choices=RunStatus.choices, default=RunStatus.DONE)
    error = models.TextField(blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="+")
    photos = models.ManyToManyField(StoredFile, blank=True, related_name="+")
    proposal = models.ForeignKey("Proposal", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created", "pk"]

    def __str__(self):
        return f"{self.role}: {self.content[:60]}"

    @property
    def busy(self):
        return self.status in (RunStatus.PENDING, RunStatus.RUNNING)


class Proposal(FarmScoped):
    """Tasks and plantings Claude suggests. Nothing becomes real until someone approves it."""
    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for review"
        APPLIED = "applied", "Approved"
        DISCARDED = "discarded", "Discarded"

    source = models.CharField(max_length=10, choices=Feature.choices)
    title = models.CharField(max_length=200)
    summary = models.TextField(blank=True, help_text="Markdown")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    run_status = models.CharField(max_length=10, choices=RunStatus.choices, default=RunStatus.DONE)
    error = models.TextField(blank=True)
    request = models.TextField(blank=True, help_text="What was asked for (plan generation)")
    horizon_weeks = models.PositiveSmallIntegerField(default=8)
    lab_test = models.ForeignKey("garden.LabTest", null=True, blank=True, on_delete=models.CASCADE,
                                 related_name="ai_proposals")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")
    reviewed = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return self.title

    def url(self):
        return f"{self.farm.base_url}agronomist/proposals/{self.pk}/"

    @property
    def busy(self):
        return self.run_status in (RunStatus.PENDING, RunStatus.RUNNING)


class ProposedTask(models.Model):
    proposal = models.ForeignKey(Proposal, on_delete=models.CASCADE, related_name="tasks")
    title = models.CharField(max_length=200)
    notes = models.TextField(blank=True)
    area = models.CharField(max_length=10, default="general")
    due_date = models.DateField(null=True, blank=True)
    beds = models.ManyToManyField("garden.Bed", blank=True, related_name="+")
    priority = models.PositiveSmallIntegerField(default=0)
    accepted = models.BooleanField(default=True)
    task = models.ForeignKey("planner.Task", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["due_date", "pk"]

    def __str__(self):
        return self.title


class ProposedPlanting(models.Model):
    proposal = models.ForeignKey(Proposal, on_delete=models.CASCADE, related_name="plantings")
    bed = models.ForeignKey("garden.Bed", on_delete=models.CASCADE, related_name="+")
    crop = models.ForeignKey("garden.Crop", on_delete=models.CASCADE, related_name="+")
    variety = models.ForeignKey("garden.Variety", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    year = models.PositiveSmallIntegerField()
    start_indoors_date = models.DateField(null=True, blank=True)
    sow_date = models.DateField(null=True, blank=True)
    transplant_date = models.DateField(null=True, blank=True)
    first_harvest_date = models.DateField(null=True, blank=True)
    bed_feet = models.DecimalField(max_digits=6, decimal_places=1, null=True, blank=True)
    notes = models.TextField(blank=True)
    accepted = models.BooleanField(default=True)
    planting = models.ForeignKey("garden.Planting", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["bed__name", "pk"]

    def __str__(self):
        return f"{self.crop} in {self.bed}"


class LabInterpretation(FarmScoped):
    """Claude reading one lab test: values pulled from the report, then an organic plan."""
    lab_test = models.ForeignKey("garden.LabTest", on_delete=models.CASCADE, related_name="ai_interpretations")
    status = models.CharField(max_length=10, choices=RunStatus.choices, default=RunStatus.PENDING)
    error = models.TextField(blank=True)
    extracted = models.JSONField(default=dict, blank=True, help_text="Values read from the report")
    summary = models.TextField(blank=True, help_text="Markdown interpretation")
    findings = models.JSONField(default=list, blank=True)
    proposal = models.ForeignKey(Proposal, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                      related_name="+")
    re_extract = models.BooleanField(default=False, help_text="Read the report again even if values exist")

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return f"Interpretation of {self.lab_test}"

    def url(self):
        return f"{self.farm.base_url}agronomist/lab/{self.pk}/"

    @property
    def busy(self):
        return self.status in (RunStatus.PENDING, RunStatus.RUNNING)


class PhotoDiagnosis(FarmScoped):
    photos = models.ManyToManyField(StoredFile, related_name="+")
    bed = models.ForeignKey("garden.Bed", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    planting = models.ForeignKey("garden.Planting", null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="+")
    question = models.TextField(blank=True, help_text="What you see, when it started, anything you've tried")
    status = models.CharField(max_length=10, choices=RunStatus.choices, default=RunStatus.PENDING)
    error = models.TextField(blank=True)
    summary = models.TextField(blank=True, help_text="Markdown")
    issues = models.JSONField(default=list, blank=True)
    pyramid_level = models.PositiveSmallIntegerField(default=0)
    proposal = models.ForeignKey(Proposal, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    observation = models.ForeignKey("garden.Observation", null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                      related_name="+")

    class Meta:
        ordering = ["-created"]
        verbose_name_plural = "photo diagnoses"

    def __str__(self):
        return f"Photo diagnosis {self.created:%Y-%m-%d}"

    def url(self):
        return f"{self.farm.base_url}agronomist/photos/{self.pk}/"

    @property
    def busy(self):
        return self.status in (RunStatus.PENDING, RunStatus.RUNNING)


class LogDraft(FarmScoped):
    """A record Claude drafted from something the user said ("bed 14, Brix 9 on new leaf"). Nothing is saved to the
    farm's records until a helper or above confirms it."""
    class Kind(models.TextChoices):
        BRIX = "brix", "Brix reading"
        OBSERVATION = "observation", "Observation"
        HARVEST = "harvest", "Harvest"
        HYPOTHESIS = "hypothesis", "Hypothesis to test"
        RECOMMENDATION = "recommendation", "Recommendation"

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for you"
        SAVED = "saved", "Saved"
        DISCARDED = "discarded", "Discarded"

    message = models.ForeignKey(ChatMessage, on_delete=models.CASCADE, related_name="drafts")
    kind = models.CharField(max_length=14, choices=Kind.choices)
    bed = models.ForeignKey("garden.Bed", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    data = models.JSONField(default=dict)
    summary = models.CharField(max_length=300)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    saved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="+")
    record_url = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["pk"]

    def __str__(self):
        return self.summary
