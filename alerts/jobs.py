"""Evaluate every farm's rules every few hours (picked up by `manage.py worker`)."""
from django.utils import timezone

from accounts.models import Farm
from core.jobs import periodic

from .engine import evaluate_farm
from .models import Rule


@periodic(3 * 3600)
def evaluate_all(today=None) -> int:
    import zoneinfo
    n = 0
    for farm in Farm.objects.filter(pk__in=Rule.objects.filter(active=True).values("farm")):
        try:
            tz = zoneinfo.ZoneInfo(farm.timezone)
        except (zoneinfo.ZoneInfoNotFoundError, ValueError):
            tz = None
        with timezone.override(tz):
            n += len(evaluate_farm(farm, today or timezone.localdate())[0])
    return n
