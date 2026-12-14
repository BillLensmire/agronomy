"""Closing the loop: a Hypothesis ("if X, then Y should improve") is tested in Trials on treatment beds against
control beds; each Trial ends with an Outcome. Recommendations carry the reasons behind them (claims and the
farm's own records) and get rated afterwards. Everything is private to one farm."""
from django.conf import settings
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone

from core.models import FarmScoped


class Metric(models.TextChoices):
    BRIX = "brix", "Brix (mean °)"
    YIELD = "yield", "Yield (lb per 100 bed-ft)"
    VIGOR = "vigor", "Vigor (1–5, mean)"
    PEST = "pest", "Pest pressure (0–5, mean)"
    DISEASE = "disease", "Disease pressure (0–5, mean)"
    WEED = "weed", "Weed pressure (0–5, mean)"


class Direction(models.TextChoices):
    UP = "up", "should go up"
    DOWN = "down", "should go down"


class Hypothesis(FarmScoped):
    class Status(models.TextChoices):
        IDEA = "idea", "Idea"
        RUNNING = "running", "Being tested"
        CONCLUDED = "concluded", "Concluded"
        ABANDONED = "abandoned", "Set aside"

    statement = models.CharField(max_length=300, help_text="If we do X, then Y happens")
    practice = models.TextField(blank=True, help_text="Exactly what you will do (input, rate, timing, method)")
    metric = models.CharField(max_length=8, choices=Metric.choices, default=Metric.BRIX)
    direction = models.CharField(max_length=4, choices=Direction.choices, default=Direction.UP)
    claims = models.ManyToManyField("knowledge.Claim", blank=True, related_name="hypotheses",
                                    help_text="The claims that inspired it")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.IDEA, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")

    class Meta:
        ordering = ["-updated"]
        verbose_name_plural = "hypotheses"

    def __str__(self):
        return self.statement

    def url(self):
        return f"{self.farm.base_url}trials/h/{self.pk}/"


class Trial(FarmScoped):
    class Outcome(models.TextChoices):
        OPEN = "", "Not concluded"
        WORKED = "worked", "Worked"
        FAILED = "failed", "Didn't work"
        MIXED = "mixed", "Mixed"
        INCONCLUSIVE = "inconclusive", "Inconclusive"

    hypothesis = models.ForeignKey(Hypothesis, on_delete=models.CASCADE, related_name="trials")
    name = models.CharField(max_length=120, help_text="e.g. Kelp foliar on tomatoes, 2027")
    start_date = models.DateField(default=timezone.localdate)
    end_date = models.DateField(null=True, blank=True, help_text="Blank = still running")
    treatment_beds = models.ManyToManyField("garden.Bed", blank=True, related_name="+")
    control_beds = models.ManyToManyField("garden.Bed", blank=True, related_name="+",
                                          help_text="Similar beds that get no treatment")
    notes = models.TextField(blank=True)
    outcome = models.CharField(max_length=12, choices=Outcome.choices, blank=True, default="", db_index=True)
    outcome_note = models.TextField(blank=True, help_text="What you saw and what you learned")
    concluded = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["-start_date", "-pk"]

    def __str__(self):
        return self.name

    def url(self):
        return f"{self.farm.base_url}trials/t/{self.pk}/"


class Recommendation(FarmScoped):
    class Status(models.TextChoices):
        OPEN = "open", "To do"
        DONE = "done", "Done"
        DISMISSED = "dismissed", "Dismissed"

    class Feedback(models.TextChoices):
        UNKNOWN = "", "Not rated yet"
        WORKED = "worked", "It worked"
        PARTLY = "partly", "Partly"
        NO = "no", "It didn't help"

    title = models.CharField(max_length=200)
    body = models.TextField(blank=True, help_text="Markdown")
    bed = models.ForeignKey("garden.Bed", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    claims = models.ManyToManyField("knowledge.Claim", blank=True, related_name="recommendations")
    # [{"label": "Claim (Core): …", "url": "/f/…"}] — claims and records the advice rests on
    reasons = models.JSONField(default=list, blank=True)
    ai = models.BooleanField(default=False, help_text="Drafted by the agronomist (and confirmed by a person)")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN, db_index=True)
    hypothesis = models.ForeignKey(Hypothesis, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="recommendations")
    feedback = models.CharField(max_length=8, choices=Feedback.choices, blank=True, default="")
    feedback_note = models.CharField(max_length=500, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")

    class Meta:
        ordering = ["status", "-created"]

    def __str__(self):
        return self.title


@receiver(post_delete, sender=Trial)
def _trial_deleted(sender, instance, **kwargs):
    from .services import drop_trial_tasks
    drop_trial_tasks(instance)
