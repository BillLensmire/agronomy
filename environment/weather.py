"""Daily weather from Open-Meteo (free, no API key): last two weeks, 10-day forecast, and season backfill.

The worker refreshes each farm every WEATHER_REFRESH_HOURS. Forecast frost (low ≤ 33 °F) in the growing
season puts a "cover tender crops" reminder on the Crops board; it disappears again if the forecast warms.
"""
import logging
from collections import defaultdict
from datetime import date, time, timedelta

import httpx
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from core.jobs import enqueue, handler, periodic
from core.models import Job

from .models import FROST_F, WeatherDaily

log = logging.getLogger("environment.weather")
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
DAILY = "temperature_2m_max,temperature_2m_min,precipitation_sum,et0_fao_evapotranspiration,wind_speed_10m_max"
UNITS = {"temperature_unit": "fahrenheit", "precipitation_unit": "inch", "wind_speed_unit": "mph"}


class WeatherError(Exception):
    pass


def _get(url, params):
    try:
        r = httpx.get(url, params=params, timeout=30, headers={"User-Agent": "RegenAgro weather"})
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise WeatherError(f"Open-Meteo request failed: {exc}") from exc


def locate(farm) -> bool:
    """Fill in latitude/longitude from the farm's ZIP code if they are missing."""
    if farm.latitude is not None and farm.longitude is not None:
        return True
    if not farm.zip_code:
        return False
    data = _get(GEOCODE_URL, {"name": farm.zip_code.strip(), "count": 1, "countryCode": "US", "format": "json"})
    hits = data.get("results") or []
    if not hits:
        return False
    farm.latitude, farm.longitude = round(hits[0]["latitude"], 4), round(hits[0]["longitude"], 4)
    farm.save(update_fields=["latitude", "longitude"])
    return True


def _soil_by_day(hourly) -> dict:
    temps = defaultdict(list)
    for t, v in zip(hourly.get("time", []), hourly.get("soil_temperature_6cm", [])):
        if v is not None:
            temps[t[:10]].append(v)
    return {d: sum(v) / len(v) for d, v in temps.items()}


def parse(data, today) -> list[dict]:
    """Open-Meteo JSON → [{date, tmin_f, …}]"""
    d = data.get("daily") or {}
    soil = _soil_by_day(data.get("hourly") or {})
    out = []
    for i, day in enumerate(d.get("time", [])):
        def col(name):
            vals = d.get(name) or []
            return vals[i] if i < len(vals) else None
        when = date.fromisoformat(day)
        out.append({"date": when, "tmax_f": col("temperature_2m_max"), "tmin_f": col("temperature_2m_min"),
                    "precip_in": col("precipitation_sum"), "et0_in": col("et0_fao_evapotranspiration"),
                    "wind_max_mph": col("wind_speed_10m_max"), "soil_temp_f": soil.get(day),
                    "is_forecast": when >= today})
    return out


@transaction.atomic
def store(farm, rows) -> int:
    for r in rows:
        WeatherDaily.objects.update_or_create(farm=farm, date=r["date"], defaults={k: v for k, v in r.items()
                                                                                   if k != "date"})
    return len(rows)


def fetch(farm, past_days=14, forecast_days=10) -> int:
    if not locate(farm):
        raise WeatherError("Set the farm's ZIP code or latitude/longitude in Farm settings.")
    with timezone.override(_tz(farm)):
        today = timezone.localdate()
    data = _get(FORECAST_URL, {"latitude": farm.latitude, "longitude": farm.longitude, "daily": DAILY,
                               "hourly": "soil_temperature_6cm", "timezone": farm.timezone,
                               "past_days": past_days, "forecast_days": forecast_days, **UNITS})
    n = store(farm, parse(data, today))
    frost_reminders(farm, today)
    return n


def backfill(farm, start: date, end: date | None = None) -> int:
    """Historical days (for season GDD and rainfall totals) from the archive API, which lags ~5 days."""
    if not locate(farm):
        raise WeatherError("Set the farm's ZIP code or latitude/longitude in Farm settings.")
    with timezone.override(_tz(farm)):
        today = timezone.localdate()
    end = min(end or today, today - timedelta(days=6))
    if end < start:
        return 0
    data = _get(ARCHIVE_URL, {"latitude": farm.latitude, "longitude": farm.longitude, "daily": DAILY,
                              "hourly": "soil_temperature_0_to_7cm", "timezone": farm.timezone,
                              "start_date": start.isoformat(), "end_date": end.isoformat(), **UNITS})
    data.setdefault("hourly", {})["soil_temperature_6cm"] = data.get("hourly", {}).get("soil_temperature_0_to_7cm", [])
    rows = parse(data, today)
    existing = set(WeatherDaily.objects.for_farm(farm).filter(date__gte=start, date__lte=end)
                   .values_list("date", flat=True))
    return store(farm, [r for r in rows if r["date"] not in existing])  # never overwrite fresher data


def _tz(farm):
    from planner.scheduler import _tz as tz
    return tz(farm)


def frost_reminders(farm, today) -> int:
    """A reminder the day before each forecast frost in the growing season (Crops board)."""
    from planner.models import Area
    from planner.services import _upsert_auto
    n = 0
    for w in WeatherDaily.objects.for_farm(farm).filter(date__gte=today, date__lte=today + timedelta(days=7)):
        frost = w.frost_alert
        due = max(today, w.date - timedelta(days=1)) if frost else None
        title = f"❄ Frost risk {w.date:%a %b %-d} (low {w.tmin_f:.0f}°F): cover tender crops" if frost else ""
        _upsert_auto(w, "frost", farm, title, due, Area.CROPS,
                     notes=f"Forecast low {w.tmin_f}°F (frost risk at ≤{FROST_F}°F). Row cover, irrigate the evening "
                           "before, and harvest anything tender." if frost else "",
                     due_time=time(16, 0) if frost else None)
        n += bool(frost)
    return n


# ---------------------------------------------------------------- worker
@handler("weather.fetch")
def _job_fetch(job):
    from accounts.models import Farm
    farm = Farm.objects.get(pk=job.payload["farm"])
    fetch(farm)
    if job.payload.get("backfill"):
        backfill(farm, date.fromisoformat(job.payload["backfill"]))


def queue_fetch(farm, backfill_from: date | None = None) -> Job | None:
    """Queue a refresh unless one is already waiting."""
    pending = Job.objects.filter(kind="weather.fetch", status__in=[Job.Status.PENDING, Job.Status.RUNNING],
                                 payload__farm=farm.pk)
    if pending.exists():
        return None
    payload = {"farm": farm.pk}
    if backfill_from:
        payload["backfill"] = backfill_from.isoformat()
    return enqueue("weather.fetch", **payload)


@periodic(30 * 60)
def refresh_all() -> int:
    """Queue a refresh for each farm with a location whose weather is older than WEATHER_REFRESH_HOURS.
    A farm's first fetch also backfills the season from January 1 (for GDD)."""
    from accounts.models import Farm
    if not settings.WEATHER_ENABLED:
        return 0
    cutoff = timezone.now() - timedelta(hours=settings.WEATHER_REFRESH_HOURS)
    n = 0
    for farm in Farm.objects.exclude(zip_code="", latitude__isnull=True):
        last = WeatherDaily.objects.for_farm(farm).order_by("-updated").values_list("updated", flat=True).first()
        if last and last > cutoff:
            continue
        start = date(timezone.localdate().year, 1, 1) if last is None else None
        n += queue_fetch(farm, start) is not None
    return n


# ---------------------------------------------------------------- conditions text (application log)
WMO = [((0,), "clear"), ((1,), "mainly clear"), ((2,), "partly cloudy"), ((3,), "overcast"), ((45, 48), "fog"),
       (tuple(range(51, 58)), "drizzle"), (tuple(range(61, 68)), "rain"), (tuple(range(71, 78)), "snow"),
       ((80, 81, 82), "showers"), ((85, 86), "snow showers"), ((95, 96, 99), "thunderstorm")]


def sky(code) -> str:
    return next((label for codes, label in WMO if code in codes), "")


def current(farm) -> dict | None:
    """Conditions right now (cached 15 min per farm). None if there is no location or Open-Meteo is unreachable.
    Uses a short timeout: it runs while a form is being opened."""
    from django.core.cache import cache
    if farm.latitude is None or farm.longitude is None or not settings.WEATHER_ENABLED:
        return None
    key = f"wx-now-{farm.pk}"
    hit = cache.get(key)
    if hit is not None:
        return hit or None
    try:
        r = httpx.get(FORECAST_URL, timeout=3, headers={"User-Agent": "RegenAgro weather"}, params={
            "latitude": farm.latitude, "longitude": farm.longitude, "timezone": farm.timezone, **UNITS,
            "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,cloud_cover,weather_code"})
        r.raise_for_status()
        now = r.json().get("current") or {}
    except (httpx.HTTPError, ValueError):
        now = {}
    cache.set(key, now, 15 * 60 if now else 2 * 60)  # don't retry a dead service on every form
    return now or None


def conditions_text(farm, day: date | None = None, live: bool = True) -> str:
    """One line for an application's weather field, e.g.
    'Now 72°F, RH 58%, wind 6 mph, partly cloudy · day 81°/60°F, rain 0.00 in'.
    Live conditions are only used for today; any day falls back to the stored daily weather."""
    with timezone.override(_tz(farm)):
        today = timezone.localdate()
    day = day or today
    parts = []
    now = current(farm) if live and day == today else None
    if now and now.get("temperature_2m") is not None:
        bits = [f"Now {now['temperature_2m']:.0f}°F"]
        if now.get("relative_humidity_2m") is not None:
            bits.append(f"RH {now['relative_humidity_2m']:.0f}%")
        if now.get("wind_speed_10m") is not None:
            bits.append(f"wind {now['wind_speed_10m']:.0f} mph")
        if sky(now.get("weather_code")):
            bits.append(sky(now.get("weather_code")))
        parts.append(", ".join(bits))
    w = WeatherDaily.objects.for_farm(farm).filter(date=day).first()
    if w:
        parts.append(("day " if parts else "") + w.summary())
    return " · ".join(parts)[:200]
