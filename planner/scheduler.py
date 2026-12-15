"""Periodic planner work run by `manage.py worker`: yearly template reminders and the morning email digest."""
import logging
import zoneinfo
from datetime import datetime, timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from core.jobs import periodic

from .models import DigestLog, FarmTemplate, Task, decorate
from .services import generate_for_subscription

log = logging.getLogger("planner.scheduler")
TEMPLATE_HORIZON_DAYS = 60


@periodic(6 * 3600)
def generate_perennial_harvest_tasks(today=None) -> int:
    """Each perennial planting still growing gets its harvest-window reminders ~2 months ahead, every year."""
    from garden.models import Crop, Planting
    from .services import sync_perennial_harvests
    n = 0
    qs = (Planting.objects.filter(crop__life_cycle=Crop.LifeCycle.PERENNIAL, make_reminders=True)
          .exclude(status__in=[Planting.Status.DONE, Planting.Status.FAILED])
          .select_related("farm", "crop", "variety", "bed"))
    for p in qs:
        with timezone.override(_tz(p.farm)):
            n += sync_perennial_harvests(p, today=today or timezone.localdate())
    return n


@periodic(6 * 3600)
def generate_template_tasks(today=None) -> int:
    """Each active subscription gets its reminder ~2 months ahead, every year."""
    made = 0
    for sub in FarmTemplate.objects.filter(active=True).select_related("template", "farm"):
        with timezone.override(_tz(sub.farm)):
            made += len(generate_for_subscription(sub, today=today or timezone.localdate(),
                                                  horizon_days=TEMPLATE_HORIZON_DAYS))
    return made


def _tz(farm):
    try:
        return zoneinfo.ZoneInfo(farm.timezone)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        return zoneinfo.ZoneInfo(settings.TIME_ZONE)


def digest_tasks(farm, user, today):
    """What a person sees in their digest: open tasks due by tomorrow that are theirs or nobody's."""
    qs = (Task.objects.visible_to(farm, user).filter(completed=False, due_date__lte=today + timedelta(days=1))
          .filter(Q(assignee=user) | Q(assignee__isnull=True)).select_related("bed", "block").order_by("due_date", "due_time"))
    return decorate(qs, farm)


def build_digest(farm, user, today) -> tuple[str, str] | None:
    """(subject, body) or None when there is nothing worth an email."""
    from environment.models import WeatherDaily
    tasks = digest_tasks(farm, user, today)
    weather = {w.date: w for w in WeatherDaily.objects.for_farm(farm).filter(
        date__gte=today, date__lte=today + timedelta(days=3))}
    frosts = [w for w in weather.values() if w.frost_alert]
    if not tasks and not frosts:
        return None
    overdue = [t for t in tasks if t.due_date < today]
    due_today = [t for t in tasks if t.due_date == today]
    tomorrow = [t for t in tasks if t.due_date > today]
    lines = [f"Good morning! Here is {farm.name} for {today:%A %B %-d}.", ""]
    w = weather.get(today)
    if w:
        lines.append(f"Weather today: {w.summary()}")
    for f in sorted(frosts, key=lambda x: x.date):
        lines.append(f"❄ FROST RISK {f.date:%a %b %-d}: low {f.tmin_f:.0f}°F. Cover tender crops the evening before.")
    if w or frosts:
        lines.append("")

    def section(title, items):
        if items:
            lines.append(f"{title} ({len(items)})")
            for t in items:
                when = f" {t.due_time:%-I:%M %p}" if t.due_time else ""
                extra = f" [{t.area_label}]" + (f" bed {t.bed.name}" if t.bed_id else "")
                lines.append(f"  • {t.title}{when}{extra}" + (f" (due {t.due_date:%b %-d})" if t.due_date < today else ""))
            lines.append("")
    section("Overdue", overdue)
    section("Today", due_today)
    section("Tomorrow", tomorrow)
    lines.append(f"Open your reminders: {settings.SITE_URL}{farm.base_url}reminders/")
    lines.append(f"Turn this email off: {settings.SITE_URL}{farm.base_url}planner/mine/")
    n = len(overdue) + len(due_today)
    subject = f"🌱 {farm.name}: {n} task{'s' if n != 1 else ''} today" + (" · frost risk ❄" if frosts else "")
    return subject, "\n".join(lines)


def digest_push_text(farm, user, today) -> tuple[str, str] | None:
    """A one-line phone version of the digest: (title, body) or None."""
    from environment.models import WeatherDaily
    tasks = digest_tasks(farm, user, today)
    frosts = [w for w in WeatherDaily.objects.for_farm(farm).filter(date__gte=today, date__lte=today + timedelta(days=3))
              .order_by("date") if w.frost_alert]
    if not tasks and not frosts:
        return None
    overdue = sum(1 for t in tasks if t.due_date < today)
    due_today = sum(1 for t in tasks if t.due_date == today)
    bits = []
    if due_today:
        bits.append(f"{due_today} due today")
    if overdue:
        bits.append(f"{overdue} overdue")
    first = next((t for t in tasks if t.due_date <= today), None)
    body = ", ".join(bits) + (f": {first.title}" if first else "")
    for f in frosts[:1]:
        body = f"❄ Frost risk {f.date:%a}, low {f.tmin_f:.0f}°F. " + body
    return f"🌱 {farm.name} today", body.strip() or "Open your reminders"


@periodic(15 * 60)
def send_digests(now=None) -> int:
    """After DIGEST_HOUR in each farm's own time zone, send each member who wants it one digest per day,
    by email and/or a short phone notification (each person's alert settings choose)."""
    from accounts.models import Farm, Membership
    from core.notify import push_to_user, wants_email, wants_push
    now = now or timezone.now()
    sent = 0
    for farm in Farm.objects.all():
        local = now.astimezone(_tz(farm))
        if local.hour < settings.DIGEST_HOUR:
            continue
        today = local.date()
        with timezone.override(_tz(farm)):
            for m in Membership.objects.filter(farm=farm, daily_digest=True).select_related("user"):
                u = m.user
                if not u.is_active:
                    continue
                by_email, by_push = wants_email(u), wants_push(u)
                if not (by_email or by_push):
                    continue
                try:
                    with transaction.atomic():
                        entry = DigestLog.objects.create(farm=farm, user=u, date=today)
                except IntegrityError:
                    continue  # already handled today
                msg = build_digest(farm, u, today)
                if msg is None:
                    continue
                ok = False
                if by_email:
                    try:
                        send_mail(msg[0], msg[1], settings.DEFAULT_FROM_EMAIL, [u.email])
                        ok = True
                    except Exception:  # noqa: BLE001 — try again next round
                        log.exception("Digest to %s failed", u.email)
                if by_push:
                    short = digest_push_text(farm, u, today)
                    if short and push_to_user(u, short[0], short[1], f"{farm.base_url}reminders/",
                                              tag=f"digest-{farm.pk}"):
                        ok = True
                if not ok:
                    entry.delete()
                    continue
                entry.sent = True
                entry.save(update_fields=["sent"])
                sent += 1
    return sent


@periodic(24 * 3600)
def cleanup_digest_log() -> int:
    n, _ = DigestLog.objects.filter(date__lt=timezone.localdate() - timedelta(days=60)).delete()
    return n
