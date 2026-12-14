"""Numbers behind the Brix and yield charts (per bed and farm-wide). Weights are converted to lb; harvests in
bunches, pints, stems … are counted separately because they cannot be added to pounds."""
from collections import defaultdict
from decimal import Decimal

from django.db.models import Avg

from core import charts
from core.charts import num

from .bedmap import LB
from .models import Bed, BrixReading, Harvest, Planting


def _crop_of(reading):
    if reading.planting_id:
        return reading.planting.crop
    return None


def bed_brix(bed) -> dict:
    """Line chart of every Brix reading in the bed (plus Brix taken at harvest), with the crop's target band."""
    pts = []
    crops = {}
    for r in bed.brix_readings.select_related("planting__crop").order_by("date"):
        c = _crop_of(r)
        if c:
            crops[c.pk] = c
        pts.append((r.date, float(r.brix), f"{r.date:%b %-d, %Y}: {r.brix}° Brix" + (f" · {r.tissue}" if r.tissue else "")
                    + (f" · {c.name}" if c else "")))
    for h in bed.harvests.exclude(brix__isnull=True).select_related("planting__crop").order_by("date"):
        c = h.planting.crop if h.planting_id else None
        pts.append((h.date, float(h.brix), f"{h.date:%b %-d, %Y}: {h.brix}° Brix at harvest" + (f" · {c.name}" if c else "")))
    if not pts:
        return {}
    current = [p.crop for p in bed.current_plantings().select_related("crop")]
    crop = current[0] if len(current) == 1 else (next(iter(crops.values())) if len(crops) == 1 else None)
    band = None
    if crop and crop.brix_poor is not None and crop.brix_excellent is not None:
        band = (crop.brix_poor, crop.brix_excellent, f"{crop.name}: poor {num(crop.brix_poor)} → excellent {num(crop.brix_excellent)}")
    table = sorted(pts, key=lambda p: p[0], reverse=True)
    return {"svg": charts.line_chart([{"name": "Brix", "points": pts}], label=f"Brix readings in bed {bed.name}",
                                     y_label="°Brix", band=band), "table": table}


def bed_yield(bed) -> dict:
    by_year = defaultdict(Decimal)
    other = defaultdict(lambda: defaultdict(Decimal))
    for h in bed.harvests.all():
        if h.unit in LB:
            by_year[h.date.year] += h.quantity * LB[h.unit]
        else:
            other[h.date.year][h.get_unit_display()] += h.quantity
    years = sorted(set(by_year) | set(other))
    if not years:
        return {}
    per100 = lambda lb: float(lb / bed.length_ft * 100) if bed.length_ft else None  # noqa: E731
    rows = [{"year": y, "lb": by_year.get(y, Decimal(0)), "per100": per100(by_year.get(y, Decimal(0))),
             "other": ", ".join(f"{q.normalize():f} {u}" for u, q in other[y].items())} for y in years]
    svg = ""
    if by_year:
        svg = charts.column_chart([{"label": str(r["year"]), "value": float(r["lb"]),
                                    "tip": f"{r['year']}: {r['lb']:.1f} lb ({r['per100']:.0f} lb per 100 bed-ft)"}
                                   for r in rows], label=f"Harvest by year, bed {bed.name}", unit=" lb", height=180)
    return {"svg": svg, "rows": rows}


def farm_trends(farm, year: int) -> dict:
    out = {}
    # 1. Farm-wide weekly average Brix: this year vs last year (week of the year on x).
    series = []
    for y in (year - 1, year):
        weekly = defaultdict(list)
        for r in BrixReading.objects.for_farm(farm).filter(date__year=y).only("date", "brix"):
            weekly[r.date.isocalendar()[1]].append(float(r.brix))
        pts = [(wk, sum(v) / len(v), f"{y}, week {wk}: {sum(v) / len(v):.1f}° average of {len(v)} reading"
                + ("s" if len(v) != 1 else "")) for wk, v in sorted(weekly.items())]
        if pts:
            series.append({"name": str(y), "points": pts})
    if series:
        out["weekly"] = {"svg": charts.line_chart(series, label="Average Brix by week of the year", y_label="°Brix",
                                                  x_kind="num"),
                         "series": series, "legend": [(charts.SERIES[i], s["name"]) for i, s in enumerate(series)]}

    beds = {b.pk: b for b in Bed.objects.for_farm(farm)}
    base = farm.base_url

    # 2. Average Brix per bed this year, with the crop's 'excellent' target as a tick.
    rows = []
    q = (BrixReading.objects.for_farm(farm).filter(date__year=year).values("bed_id")
         .annotate(avg=Avg("brix")).order_by("-avg"))
    crop_by_bed = {}
    for p in (Planting.objects.for_farm(farm).filter(Planting.in_year(year)).exclude(status=Planting.Status.FAILED)
              .select_related("crop").order_by("bed_id", "-year", "-created")):
        crop_by_bed.setdefault(p.bed_id, p.crop)
    for r in q:
        b = beds.get(r["bed_id"])
        if not b:
            continue
        c = crop_by_bed.get(b.pk)
        avg = float(r["avg"])
        tip = f"Bed {b.name}: {avg:.1f}° average" + (f" · {c.name}" if c else "")
        if c and c.brix_excellent is not None:
            tip += f" (poor {num(c.brix_poor)}, excellent {num(c.brix_excellent)})"
        rows.append({"label": b.name, "value": avg, "tip": tip, "href": f"{base}garden/beds/{b.pk}/",
                     "target": float(c.brix_excellent) if c and c.brix_excellent is not None else None,
                     "crop": c.name if c else ""})
    if rows:
        out["brix_beds"] = {"svg": charts.hbar_chart(rows, label=f"Average Brix per bed, {year}", unit="°",
                                                     target_label="crop's 'excellent' Brix"), "rows": rows}

    # 3. Harvest per 100 bed-ft per bed this year.
    lb = defaultdict(Decimal)
    month = defaultdict(Decimal)
    for h in Harvest.objects.for_farm(farm).filter(date__year=year, unit__in=list(LB)):
        lb[h.bed_id] += h.quantity * LB[h.unit]
        month[h.date.month] += h.quantity * LB[h.unit]
    yrows = []
    for bid, total in lb.items():
        b = beds.get(bid)
        if not b or not b.length_ft:
            continue
        per = float(total / b.length_ft * 100)
        c = crop_by_bed.get(bid)
        yrows.append({"label": b.name, "value": per, "href": f"{base}garden/beds/{b.pk}/", "lb": float(total),
                      "crop": c.name if c else "",
                      "tip": f"Bed {b.name}: {total:.1f} lb from {num(b.length_ft)} ft = {per:.0f} lb per 100 bed-ft"
                             + (f" · {c.name}" if c else "")})
    yrows.sort(key=lambda r: -r["value"])
    if yrows:
        out["yield_beds"] = {"svg": charts.hbar_chart(yrows, label=f"Harvest per 100 bed-feet, {year}", unit=" lb",
                                                     digits=0),
                             "rows": yrows}

    # 4. Harvest by month (lb).
    if month:
        import calendar
        first, last = min(month), max(month)
        cols = [{"label": calendar.month_abbr[m], "value": float(month.get(m, 0)),
                 "tip": f"{calendar.month_name[m]} {year}: {month.get(m, Decimal(0)):.1f} lb"} for m in range(first, last + 1)]
        out["monthly"] = {"svg": charts.column_chart(cols, label=f"Harvest by month, {year}", unit=" lb"), "cols": cols}
    out["unweighed"] = (Harvest.objects.for_farm(farm).filter(date__year=year).exclude(unit__in=list(LB)).count())
    return out
