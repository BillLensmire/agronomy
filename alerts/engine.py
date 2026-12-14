"""Evaluate a farm's rules against its own records and the forecast.

An alert exists while its condition holds: new hits create an open alert (and tell the managers once), a
dismissed alert stays quiet until the condition clears, and cleared conditions resolve the alert."""
from datetime import timedelta

from django.utils import timezone

from environment.models import WeatherDaily
from garden.models import BrixReading, FieldTest, LabTest, Observation

from .models import Alert, Metric, Op, Rule

FIELD = {Metric.PH: "ph", Metric.EC: "ec_us_cm", Metric.COMPACTION: "compaction_psi", Metric.WORMS: "worms_per_sqft",
         Metric.SLAKE: "slake_score", Metric.MOISTURE: "moisture_pct"}
OBS = {Metric.PEST: "pest_pressure", Metric.DISEASE: "disease_pressure", Metric.WEED: "weed_pressure", Metric.VIGOR: "vigor"}


def _hit(rule, value):
    return value < rule.threshold if rule.op == Op.LT else value > rule.threshold


def _latest_by_bed(qs, field):
    seen = {}
    for rec in qs.order_by("-date", "-pk"):
        v = getattr(rec, field)
        if v is not None and rec.bed_id not in seen:
            seen[rec.bed_id] = (float(v), rec.bed)
    return seen


def readings(rule, farm, today):
    """[(bed or None, value, label)] for each place the rule can be judged."""
    since = today - timedelta(days=rule.days)
    m = rule.metric
    if m == Metric.BRIX:
        got = _latest_by_bed(BrixReading.objects.for_farm(farm).filter(date__gte=since).select_related("bed"), "brix")
    elif m in FIELD:
        got = _latest_by_bed(FieldTest.objects.for_farm(farm).filter(date__gte=since).select_related("bed"), FIELD[m])
    elif m in OBS:
        got = _latest_by_bed(Observation.objects.for_farm(farm).filter(date__gte=since).select_related("bed"), OBS[m])
    elif m == Metric.LAB:
        got = {}
        key = rule.lab_key.strip().lower()
        for t in LabTest.objects.for_farm(farm).filter(sample_date__gte=since).prefetch_related("beds").order_by("-sample_date"):
            for k, v in (t.values or {}).items():
                if k.lower() == key:
                    try:
                        val = float(v)
                    except (TypeError, ValueError):
                        continue
                    for b in t.beds.all():
                        got.setdefault(b.pk, (val, b))
        return [(b, v, b.name) for v, b in got.values()]
    elif m in (Metric.FROST, Metric.RAIN):
        qs = WeatherDaily.objects.for_farm(farm).filter(date__gte=today, date__lte=today + timedelta(days=rule.days))
        col = "tmin_f" if m == Metric.FROST else "precip_in"
        vals = [(getattr(w, col), w.date) for w in qs if getattr(w, col) is not None]
        if not vals:
            return []
        v, d = min(vals) if m == Metric.FROST else max(vals)
        return [(None, float(v), f"forecast {d:%a %b %-d}")]
    else:
        return []
    return [(b, v, b.name) for v, b in got.values()]


def evaluate_rule(rule, today=None):
    """-> (alerts created, alerts cleared). Never notifies; evaluate_farm does."""
    today = today or timezone.localdate()
    farm = rule.farm
    existing = {a.key: a for a in Alert.objects.filter(farm=farm, rule=rule).exclude(status=Alert.Status.RESOLVED)}
    hits, new = set(), []
    for bed, value, label in readings(rule, farm, today) if rule.active else []:
        if not _hit(rule, value):
            continue
        key = f"{rule.pk}:{bed.pk if bed else 0}"
        hits.add(key)
        msg = f"{rule.name}: {label} is {value:g} ({rule.describe()})"[:300]
        a = existing.get(key)
        if a:
            a.value, a.message = value, msg
            a.save(update_fields=["value", "message", "updated"])
        else:
            new.append(Alert.objects.create(farm=farm, rule=rule, bed=bed, key=key, message=msg, value=value))
    cleared = 0
    for key, a in existing.items():
        if key not in hits:
            a.status = Alert.Status.RESOLVED
            a.save(update_fields=["status", "updated"])
            cleared += 1
    return new, cleared


def evaluate_farm(farm, today=None, notify=True):
    from accounts.models import Membership, Role
    from core.notify import notify_later
    new, cleared = [], 0
    for rule in Rule.objects.for_farm(farm).filter(active=True):
        n, c = evaluate_rule(rule, today)
        new += n
        cleared += c
    for rule in Rule.objects.for_farm(farm).filter(active=False):  # switched off: clear what it raised
        cleared += evaluate_rule(rule, today)[1]
    if new and notify:
        body = "; ".join(a.message for a in new[:3]) + (f" (+{len(new) - 3} more)" if len(new) > 3 else "")
        for m in Membership.objects.filter(farm=farm, role__in=[Role.MANAGER, Role.OWNER]).select_related("user"):
            notify_later(m.user, f"{len(new)} new alert{'s' if len(new) != 1 else ''} on {farm.name}", body,
                         f"{farm.base_url}alerts/", tag=f"alerts-{farm.pk}")
    return new, cleared
