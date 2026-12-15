"""Reminder sequences: resolve a lead + followers into dates, and create the reminders."""
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone as dt_timezone

from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.utils import timezone

from . import sun
from .models import ReminderSequence, SequenceStep, Task
from .services import save_task

Unit = SequenceStep.Unit


@dataclass
class Resolved:
    title: str
    due_date: date
    due_time: time
    lead: bool = False
    offset: str = ""   # "+2 days", for the preview
    sunrise: bool = False  # the time is half an hour before sunrise that day
    notify: tuple = (False, False, False)  # 2 h, 1 h, 15 min before


FALLBACK_SUNRISE = time(6, 0)  # when the farm has no location, so nothing is ever left without a time


def uses_sunrise(seq) -> bool:
    return seq.lead_sunrise or any(f.sunrise for f in seq.followers.all())


def has_location(farm) -> bool:
    return farm.latitude is not None and farm.longitude is not None


def _sun_time(farm, day: date, tz) -> time:
    if has_location(farm):
        t = sun.before_sunrise(farm.latitude, farm.longitude, day, tz)
        if t:
            return t
    return FALLBACK_SUNRISE


def resolve(seq: ReminderSequence, base_date: date) -> list[Resolved]:
    """The concrete reminders for `base_date`, in time order (the lead first when times tie).
    Each follower is counted from the step above it (the lead for the first). HOURS add real elapsed hours (so a
    daylight-saving change is respected); DAYS and WEEKS are calendar days after that step's date, at the follower's
    own time."""
    tz = timezone.get_current_timezone()
    lead_time = _sun_time(seq.farm, base_date, tz) if seq.lead_sunrise else seq.lead_time
    lead_dt = timezone.make_aware(datetime.combine(base_date, lead_time), tz)
    out = [Resolved(seq.lead_title, base_date, lead_time, lead=True, sunrise=seq.lead_sunrise,
                      notify=(seq.notify_2h, seq.notify_1h, seq.notify_15m))]
    prev_dt = lead_dt  # each follower is counted from the one above it (the lead for the first)
    for f in seq.followers.all():
        n, unit = f.delta_value, f.delta_unit
        if unit == Unit.HOURS:
            dt = (prev_dt.astimezone(dt_timezone.utc) + timedelta(hours=n)).astimezone(tz)
            d, t = dt.date(), dt.time().replace(second=0, microsecond=0)
        else:
            d = prev_dt.date() + timedelta(days=n * (7 if unit == Unit.WEEKS else 1))
            t = _sun_time(seq.farm, d, tz) if f.sunrise else f.start_time
            dt = timezone.make_aware(datetime.combine(d, t), tz)
        prev_dt = dt
        out.append(Resolved(f.title, d, t, sunrise=f.sunrise and unit != Unit.HOURS,
                            notify=(f.notify_2h, f.notify_1h, f.notify_15m),
                            offset=f"+{n} {unit.lower()[:-1] if n == 1 else unit.lower()}"))
    out.sort(key=lambda r: (r.due_date, r.due_time, not r.lead))
    return out


@transaction.atomic
def instantiate(seq: ReminderSequence, base_date: date, user, area=None, visibility=None, assignee=None) -> list[Task]:
    """Create one reminder per step. They share a run key on their `source` so the set can be found together."""
    area = area or seq.area
    if area == "personal":
        visibility = Task.Visibility.PRIVATE
    visibility = visibility or Task.Visibility.FARM
    assignee = assignee if assignee is not None else seq.assignee
    ct = ContentType.objects.get_for_model(seq)
    run = f"run-{uuid.uuid4().hex[:8]}"
    return [save_task(Task(farm=seq.farm, title=r.title[:200], due_date=r.due_date, due_time=r.due_time, area=area, bed=seq.bed, block=seq.block,
                           notes=seq.notes, owner=user, assignee=assignee, visibility=visibility,
                           notify_2h=r.notify[0], notify_1h=r.notify[1], notify_15m=r.notify[2],
                           source_type=ct, source_id=seq.pk, source_key=run))
            for r in resolve(seq, base_date)]
