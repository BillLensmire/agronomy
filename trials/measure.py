"""Numbers for trials and season-over-season comparison, computed from the farm's own records.

Deliberately simple: means per bed and a plain-words verdict. With a handful of beds this is an indication,
not statistical proof, and the verdict says so."""
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Avg
from django.utils import timezone

from garden.models import BrixReading, Harvest, Observation, Planting
from inputs.models import Application

from .models import Direction, Metric

TO_LB = {"lb": Decimal(1), "oz": Decimal(1) / 16, "kg": Decimal("2.20462")}
OBS_FIELD = {Metric.VIGOR: "vigor", Metric.PEST: "pest_pressure", Metric.DISEASE: "disease_pressure",
             Metric.WEED: "weed_pressure"}
UNITS = {Metric.BRIX: "°", Metric.YIELD: " lb/100 ft", Metric.VIGOR: "", Metric.PEST: "", Metric.DISEASE: "",
         Metric.WEED: ""}


def bed_value(farm, bed, metric, start, end):
    """(value or None, number of records) for one bed over start..end."""
    if metric == Metric.BRIX:
        qs = BrixReading.objects.for_farm(farm).filter(bed=bed, date__range=(start, end))
        n = qs.count()
        avg = qs.aggregate(a=Avg("brix"))["a"]
        return (float(avg) if avg is not None else None), n
    if metric == Metric.YIELD:
        total, n = Decimal(0), 0
        for h in Harvest.objects.for_farm(farm).filter(bed=bed, date__range=(start, end)):
            if h.unit in TO_LB:
                total += h.quantity * TO_LB[h.unit]
                n += 1
        if not n or not bed.length_ft:
            return None, n
        return float(total / (Decimal(str(bed.length_ft)) / 100)), n
    field = OBS_FIELD[metric]
    qs = Observation.objects.for_farm(farm).filter(bed=bed, date__range=(start, end)).exclude(**{f"{field}__isnull": True})
    n = qs.count()
    avg = qs.aggregate(a=Avg(field))["a"]
    return (float(avg) if avg is not None else None), n


def _group(farm, beds, metric, start, end):
    rows = []
    for b in beds:
        v, n = bed_value(farm, b, metric, start, end)
        rows.append({"bed": b, "value": v, "n": n})
    vals = [r["value"] for r in rows if r["value"] is not None]
    return {"rows": rows, "mean": (sum(vals) / len(vals)) if vals else None, "beds_with_data": len(vals),
            "records": sum(r["n"] for r in rows)}


def trial_results(trial, today=None):
    """Treatment vs control (and treatment before vs during) with a cautious plain-words verdict."""
    today = today or timezone.localdate()
    h = trial.hypothesis
    start = trial.start_date
    end = min(trial.end_date or today, today)
    t = _group(trial.farm, list(trial.treatment_beds.all()), h.metric, start, end)
    c = _group(trial.farm, list(trial.control_beds.all()), h.metric, start, end)
    days = max((end - start).days, 1)
    before = _group(trial.farm, [r["bed"] for r in t["rows"]], h.metric, start - timedelta(days=days),
                    start - timedelta(days=1))
    unit = UNITS[h.metric]
    out = {"metric": h.get_metric_display(), "unit": unit, "treatment": t, "control": c, "before": before,
           "start": start, "end": end, "diff": None, "pct": None, "toward": None, "verdict": [], "enough": False}
    notes = out["verdict"]
    if not t["rows"]:
        notes.append("Choose the beds that get the treatment.")
        return out
    if t["mean"] is None:
        notes.append(f"No {h.get_metric_display().split(' (')[0].lower()} records on the treatment beds between "
                     f"{start:%b %-d} and {end:%b %-d} yet. Log some, then come back.")
        return out
    ref, ref_name = (c, "control beds") if c["mean"] is not None else (before, "the same beds before the trial")
    if ref["mean"] is None:
        notes.append("There's nothing to compare with yet. Add control beds (similar beds with no treatment) and "
                     "log the same measurement on both.")
        return out
    out["diff"] = t["mean"] - ref["mean"]
    out["pct"] = (out["diff"] / ref["mean"] * 100) if ref["mean"] else None
    out["toward"] = (out["diff"] > 0) == (h.direction == Direction.UP) if out["diff"] else None
    word = "higher" if out["diff"] > 0 else "lower" if out["diff"] < 0 else "the same"
    pct = f" ({abs(out['pct']):.0f}%)" if out["pct"] is not None and out["diff"] else ""
    notes.append(f"The treated beds average {t['mean']:.1f}{unit}, {abs(out['diff']):.1f}{unit} {word}{pct} than "
                 f"{ref_name} ({ref['mean']:.1f}{unit})." if out["diff"] else
                 f"The treated beds and {ref_name} are about the same ({t['mean']:.1f}{unit}).")
    if out["toward"] is not None:
        notes.append("That is the direction you predicted." if out["toward"] else "That is the opposite of what you predicted.")
    small = []
    if t["beds_with_data"] < 3:
        small.append(f"only {t['beds_with_data']} treated bed{'s' if t['beds_with_data'] != 1 else ''} with data")
    if ref is c and c["beds_with_data"] < 3:
        small.append(f"only {c['beds_with_data']} control bed{'s' if c['beds_with_data'] != 1 else ''} with data")
    if ref is before:
        small.append("no control beds, so weather and season could explain the change")
    if small:
        notes.append("Take it as an indication, not proof: " + "; ".join(small) + ".")
    out["enough"] = not small
    return out


def season_rows(farm, crop):
    """One row per year for a crop: the beds, what was measured, and what was applied."""
    rows = {}
    for p in Planting.objects.for_farm(farm).filter(crop=crop).select_related("bed"):
        r = rows.setdefault(p.year, {"year": p.year, "beds": [], "plantings": []})
        r["beds"].append(p.bed)
        r["plantings"].append(p)
    out = []
    for year in sorted(rows, reverse=True):
        r = rows[year]
        beds = list({b.pk: b for b in r["beds"]}.values())
        rng = (date(year, 1, 1), date(year, 12, 31))
        vals = {m: [v for b in beds if (v := bed_value(farm, b, m, *rng)[0]) is not None] for m in Metric.values}
        apps = Application.objects.for_farm(farm).filter(beds__in=beds, date__range=rng).distinct()
        names = {}
        for a in apps.select_related("tank_mix", "material", "batch"):
            nm = (a.tank_mix.name if a.tank_mix_id else a.material.name if a.material_id
                  else str(a.batch) if a.batch_id else a.get_method_display())
            names[nm] = names.get(nm, 0) + 1
        out.append({"year": year, "beds": beds, "n_beds": len(beds),
                    **{m: (sum(v) / len(v) if v else None) for m, v in vals.items()},
                    "apps": apps.count(), "top_inputs": sorted(names.items(), key=lambda kv: -kv[1])[:4]})
    return out


def _records(farm, beds, metric, start, end):
    """[(date, value)] for single records on these beds (yield as lb per 100 bed-ft)."""
    out = []
    if metric == Metric.BRIX:
        qs = BrixReading.objects.for_farm(farm).filter(bed__in=beds, date__range=(start, end))
        return [(r.date, float(r.brix)) for r in qs]
    if metric == Metric.YIELD:
        for h in Harvest.objects.for_farm(farm).filter(bed__in=beds, date__range=(start, end)).select_related("bed"):
            if h.unit in TO_LB and h.bed.length_ft:
                out.append((h.date, float(h.quantity * TO_LB[h.unit] / (Decimal(str(h.bed.length_ft)) / 100))))
        return out
    field = OBS_FIELD[metric]
    qs = Observation.objects.for_farm(farm).filter(bed__in=beds, date__range=(start, end)).exclude(**{f"{field}__isnull": True})
    return [(o.date, float(getattr(o, field))) for o in qs]


def trial_series(trial, today=None):
    """Line-chart series (treatment vs control, mean of the day's records) from trial start to now/end."""
    today = today or timezone.localdate()
    end = min(trial.end_date or today, today)
    unit = UNITS[trial.hypothesis.metric]
    series = []
    for name, beds in (("Treatment", list(trial.treatment_beds.all())), ("Control", list(trial.control_beds.all()))):
        if not beds:
            continue
        by_day = {}
        for d, v in _records(trial.farm, beds, trial.hypothesis.metric, trial.start_date, end):
            by_day.setdefault(d, []).append(v)
        pts = [(d, sum(v) / len(v), f"{name}, {d:%b %-d}: {sum(v) / len(v):.1f}{unit} ({len(v)} record{'s' if len(v) != 1 else ''})")
               for d, v in sorted(by_day.items())]
        if pts:
            series.append({"name": name, "points": pts})
    return series
