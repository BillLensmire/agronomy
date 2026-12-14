"""The farm map: every bed drawn to scale (feet), coloured by what you want to see.

Beds that were never placed get a tidy default spot: each block is a row of beds running up-down, side by side
with an 18-inch path, and blocks are stacked below one another. Managers drag beds where they really are.
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.db.models import Avg, Max

from core.charts import num

from .models import Bed, BrixReading, FieldTest, Harvest, Observation, Planting

PATH_FT = Decimal("1.5")
BLOCK_GAP_FT = Decimal("10")
MARGIN_FT = Decimal("4")

# Sequential ramp (one hue, light → dark) from the charts palette; labels on the dark steps are white.
RAMP = ["#84b9f3", "#519ced", "#2370cd", "#1757ac", "#0e3d7e"]
DARK_FROM = 2
NO_DATA = "#ecece8"
PLANTED = "#cfe3d4"
EMPTY = "#f3f1ea"

MODES = [
    ("crop", "What's growing"),
    ("brix", "Brix vs crop target"),
    ("checked", "Days since checked"),
    ("yield", "Harvest per 100 ft"),
]

LB = {"lb": Decimal(1), "oz": Decimal(1) / 16, "kg": Decimal("2.20462")}


@dataclass
class MapBed:
    bed: Bed
    x: Decimal
    y: Decimal
    vertical: bool
    placed: bool
    crops: list = field(default_factory=list)
    value: object = None
    label: str = ""
    tip: str = ""
    fill: str = EMPTY
    dark: bool = False

    @property
    def w(self):  # extent along x
        return self.bed.width_in / Decimal(12) if self.vertical else self.bed.length_ft

    @property
    def h(self):
        return self.bed.length_ft if self.vertical else self.bed.width_in / Decimal(12)

    @property
    def cx(self):
        return self.x + self.w / 2

    @property
    def cy(self):
        return self.y + self.h / 2


def default_layout(beds: list[Bed], start_y: Decimal = Decimal(0)) -> dict[int, tuple[Decimal, Decimal]]:
    """Positions for unplaced beds: one row per block (in block order), beds side by side, running up-down."""
    out = {}
    y = start_y
    groups: dict = {}
    for b in beds:
        groups.setdefault(b.block_id, []).append(b)
    order = [bid for bid in groups if bid is not None] + ([None] if None in groups else [])
    for bid in order:
        x = Decimal(0)
        tallest = Decimal(0)
        for b in groups[bid]:
            out[b.pk] = (x, y)
            x += b.width_in / Decimal(12) + PATH_FT
            tallest = max(tallest, b.length_ft)
        y += tallest + BLOCK_GAP_FT
    return out


def layout(farm) -> list[MapBed]:
    beds = list(Bed.objects.for_farm(farm).filter(active=True).select_related("block"))
    placed = [b for b in beds if b.map_x is not None and b.map_y is not None]
    bottom = Decimal(0)
    for b in placed:
        length = b.length_ft if b.map_vertical else b.width_in / Decimal(12)
        bottom = max(bottom, b.map_y + length + BLOCK_GAP_FT)
    spots = default_layout([b for b in beds if b not in placed], start_y=bottom)
    out = []
    for b in beds:
        if b.pk in spots:
            out.append(MapBed(b, *spots[b.pk], vertical=True, placed=False))
        else:
            out.append(MapBed(b, b.map_x, b.map_y, vertical=b.map_vertical, placed=True))
    return out


def extent(beds: list[MapBed]):
    """(min_x, min_y, width, height) of the drawing, with a margin."""
    if not beds:
        return 0, 0, 100, 60
    x0 = min(b.x for b in beds) - MARGIN_FT
    y0 = min(b.y for b in beds) - MARGIN_FT
    x1 = max(b.x + b.w for b in beds) + MARGIN_FT
    y1 = max(b.y + b.h for b in beds) + MARGIN_FT
    return float(x0), float(y0), float(x1 - x0), float(y1 - y0)


def block_frames(beds: list[MapBed]):
    """A light outline + name around each block's beds."""
    frames = {}
    for mb in beds:
        if mb.bed.block_id is None:
            continue
        f = frames.setdefault(mb.bed.block_id, [mb.bed.block.name, mb.x, mb.y, mb.x + mb.w, mb.y + mb.h])
        f[1], f[2] = min(f[1], mb.x), min(f[2], mb.y)
        f[3], f[4] = max(f[3], mb.x + mb.w), max(f[4], mb.y + mb.h)
    pad = Decimal("1")
    return [{"name": n, "x": float(x0 - pad), "y": float(y0 - pad) - 2.2, "w": float(x1 - x0 + 2 * pad),
             "h": float(y1 - y0 + 2 * pad) + 2.2, "label_y": float(y0 - pad) - 0.6}
            for n, x0, y0, x1, y1 in frames.values()]


def _bin(v: float, edges: list[float]) -> int:
    """Index into RAMP for v given 4 rising edges."""
    for i, e in enumerate(edges):
        if v < e:
            return i
    return len(edges)


def colour(farm, beds: list[MapBed], mode: str, year: int, today: date) -> list[tuple[str, str]]:
    """Fill each bed for the mode; returns the legend [(colour, text)]."""
    ids = [mb.bed.pk for mb in beds]
    plantings = {}
    for p in (Planting.objects.for_farm(farm).filter(bed_id__in=ids)
              .exclude(status__in=[Planting.Status.DONE, Planting.Status.FAILED]).select_related("crop")):
        plantings.setdefault(p.bed_id, []).append(p)
    for mb in beds:
        mb.crops = plantings.get(mb.bed.pk, [])
    crop_names = lambda mb: ", ".join(p.crop.name for p in mb.crops) or "empty"  # noqa: E731

    if mode == "brix":
        # This year's average per bed, scored against the crop's own poor → excellent range (0 = poor, 1 = excellent).
        rows = (BrixReading.objects.for_farm(farm).filter(bed_id__in=ids, date__year=year)
                .values("bed_id", "planting__crop__brix_poor", "planting__crop__brix_excellent")
                .annotate(avg=Avg("brix")))
        per_bed = {}
        for r in rows:
            per_bed.setdefault(r["bed_id"], []).append(r)
        for mb in beds:
            got = per_bed.get(mb.bed.pk)
            if not got:
                mb.fill, mb.label, mb.tip = NO_DATA, "—", f"{mb.bed.name}: no Brix readings in {year}"
                continue
            avg = sum(float(r["avg"]) for r in got) / len(got)
            poor = next((r["planting__crop__brix_poor"] for r in got if r["planting__crop__brix_poor"] is not None), None)
            exc = next((r["planting__crop__brix_excellent"] for r in got
                        if r["planting__crop__brix_excellent"] is not None), None)
            if poor is None and mb.crops:
                poor, exc = mb.crops[0].crop.brix_poor, mb.crops[0].crop.brix_excellent
            mb.label = f"{avg:.1f}°"
            if poor is None or exc is None or exc <= poor:
                mb.fill = NO_DATA
                mb.tip = f"{mb.bed.name}: {avg:.1f}° Brix average ({crop_names(mb)}; no crop target to compare)"
                continue
            score = (avg - float(poor)) / (float(exc) - float(poor))
            i = _bin(score, [0, 1 / 3, 2 / 3, 1])
            mb.fill, mb.dark = RAMP[i], i >= DARK_FROM
            mb.tip = (f"{mb.bed.name}: {avg:.1f}° Brix average in {year} — poor {num(poor)}, excellent {num(exc)} "
                      f"({crop_names(mb)})")
        return [(NO_DATA, "No reading / no target"), (RAMP[0], "Below poor"), (RAMP[1], "Poor → fair"),
                (RAMP[2], "Fair → good"), (RAMP[3], "Good → excellent"), (RAMP[4], "Excellent or above")]

    if mode == "checked":
        last = {}
        for model in (Observation, BrixReading, FieldTest):
            for r in model.objects.for_farm(farm).filter(bed_id__in=ids).values("bed_id").annotate(d=Max("date")):
                if r["d"] and (r["bed_id"] not in last or r["d"] > last[r["bed_id"]]):
                    last[r["bed_id"]] = r["d"]
        for mb in beds:
            d = last.get(mb.bed.pk)
            if d is None:
                mb.fill, mb.dark, mb.label = RAMP[4], True, "never"
                mb.tip = f"{mb.bed.name}: never observed or tested"
                continue
            days = (today - d).days
            i = _bin(days, [8, 15, 31, 61])
            mb.fill, mb.dark, mb.label = RAMP[i], i >= DARK_FROM, f"{days} d"
            mb.tip = f"{mb.bed.name}: last checked {d:%b %-d} ({days} days ago)"
        return [(RAMP[0], "Within a week"), (RAMP[1], "1–2 weeks"), (RAMP[2], "2–4 weeks"), (RAMP[3], "1–2 months"),
                (RAMP[4], "Longer, or never")]

    if mode == "yield":
        per = {}
        for h in Harvest.objects.for_farm(farm).filter(bed_id__in=ids, date__year=year, unit__in=list(LB)):
            per[h.bed_id] = per.get(h.bed_id, Decimal(0)) + h.quantity * LB[h.unit]
        vals = {mb.bed.pk: float(per[mb.bed.pk] / mb.bed.length_ft * 100)
                for mb in beds if mb.bed.pk in per and mb.bed.length_ft}
        top = max(vals.values(), default=0)
        edges = [top * k / 5 for k in (1, 2, 3, 4)]
        for mb in beds:
            v = vals.get(mb.bed.pk)
            if v is None:
                mb.fill, mb.label, mb.tip = NO_DATA, "—", f"{mb.bed.name}: no harvest weighed in {year}"
                continue
            i = _bin(v, edges) if top else 0
            mb.fill, mb.dark, mb.label = RAMP[i], i >= DARK_FROM, f"{v:.0f}"
            mb.tip = (f"{mb.bed.name}: {per[mb.bed.pk]:.1f} lb in {year} = {v:.0f} lb per 100 bed-ft "
                      f"({crop_names(mb)})")
        fmt = lambda a, b: f"{a:.0f}–{b:.0f} lb"  # noqa: E731
        legend = [(NO_DATA, "Nothing weighed")]
        if top:
            bounds = [0] + edges + [top]
            legend += [(RAMP[i], fmt(bounds[i], bounds[i + 1])) for i in range(5)]
        return legend

    # crop (default)
    for mb in beds:
        names = [p.crop.name for p in mb.crops]
        mb.fill = PLANTED if names else EMPTY
        mb.label = names[0] + (f" +{len(names) - 1}" if len(names) > 1 else "") if names else ""
        mb.tip = f"{mb.bed.name} ({num(mb.bed.length_ft)} ft): " + (
            "; ".join(f"{p.crop.name} – {p.get_status_display().lower()}" for p in mb.crops) or "nothing growing")
    return [(PLANTED, "Planted"), (EMPTY, "Empty")]


def save_positions(farm, items: list[dict]) -> int:
    """items: [{"id": bed id, "x": ft, "y": ft, "v": bool}]. Only this farm's beds are touched."""
    beds = {b.pk: b for b in Bed.objects.for_farm(farm).filter(pk__in=[int(i["id"]) for i in items])}
    n = 0
    for i in items:
        b = beds.get(int(i["id"]))
        if b is None:
            continue
        b.map_x = Decimal(str(round(float(i["x"]) * 2) / 2))  # snap to 6 inches
        b.map_y = Decimal(str(round(float(i["y"]) * 2) / 2))
        b.map_vertical = bool(i.get("v"))
        b.save(update_fields=["map_x", "map_y", "map_vertical"])
        n += 1
    return n


def clear_positions(farm) -> int:
    return Bed.objects.for_farm(farm).update(map_x=None, map_y=None, map_vertical=False)

