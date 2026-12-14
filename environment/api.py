"""Sensor API: POST /api/sensors/readings with header `Authorization: Token ra_…`.

Body (JSON), any of:
    {"metric": "soil_moisture", "value": 31.5, "unit": "%", "taken_at": "2026-06-01T07:30:00-05:00"}
    {"readings": [ {…}, {…} ]}
    [ {…}, {…} ]
taken_at is optional (default: now); a time without an offset is read in the farm's time zone.
"""
import ipaddress
import json
import math
import re
import zoneinfo
from datetime import datetime, timedelta

from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import SensorDevice, SensorReading

MAX_READINGS = 1000
METRIC_RE = re.compile(r"^[a-z0-9_.\-]{1,40}$")


def _error(msg, status=400):
    return JsonResponse({"ok": False, "error": msg}, status=status)


def _token(request) -> str:
    auth = request.headers.get("Authorization", "")
    scheme, _, value = auth.partition(" ")
    return value.strip() if scheme.lower() in ("token", "bearer") else ""


def _when(value, tz):
    if value in (None, ""):
        return timezone.now()
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=zoneinfo.ZoneInfo("UTC"))
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=tz)


@csrf_exempt
@require_POST
def readings(request):
    device = SensorDevice.by_token(_token(request))
    if device is None:
        return _error("Missing or invalid token (header: Authorization: Token ra_…)", 401)
    try:
        body = json.loads(request.body or b"null")
    except ValueError:
        return _error("Body must be JSON")
    rows = body.get("readings") if isinstance(body, dict) and "readings" in body else body
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list) or not rows:
        return _error("Send a reading object, a list of them, or {\"readings\": [...]}")
    if len(rows) > MAX_READINGS:
        return _error(f"At most {MAX_READINGS} readings per request")
    try:
        tz = zoneinfo.ZoneInfo(device.farm.timezone)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        tz = zoneinfo.ZoneInfo("UTC")
    latest_ok = timezone.now() + timedelta(hours=1)
    objs = []
    for i, r in enumerate(rows):
        if not isinstance(r, dict):
            return _error(f"Reading {i}: not an object")
        metric = str(r.get("metric", "")).strip().lower()
        if not METRIC_RE.match(metric):
            return _error(f"Reading {i}: metric must be 1–40 characters of a-z 0-9 _ . -")
        try:
            value = float(r.get("value"))
            if not math.isfinite(value):
                raise ValueError
        except (TypeError, ValueError):
            return _error(f"Reading {i}: value must be a number")
        try:
            when = _when(r.get("taken_at"), tz)
        except (ValueError, OverflowError, OSError):
            return _error(f"Reading {i}: taken_at must be an ISO 8601 time or a Unix timestamp")
        if when > latest_ok:
            return _error(f"Reading {i}: taken_at is in the future (check the device clock)")
        objs.append(SensorReading(farm_id=device.farm_id, device=device, metric=metric, value=value,
                                  unit=str(r.get("unit", ""))[:12], taken_at=when))
    SensorReading.objects.bulk_create(objs)
    SensorDevice.objects.filter(pk=device.pk).update(last_seen=timezone.now(), last_ip=_ip(request))
    return JsonResponse({"ok": True, "saved": len(objs), "device": device.name}, status=201)


def _ip(request):
    ip = request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[0].strip() or request.META.get("REMOTE_ADDR", "")
    try:
        return str(ipaddress.ip_address(ip))
    except ValueError:
        return None
