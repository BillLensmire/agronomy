"""Minimal .ics (iCalendar) reader for importing events/to-dos as reminders.
Ported from U-Pick Manager's calendar_service.ICSParser (zoneinfo instead of pytz; RRULE → repeat)."""
import logging
from datetime import datetime, timezone as dt_tz
from zoneinfo import ZoneInfo

from django.utils import timezone

log = logging.getLogger("planner.ics")
GENERIC_DESCRIPTIONS = {"this is a event reminder", "this is an event reminder"}


def _unfold(content: str) -> list[str]:
    lines = content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = []
    for line in lines:
        if line[:1] in (" ", "\t") and out:
            out[-1] += line[1:]
        else:
            out.append(line)
    return out


def _unescape(text: str) -> str:
    return (text or "").replace("\\,", ",").replace("\\;", ";").replace("\\n", "\n").replace("\\N", "\n") \
        .replace("\\\\", "\\").strip()


def _parse_dt(value: str, tzid: str | None):
    """→ (aware datetime, has_time)"""
    value = value.strip()
    local = timezone.get_current_timezone()
    try:
        if "T" in value:
            if value.endswith("Z"):
                dt = datetime.strptime(value[:-1], "%Y%m%dT%H%M%S").replace(tzinfo=dt_tz.utc)
            else:
                dt = datetime.strptime(value[:15], "%Y%m%dT%H%M%S")
                try:
                    dt = dt.replace(tzinfo=ZoneInfo(tzid)) if tzid else timezone.make_aware(dt, local)
                except Exception:  # noqa: BLE001 — unknown TZID: treat as local
                    dt = timezone.make_aware(dt, local)
            return dt.astimezone(local), True
        return timezone.make_aware(datetime.strptime(value[:8], "%Y%m%d"), local), False
    except ValueError:
        return None, False


def _priority(v: str) -> int:
    try:
        p = int(v)
    except (TypeError, ValueError):
        return 0
    return 1 if 1 <= p <= 4 else 2 if p == 5 else 3 if 6 <= p <= 9 else 0


def _repeat(rrule: str) -> str:
    parts = dict(p.split("=", 1) for p in rrule.split(";") if "=" in p)
    freq, interval = parts.get("FREQ", ""), parts.get("INTERVAL", "1")
    if freq == "DAILY":
        return {"1": "daily", "2": "every_other_day", "3": "every_third_day", "10": "every_tenth_day"}.get(interval, "daily")
    if freq == "WEEKLY":
        if parts.get("BYDAY") == "MO,TU,WE,TH,FR":
            return "weekdays"
        if parts.get("BYDAY") == "SA,SU":
            return "weekends"
        return "bi_weekly" if interval == "2" else "weekly"
    if freq == "MONTHLY":
        by = parts.get("BYDAY", "")
        names = {"SU": "sunday", "MO": "monday", "TU": "tuesday", "WE": "wednesday", "TH": "thursday",
                 "FR": "friday", "SA": "saturday"}
        ords = {"1": "first", "2": "second", "3": "third", "4": "fourth"}
        if len(by) >= 3 and by[0] in ords and by[1:] in names:
            return f"{ords[by[0]]}_{names[by[1:]]}_of_month"
        return "monthly"
    if freq == "YEARLY":
        return "yearly"
    return "none"


def parse(content: str) -> list[dict]:
    """Return reminder dicts: title, due_date, due_time, notes, priority, completed, location_url, uid, repeat."""
    events, cur = [], None
    for line in _unfold(content):
        if line in ("BEGIN:VEVENT", "BEGIN:VTODO"):
            cur = {}
            continue
        if line in ("END:VEVENT", "END:VTODO"):
            if cur is not None:
                events.append(cur)
            cur = None
            continue
        if cur is None or ":" not in line:
            continue
        head, value = line.split(":", 1)
        name, *params = head.split(";")
        params = dict(p.split("=", 1) for p in params if "=" in p)
        name = name.upper()
        if name == "SUMMARY":
            cur["title"] = _unescape(value)
        elif name == "DESCRIPTION":
            cur["description"] = _unescape(value)
        elif name in ("DTSTART", "DUE"):
            dt, has_time = _parse_dt(value, params.get("TZID"))
            if dt:
                cur["due" if name == "DUE" else "start"] = (dt, has_time)
        elif name == "PRIORITY":
            cur["priority"] = _priority(value)
        elif name == "STATUS":
            cur["status"] = value.strip().upper()
        elif name == "URL":
            cur["url"] = value.strip()
        elif name == "LOCATION" and value.strip().lower().startswith("http"):
            cur.setdefault("url", value.strip())
        elif name == "UID":
            cur["uid"] = value.strip()
        elif name == "RRULE":
            cur["repeat"] = _repeat(value)
    out = []
    for e in events:
        when = e.get("due") or e.get("start")
        if not e.get("title") or not when:
            continue
        dt, has_time = when
        desc = e.get("description", "")
        if desc.lower().strip() in GENERIC_DESCRIPTIONS:
            desc = ""
        out.append({"title": e["title"][:200], "due_date": dt.date(), "due_time": dt.time() if has_time else None,
                    "notes": desc, "priority": e.get("priority", 0), "completed": e.get("status") == "COMPLETED",
                    "location_url": e.get("url", "")[:200], "uid": e.get("uid", "")[:255],
                    "repeat": e.get("repeat", "none")})
    return out
