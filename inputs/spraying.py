"""Spray programs: what a planned spray covers, how much of everything goes in each tank, recording it as an
application (which draws the stock), and what the season still needs to buy.

The pieces:
* coverage(program, day)  — the beds sprayed that day: chosen beds + every active bed in chosen blocks + beds where a
                            chosen crop is planted that year. Area = bed length × width (a crop planting's bed_feet
                            if it only fills part of the bed).
* plan(program, day)      — gallons of spray, tanks (full + one partial), and every tank-mix line per tank.
* materialize(program)    — one SprayEvent per date of the repeat, each with a reminder on the planner.
* record / unrecord / skip — an event becomes an Application with one line per product; stock goes down.
* needs(farm, start, end) — the planned sprays' totals against inventory, batches and open orders, by supplier.
"""
import math
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import units
from .models import (D0, SQFT_PER_ACRE, Application, ApplicationLine, InventoryItem, Material, Purchase,
                     PurchaseLine, RecipeBatch, SprayEvent, SprayProgram)

GAL = float(units.GAL_ML)


# ------------------------------------------------------------------------------------------------ coverage
@dataclass
class Coverage:
    beds: list = field(default_factory=list)        # [(bed, feet)]

    @property
    def bed_ft(self) -> float:
        return sum(ft for _, ft in self.beds)

    @property
    def sqft(self) -> float:
        return sum(ft * b.width_in / 12 for b, ft in self.beds)

    @property
    def acres(self) -> float:
        return self.sqft / SQFT_PER_ACRE

    @property
    def bed_objs(self):
        return [b for b, _ in self.beds]


def coverage(program: SprayProgram, day: date | None = None) -> Coverage:
    from garden.models import Bed, Planting
    day = day or program.start_date
    feet = {}
    beds = {}
    for b in program.beds.filter(active=True):
        beds[b.pk], feet[b.pk] = b, float(b.length_ft)
    if program.pk and program.blocks.exists():
        for b in Bed.objects.for_farm(program.farm).filter(block__in=program.blocks.all(), active=True):
            beds[b.pk], feet[b.pk] = b, float(b.length_ft)
    crops = list(program.crops.all()) if program.pk else []
    if crops:
        plantings = (Planting.objects.for_farm(program.farm)
                     .filter(Q(crop__in=crops) | Q(crop__copied_from__in=crops), year=day.year, bed__active=True)
                     .exclude(status__in=[Planting.Status.DONE, Planting.Status.FAILED])
                     .filter(Q(end_date__isnull=True) | Q(end_date__gte=day))
                     .select_related("bed"))
        crop_ft = {}
        for p in plantings:
            if p.bed_id in feet and p.bed_id not in crop_ft:
                continue  # whole bed already chosen directly or by block
            beds[p.bed_id] = p.bed
            crop_ft[p.bed_id] = crop_ft.get(p.bed_id, 0.0) + float(p.bed_feet or p.bed.length_ft)
        for pk, ft in crop_ft.items():
            feet[pk] = min(ft, float(beds[pk].length_ft))
    ordered = sorted(beds.values(), key=lambda b: (b.sort, b.name))
    return Coverage([(b, feet[b.pk]) for b in ordered])


# ------------------------------------------------------------------------------------------------ plan
@dataclass
class PlanLine:
    index: int
    name: str
    rate: str
    kind: str                 # "stock" (mL of a stock recipe) or "material"
    unit_kind: str            # mass | volume
    total: float              # g or mL for the whole spray
    per_tank: float
    partial: float
    cost: float
    needs_area: bool = False
    recipe: object = None
    material: object = None

    @property
    def base_unit(self):
        return "g" if self.unit_kind == "mass" else "ml"

    def total_text(self):
        return units.friendly(self.total, self.unit_kind)

    def per_tank_text(self):
        return units.friendly(self.per_tank, self.unit_kind)

    def partial_text(self):
        return units.friendly(self.partial, self.unit_kind)


@dataclass
class SprayPlan:
    program: SprayProgram
    day: date
    coverage: Coverage
    gallons: float
    tank_gal: float
    full_tanks: int
    partial_gal: float
    lines: list
    warnings: list
    element_ppm: dict
    cost: float

    @property
    def tanks_text(self):
        if not self.gallons:
            return "—"
        if self.full_tanks == 0:
            return f"1 partial tank ({self.partial_gal:.2f} gal)"
        s = f"{self.full_tanks} full tank{'s' if self.full_tanks != 1 else ''}"
        return s + (f" + 1 partial ({self.partial_gal:.2f} gal)" if self.partial_gal > 0.005 else "")


def gallons_for(program: SprayProgram, cov: Coverage) -> float:
    if program.water_mode == SprayProgram.Water.FIXED:
        return float(program.fixed_gal or 0)
    return round(cov.bed_ft / 100 * float(program.water_rate()), 2)


def plan(program: SprayProgram, day: date | None = None, gallons: float | None = None) -> SprayPlan:
    day = day or program.start_date
    cov = coverage(program, day)
    gallons = gallons_for(program, cov) if gallons is None else float(gallons)
    tank_gal = float(program.applicator.tank_gal) if program.applicator_id else (gallons or 1.0)
    tank_gal = tank_gal or gallons or 1.0
    full = int(math.floor(gallons / tank_gal + 1e-9)) if gallons else 0
    partial = round(gallons - full * tank_gal, 3) if gallons else 0.0
    lines, warnings, ppm, cost = [], [], {}, 0.0
    if gallons > 0:
        rows, result = program.tank_mix.calculate(program.farm, gallons * GAL, area_sqft=cov.sqft)
        warnings, ppm, cost = list(result.warnings), result.element_ppm, 0.0
        for i, r in enumerate(rows):
            ln = r["line"]
            total = float(r["amount"])
            share = (lambda g: total * g / gallons)
            unit_kind = "volume" if r["unit"].startswith("mL") else "mass"
            lines.append(PlanLine(
                index=i, name=str(ln.recipe or ln.material), rate=ln.rate_label(),
                kind="stock" if ln.recipe_id else "material", unit_kind=unit_kind, total=total,
                per_tank=share(tank_gal) if full else 0.0, partial=share(partial) if partial > 0.005 else 0.0,
                cost=float(r["cost"]), needs_area=r.get("needs_area", False), recipe=ln.recipe, material=ln.material))
            cost += float(r["cost"])
    return SprayPlan(program, day, cov, gallons, tank_gal, full, partial, lines, warnings, ppm, cost)


# ------------------------------------------------------------------------------------------------ schedule
def series_dates(program: SprayProgram) -> list[date]:
    from planner.recurrence import next_date
    out, d, end = [], program.start_date, program.end_date()
    while d and d <= end and len(out) < SprayProgram.MAX_EVENTS:
        out.append(d)
        if program.repeat == "none":
            break
        d = next_date(d, program.repeat)
    return out


def task_area(program: SprayProgram) -> str:
    from planner.models import Area
    return Area.CROPS if program.method in ("foliar", "seed") else Area.SOIL


def task_title(program: SprayProgram) -> str:
    verb = "Spray" if program.method == "foliar" else program.get_method_display().split(" ")[0]
    return f"{verb}: {program.tank_mix.name} → {program.targets_label()}"


def sync_task(event: SprayEvent):
    from planner.services import _upsert_auto
    p = event.program
    due = event.date if (event.is_open and p.active) else None
    extra = {"assignee": p.assignee} if p.assignee_id else {}
    return _upsert_auto(event, "spray", event.farm, task_title(p), due, task_area(p), notes=p.notes,
                        due_time=p.due_time, **extra)


def event_task(event: SprayEvent):
    from django.contrib.contenttypes.models import ContentType

    from planner.models import Task
    return Task.objects.filter(farm=event.farm, source_type=ContentType.objects.get_for_model(event),
                               source_id=event.pk, source_key="spray").first()


@transaction.atomic
def materialize(program: SprayProgram, rebuild_dates: bool = True) -> list[SprayEvent]:
    from planner.notifications import sync_for_task
    """Create / update the program's events and their reminders. Done and skipped sprays are kept. With
    rebuild_dates, planned sprays move to the series dates (ones dragged to another day are reset)."""
    if rebuild_dates:
        wanted = set(series_dates(program)) if program.active else set()
        taken = set(program.events.exclude(status=SprayEvent.Status.PLANNED).values_list("date", flat=True))
        for ev in program.events.filter(status=SprayEvent.Status.PLANNED):
            if ev.date in wanted and ev.date not in taken:
                taken.add(ev.date)
            else:
                ev.delete()
        for d in sorted(wanted - taken):
            SprayEvent.objects.create(farm=program.farm, program=program, date=d)
    events = list(program.events.all())
    for ev in events:
        task = event_task(ev)
        if task and not task.completed and ev.is_open:
            # title / time / notes may have changed (mix, targets)
            task.title, task.due_time, task.notes, task.area = (task_title(program)[:200], program.due_time,
                                                                program.notes, task_area(program))
            task.due_date = ev.date
            task.save()
            sync_for_task(task)
        else:
            sync_task(ev)
    return events


# ------------------------------------------------------------------------------------------------ recording
def _batch_for(farm, recipe, ml: float):
    """Oldest ready batch of this stock (or the farm's copy of it) with enough left — first in, first out."""
    if recipe is None:
        return None
    qs = (RecipeBatch.objects.for_farm(farm)
          .filter(Q(recipe=recipe) | Q(recipe__copied_from=recipe) | Q(recipe=recipe.copied_from_id or 0))
          .filter(Q(ready_at__isnull=True) | Q(ready_at__lte=timezone.now()), remaining_ml__gte=Decimal(str(ml)))
          .order_by("made_on"))
    return qs.first()


def _weather(farm, day):
    try:
        from environment.weather import conditions_text
        return conditions_text(farm, day, live=day == timezone.localdate())[:200]
    except Exception:  # weather is a nicety: never block recording a spray
        return ""


@transaction.atomic
def record(event: SprayEvent, user=None, actuals: dict | None = None, gallons=None, on: date | None = None,
           batches: dict | None = None, notes: str = "", weather: str | None = None,
           complete_task: bool = True) -> Application:
    """Turn a planned spray into an Application (one line per product) and mark it done.
    actuals: {line index: amount in g/mL} to record what was really used; batches: {line index: batch} to choose
    the stock batch. Lines with no amount are left out."""
    event = SprayEvent.objects.select_for_update().get(pk=event.pk)
    if event.application_id:
        return event.application
    prog = event.program
    on = on or timezone.localdate()
    p = plan(prog, event.date, gallons=gallons)
    app = Application.objects.create(
        farm=event.farm, date=on, method=prog.method, tank_mix=prog.tank_mix, applicator=prog.applicator,
        spray_volume_gal=Decimal(str(round(p.gallons, 2))), rate_note=f"{prog.tank_mix.name} · {p.tanks_text}"[:200],
        justified_by=prog.justified_by, applied_by=user,
        weather=_weather(event.farm, on) if weather is None else weather, notes=notes)
    app.beds.set(p.coverage.bed_objs)
    actuals, batches = actuals or {}, batches or {}
    for ln in p.lines:
        qty = actuals.get(ln.index, ln.total)
        if qty is None or float(qty) <= 0:
            continue
        qty = Decimal(str(round(float(qty), 3)))
        line = ApplicationLine(application=app, order=ln.index, quantity=qty, unit=ln.base_unit)
        if ln.kind == "stock":
            line.recipe = ln.recipe
            line.batch = batches.get(ln.index) or _batch_for(event.farm, ln.recipe, float(qty))
            if line.batch is None:
                line.note = "No ready batch with enough left — stock not drawn"
        else:
            line.material = ln.material
        line.save()
    app.refresh_cost()
    event.application, event.status = app, SprayEvent.Status.DONE
    event.save(update_fields=["application", "status", "updated"])
    if complete_task:
        task = event_task(event)
        if task and not task.completed:
            from planner.services import set_completed
            set_completed(task, True, user)
    return app


@transaction.atomic
def unrecord(event: SprayEvent, reopen_task: bool = True) -> None:
    """Undo: delete the application (its lines put the stock back) and plan the spray again."""
    app = event.application
    event.application, event.status = None, SprayEvent.Status.PLANNED
    event.save(update_fields=["application", "status", "updated"])
    if app:
        app.delete()
    if reopen_task:
        task = event_task(event)
        if task and task.completed:
            from planner.services import set_completed
            set_completed(task, False)


@transaction.atomic
def skip(event: SprayEvent, user=None, note: str = "") -> None:
    if event.status == SprayEvent.Status.DONE:
        unrecord(event, reopen_task=False)
    event.status, event.note = SprayEvent.Status.SKIPPED, note or event.note
    event.save(update_fields=["status", "note", "updated"])
    task = event_task(event)
    if task and not task.completed:
        from planner.services import set_completed
        set_completed(task, True, user)


@transaction.atomic
def reopen(event: SprayEvent) -> None:
    if event.status == SprayEvent.Status.DONE:
        unrecord(event)
        return
    event.status = SprayEvent.Status.PLANNED
    event.save(update_fields=["status", "updated"])
    task = event_task(event)
    if task and task.completed:
        from planner.services import set_completed
        set_completed(task, False)
    elif task is None:
        sync_task(event)


# ------------------------------------------------------------------------------------------------ needs
@dataclass
class NeedRow:
    material: Material
    unit: str                          # display unit (the inventory's, else the material's)
    needed: Decimal = D0
    on_hand: Decimal | None = D0
    on_order: Decimal = D0
    for_stock: list = field(default_factory=list)   # stock recipe names whose batches need it
    supplier: object = None
    price_per_base: Decimal | None = None

    @property
    def short(self) -> Decimal:
        if self.on_hand is None:
            return self.needed - self.on_order
        return max(D0, self.needed - self.on_hand - self.on_order)

    @property
    def unit_label(self):
        return units.UNIT_LABELS.get(self.unit, self.unit)

    @property
    def est_cost(self):
        if self.price_per_base is None:
            return None
        return (self.price_per_base * units.to_base(self.short, self.unit)).quantize(Decimal("0.01"))


@dataclass
class StockNeed:
    recipe: object
    needed_ml: float
    available_ml: float

    @property
    def short_ml(self):
        return max(0.0, self.needed_ml - self.available_ml)

    @property
    def batches(self):
        return self.short_ml / self.recipe.batch_ml if self.recipe.batch_ml else 0.0


def _supplier_for(farm, material):
    from .reorder import last_purchase
    sups = list(material.suppliers.all())
    mine = [s for s in sups if s.farm_id == farm.pk]
    if mine or sups:
        return (mine or sups)[0]
    lp = last_purchase(InventoryItem(farm=farm, material=material))
    return lp.purchase.supplier if lp else None


def needs(farm, start: date, end: date):
    """What the planned sprays between start and end use, against what's on hand and on order.
    Returns (material rows grouped [(supplier, [NeedRow])], stock needs [StockNeed], events counted)."""
    events = (SprayEvent.objects.for_farm(farm)
              .filter(status=SprayEvent.Status.PLANNED, program__active=True, date__gte=start, date__lte=end)
              .select_related("program__tank_mix", "program__applicator"))
    mat_need, stock_need, n = {}, {}, 0
    for ev in events:
        n += 1
        for ln in plan(ev.program, ev.date).lines:
            if ln.kind == "stock":
                stock_need[ln.recipe.pk] = stock_need.get(ln.recipe.pk, (ln.recipe, 0.0))
                stock_need[ln.recipe.pk] = (ln.recipe, stock_need[ln.recipe.pk][1] + ln.total)
            else:
                key = ln.material.pk
                m, kind, q, srcs = mat_need.get(key, (ln.material, ln.unit_kind, 0.0, set()))
                mat_need[key] = (m, kind, q + ln.total, srcs)

    stocks = []
    for recipe, ml in stock_need.values():
        avail = float(sum((b.remaining_ml for b in RecipeBatch.objects.for_farm(farm).filter(
            Q(recipe=recipe) | Q(recipe__copied_from=recipe) | Q(recipe=recipe.copied_from_id or 0),
            remaining_ml__gt=0)), D0))
        sn = StockNeed(recipe, ml, avail)
        stocks.append(sn)
        if sn.short_ml > 0 and recipe.batch_ml:
            factor = sn.short_ml / recipe.batch_ml
            for c in recipe.components.select_related("material"):
                kind = units.kind(c.unit)
                q = float(units.to_base(c.amount, c.unit)) * factor
                m, k, tot, srcs = mat_need.get(c.material_id, (c.material, kind, 0.0, set()))
                if k != kind:
                    continue
                srcs.add(recipe.name)
                mat_need[c.material_id] = (m, k, tot + q, srcs)

    on_order = {}
    for pl in PurchaseLine.objects.filter(purchase__farm=farm, purchase__status=Purchase.Status.ORDERED):
        on_order.setdefault(pl.material_id, []).append(pl)
    inv = {i.material_id: i for i in InventoryItem.objects.for_farm(farm)}

    rows = []
    for mid, (m, kind, q_base, srcs) in mat_need.items():
        item = inv.get(mid)
        unit = item.unit if item and units.kind(item.unit) == kind else (
            m.default_unit if units.kind(m.default_unit) == kind else units.base_unit("g" if kind == "mass" else "ml"))
        row = NeedRow(material=m, unit=unit, needed=units.from_base(q_base, unit).quantize(Decimal("0.001")),
                      for_stock=sorted(srcs), supplier=_supplier_for(farm, m), price_per_base=m.price_per_base(farm))
        if item is None:
            row.on_hand = D0
        elif units.kind(item.unit) == kind:
            row.on_hand = item.on_hand if item.unit == unit else units.convert(item.on_hand, item.unit, unit)
        else:
            row.on_hand = None   # counted by weight, needed by volume (or the reverse): can't compare
        for pl in on_order.get(mid, []):
            try:
                row.on_order += units.convert(pl.quantity, pl.unit, unit)
            except ValueError:
                pass
        rows.append(row)
    groups = {}
    for r in sorted(rows, key=lambda r: r.material.name.lower()):
        groups.setdefault(r.supplier, []).append(r)
    grouped = sorted(groups.items(), key=lambda kv: (kv[0] is None, str(kv[0] or "").lower()))
    return grouped, sorted(stocks, key=lambda s: s.recipe.name), n


@transaction.atomic
def create_orders(farm, grouped, user=None, expected_on=None) -> list[Purchase]:
    """One 'ordered' purchase per supplier for everything short. Quantities round up to 2 decimals."""
    out = []
    for supplier, rows in grouped:
        short = [r for r in rows if r.short > 0]
        if not short:
            continue
        p = Purchase.objects.create(farm=farm, supplier=supplier, status=Purchase.Status.ORDERED,
                                    date=timezone.localdate(), expected_on=expected_on,
                                    notes="Created from Spray needs. Adjust quantities to package sizes.")
        for r in short:
            qty = (r.short * 100).to_integral_value(rounding="ROUND_CEILING") / 100
            PurchaseLine.objects.create(purchase=p, material=r.material, quantity=qty, unit=r.unit,
                                        total_cost=r.est_cost or D0)
        out.append(p)
    return out
