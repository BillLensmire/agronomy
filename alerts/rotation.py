"""Rotation check: the same crop family on a bed again within a few years invites disease and pest carry-over."""
from garden.models import Planting


def conflicts(farm, year, gap=3):
    """[{bed, family, crops, years}] for annual plantings in `year` whose family grew in that bed in the previous `gap` years."""
    qs = (Planting.objects.for_farm(farm).exclude(status=Planting.Status.FAILED).select_related("bed", "crop")
          .filter(year__gte=year - gap, year__lte=year, crop__life_cycle__in=["annual", "tender"]))
    by = {}
    for p in qs:
        fam = (p.crop.family or "").strip().lower()
        if fam:
            by.setdefault((p.bed_id, fam), []).append(p)
    out = []
    for (_, fam), ps in by.items():
        now = [p for p in ps if p.year == year]
        before = [p for p in ps if p.year < year]
        if now and before:
            out.append({"bed": now[0].bed, "family": now[0].crop.family, "crops": sorted({p.crop.name for p in now}),
                        "years": sorted({p.year for p in before}), "past_crops": sorted({p.crop.name for p in before})})
    return sorted(out, key=lambda r: (r["bed"].name, r["family"]))


def missing_family(farm, year):
    """Crops planted this year with no family set, so they can't be checked."""
    return sorted({p.crop.name for p in Planting.objects.for_farm(farm).filter(year=year).select_related("crop")
                   if not (p.crop.family or "").strip() and p.crop.life_cycle != "perennial"})
