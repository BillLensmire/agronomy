"""Alert rules: "when this measurement crosses this line, tell me, and here is the knowledge behind it".

Rules are plain data (a metric, a comparison, a number): no free-form code. Each can cite the claim that
motivates it, so every alert shows its reason."""
from django.conf import settings
from django.db import models

from core.models import FarmScoped


class Metric(models.TextChoices):
    BRIX = "brix", "Brix (latest per bed)"
    PH = "ph", "Soil pH (field test)"
    EC = "ec", "EC µS/cm (field test)"
    COMPACTION = "compaction", "Penetrometer psi (field test)"
    WORMS = "worms", "Earthworms per ft² (field test)"
    SLAKE = "slake", "Slake score 0–5 (field test)"
    MOISTURE = "moisture", "Soil moisture % (field test)"
    PEST = "pest", "Pest pressure 0–5 (observation)"
    DISEASE = "disease", "Disease pressure 0–5 (observation)"
    WEED = "weed", "Weed pressure 0–5 (observation)"
    VIGOR = "vigor", "Vigor 1–5 (observation)"
    LAB = "lab", "A value in a lab test (name it below)"
    FROST = "frost", "Forecast low °F (whole farm)"
    RAIN = "rain", "Forecast rain inches in a day (whole farm)"


class Op(models.TextChoices):
    LT = "lt", "is below"
    GT = "gt", "is above"


class Rule(FarmScoped):
    name = models.CharField(max_length=120)
    metric = models.CharField(max_length=12, choices=Metric.choices)
    lab_key = models.CharField(max_length=40, blank=True, help_text='For lab values: the name as it appears, e.g. "Ca_sat_pct"')
    op = models.CharField(max_length=2, choices=Op.choices, default=Op.LT)
    threshold = models.FloatField()
    days = models.PositiveSmallIntegerField(default=14, help_text="Look back (records) or ahead (forecasts) this many days")
    claim = models.ForeignKey("knowledge.Claim", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                              help_text="The knowledge behind this rule")
    action = models.TextField(blank=True, help_text="What you'd like to do when it fires")
    active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def url(self):
        return f"{self.farm.base_url}alerts/rules/{self.pk}/"

    def describe(self):
        what = self.lab_key or self.get_metric_display()
        return f"{what} {self.get_op_display()} {self.threshold:g}"


class Alert(FarmScoped):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        DISMISSED = "dismissed", "Dismissed"
        RESOLVED = "resolved", "Cleared"

    rule = models.ForeignKey(Rule, on_delete=models.CASCADE, related_name="alerts")
    bed = models.ForeignKey("garden.Bed", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    key = models.CharField(max_length=40, db_index=True)
    message = models.CharField(max_length=300)
    value = models.FloatField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN, db_index=True)

    class Meta:
        ordering = ["-created"]
