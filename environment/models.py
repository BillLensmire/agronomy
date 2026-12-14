"""Environment data: daily weather (Open-Meteo), sensor devices and their readings, and manual readings."""
import hashlib
import secrets

from django.conf import settings
from django.db import models

from core.models import FarmScoped

FROST_F = 33  # a forecast low at or below this is a frost risk (leaf temperature runs colder than air)
GDD_BASE_F, GDD_CAP_F = 50, 86
FROST_SEASON = ((3, 15), (11, 15))  # frost warnings only matter while something is growing


def in_frost_season(d) -> bool:
    (m1, d1), (m2, d2) = FROST_SEASON
    return (m1, d1) <= (d.month, d.day) <= (m2, d2)


class WeatherDaily(FarmScoped):
    date = models.DateField()
    tmin_f = models.FloatField(null=True, blank=True)
    tmax_f = models.FloatField(null=True, blank=True)
    precip_in = models.FloatField(null=True, blank=True)
    et0_in = models.FloatField(null=True, blank=True, help_text="Reference evapotranspiration")
    soil_temp_f = models.FloatField(null=True, blank=True, help_text="Mean soil temperature at 6 cm (≈2.5 in)")
    wind_max_mph = models.FloatField(null=True, blank=True)
    is_forecast = models.BooleanField(default=False)
    source = models.CharField(max_length=20, default="open-meteo")

    class Meta:
        ordering = ["date"]
        unique_together = [("farm", "date")]

    def __str__(self):
        return f"{self.farm} {self.date}"

    @property
    def frost(self):
        return self.tmin_f is not None and self.tmin_f <= FROST_F

    @property
    def frost_alert(self):
        """A frost worth warning about: forecast frost in the growing season (not every winter night)."""
        return self.frost and in_frost_season(self.date)

    @property
    def gdd(self):
        """Growing degree days, base 50 °F, highs capped at 86 °F and lows raised to 50 °F."""
        if self.tmin_f is None or self.tmax_f is None:
            return 0.0
        hi, lo = min(self.tmax_f, GDD_CAP_F), max(self.tmin_f, GDD_BASE_F)
        return max(0.0, (max(hi, GDD_BASE_F) + lo) / 2 - GDD_BASE_F)

    def summary(self):
        parts = []
        if self.tmax_f is not None and self.tmin_f is not None:
            parts.append(f"{self.tmax_f:.0f}° / {self.tmin_f:.0f}°F")
        if self.precip_in:
            parts.append(f"rain {self.precip_in:.2f} in")
        if self.soil_temp_f is not None:
            parts.append(f"soil {self.soil_temp_f:.0f}°F")
        return ", ".join(parts) or "no data"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class SensorDevice(FarmScoped):
    """A Raspberry Pi or other logger that posts readings with its own token (only the hash is stored)."""
    name = models.CharField(max_length=80)
    block = models.ForeignKey("garden.Block", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    bed = models.ForeignKey("garden.Bed", null=True, blank=True, on_delete=models.SET_NULL, related_name="sensors")
    token_prefix = models.CharField(max_length=12, blank=True)
    token_hash = models.CharField(max_length=64, unique=True, null=True, blank=True)
    active = models.BooleanField(default=True)
    last_seen = models.DateTimeField(null=True, blank=True)
    last_ip = models.GenericIPAddressField(null=True, blank=True)
    notes = models.TextField(blank=True, help_text="Sensors attached, wiring, where it is mounted…")

    class Meta:
        ordering = ["name"]
        unique_together = [("farm", "name")]

    def __str__(self):
        return self.name

    def issue_token(self) -> str:
        """Make a new token (the old one stops working). The plain token is returned once and never stored."""
        token = "ra_" + secrets.token_urlsafe(30)
        self.token_prefix = token[:10]
        self.token_hash = hash_token(token)
        return token

    @classmethod
    def by_token(cls, token: str):
        if not token or not token.startswith("ra_"):
            return None
        return cls.objects.filter(token_hash=hash_token(token), active=True).select_related("farm").first()

    def latest(self):
        """{metric: newest reading}"""
        out = {}
        for r in self.readings.order_by("metric", "-taken_at").distinct("metric"):
            out[r.metric] = r
        return out


class SensorReading(models.Model):
    """Every metric from every device in one table: soil_moisture, soil_temp_f, air_temp_f, humidity…"""
    farm = models.ForeignKey("accounts.Farm", on_delete=models.CASCADE, related_name="+")
    device = models.ForeignKey(SensorDevice, on_delete=models.CASCADE, related_name="readings")
    metric = models.CharField(max_length=40)
    value = models.FloatField()
    unit = models.CharField(max_length=12, blank=True)
    taken_at = models.DateTimeField()
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-taken_at"]
        indexes = [models.Index(fields=["device", "metric", "-taken_at"]),
                   models.Index(fields=["farm", "-taken_at"])]

    def __str__(self):
        return f"{self.metric}={self.value}{self.unit} @ {self.taken_at:%Y-%m-%d %H:%M}"


METRIC_SUGGESTIONS = [
    ("rain_in", "in"), ("soil_moisture", "%"), ("soil_temp_f", "°F"), ("air_temp_f", "°F"), ("humidity", "%"),
    ("leaf_wetness", "%"), ("light_lux", "lux"), ("wind_mph", "mph"), ("water_ec", "µS/cm"), ("water_ph", "pH"),
]


class ManualReading(FarmScoped):
    """Anything measured by hand: the rain gauge, a soil thermometer, a tensiometer…"""
    date = models.DateField()
    time = models.TimeField(null=True, blank=True)
    block = models.ForeignKey("garden.Block", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    bed = models.ForeignKey("garden.Bed", null=True, blank=True, on_delete=models.SET_NULL, related_name="manual_readings")
    metric = models.CharField(max_length=40, help_text="e.g. rain_in, soil_moisture, soil_temp_f")
    value = models.FloatField()
    unit = models.CharField(max_length=12, blank=True)
    notes = models.CharField(max_length=300, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")

    class Meta:
        ordering = ["-date", "-time", "-created"]

    def __str__(self):
        return f"{self.metric} {self.value}{self.unit} {self.date}"
