import json
import re
from datetime import date

from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, Sum
from django.http import Http404, HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import farm_role
from core import files
from core.crud import Crud

from . import bedmap, trends
from .forms import BulkBedsForm, CropForm, LabTestForm, ObservationForm, PlantingForm, VarietyForm
from .models import Bed, Block, BrixReading, Crop, FieldTest, Harvest, LabTest, Observation, Planting, Variety


def _with_bed(request):
    init = {"date": timezone.localdate()}
    if request.GET.get("bed"):
        init["bed"] = request.GET["bed"]
    return init


def bed_url(obj, farm):
    return f"{farm.base_url}garden/beds/{obj.pk}/"


def _bed_choices(farm):
    return [(b.pk, b.name) for b in Bed.objects.for_farm(farm).filter(active=True)]


def _block_choices(farm):
    return [(b.pk, b.name) for b in Block.objects.for_farm(farm)] + [("none", "(no block)")]


def save_photos(obj, request, created):
    for up in request.FILES.getlist("new_photos"):
        obj.photos.add(files.save_upload(up, request.farm, request.user))
    if created and hasattr(obj, "observer_id") and not obj.observer_id:
        obj.observer = request.user
        obj.save(update_fields=["observer"])


def save_report(obj, request, created):
    up = request.FILES.get("report_upload")
    if up:
        obj.report = files.save_upload(up, request.farm, request.user)
        obj.save(update_fields=["report"])


def _year_choices(farm):
    y = timezone.localdate().year
    return [(str(v), str(v)) for v in range(y + 1, y - 6, -1)]


BED_FILTER = [("bed", "Bed", "bed_id", _bed_choices)]

CRUDS = {
    "blocks": Crud(Block, "blocks", "Blocks", ["name", "description", "irrigation_zone", "rotation_group", "sort"],
                   [("Block", "name"), ("Beds", lambda o: o.beds.count()), ("Irrigation", "irrigation_zone"),
                    ("Rotation group", "rotation_group")], icon="🧱", app="garden",
                   intro="Blocks group beds that share a location, irrigation zone or rotation."),
    "beds": Crud(Bed, "beds", "Beds", ["name", "block", "length_ft", "width_in", "perennial", "active", "sort", "notes"],
                 [("Bed", "name"), ("Block", "block"), ("Length (ft)", "length_ft"), ("Width (in)", "width_in"),
                  ("Area (ft²)", "area_sqft"), ("Now growing", lambda o: ", ".join(p.crop.name for p in o.current_plantings()))],
                 icon="🛏️", app="garden", detail_url=bed_url, search_fields=("name", "notes"),
                 filters=[("block", "Block", "block_id", _block_choices)],
                 initial=lambda r: {"width_in": r.farm.default_bed_width_in}),
    "crops": Crud(Crop, "crops", "Crops", [],
        [("Crop", "name"), ("Type", "category"), ("Life", lambda o: o.life_label()), ("Family", "family"),
         ("Start indoors", lambda o: _wk(o.start_indoors_wk)), ("Transplant", lambda o: _wk(o.transplant_wk)),
         ("Direct sow", lambda o: _wk(o.direct_sow_wk)),
         ("Days / harvest", lambda o: o.harvest_label() if o.is_perennial else (o.days_to_maturity or "")),
         ("Rows/bed", "rows_per_bed")],
        icon="🌱", app="garden", form_class=CropForm, search_fields=("name", "family"),
        filters=[("category", "Type", "category", lambda f: Crop.Category.choices),
                 ("life_cycle", "Life cycle", "life_cycle", lambda f: Crop.LifeCycle.choices)],
        intro="Weeks are relative to your farm's average last spring frost (−4 = four weeks before). "
              "Perennials have a life in years and calendar harvest windows instead of successions and days "
              "to maturity. See the <a href='calendar/'>planting calendar</a> for dated windows."),
    "varieties": Crud(Variety, "varieties", "Varieties", [],
                      [("Variety", "name"), ("Crop", "crop"),
                       ("Days / harvest", lambda o: o.harvest_label() if o.crop.is_perennial else (o.days_to_maturity or "")),
                       ("Life (yr)", lambda o: (o.effective_life_years() or "") if o.crop.is_perennial else ""),
                       ("Supplier", "supplier")],
                      singular="Variety", icon="🏷️", app="garden", form_class=VarietyForm,
                      search_fields=("name", "crop__name")),
    "plantings": Crud(Planting, "plantings", "Plantings", [], [
        ("Crop", lambda o: str(o.crop) + (f" – {o.variety.name}" if o.variety_id else "")), ("Bed", "bed"),
        ("Year", "year"), ("Status", "status"), ("Start indoors", "start_indoors_date"), ("Sow", "sow_date"),
        ("Transplant", "transplant_date"), ("First harvest", "first_harvest_date")],
        icon="🌿", app="garden", form_class=PlantingForm, search_fields=("crop__name", "bed__name", "notes"),
        filters=BED_FILTER + [("year", "Year", "year", _year_choices),
                              ("status", "Status", "status", lambda f: Planting.Status.choices)],
        initial=lambda r: {"year": timezone.localdate().year,
                           **{k: r.GET[k] for k in ("bed", "crop") if r.GET.get(k, "").isdigit()}}),
    "observations": Crud(Observation, "observations", "Observations", [], [
        ("Date", "date"), ("Bed", "bed"), ("Pyramid", lambda o: o.pyramid_level or "—"), ("Pests", "pest_pressure"),
        ("Disease", "disease_pressure"), ("Notes", lambda o: (o.notes or "")[:80]), ("Photos", lambda o: o.photos.count() or "")],
        icon="👀", app="garden", edit_role=Role.HELPER, form_class=ObservationForm, initial=_with_bed,
        after_save=save_photos, filters=BED_FILTER, search_fields=("notes", "pests_seen", "diseases_seen"),
        intro="Rate the plants against John Kempf's Plant Health Pyramid: each level reached makes the crop "
              "resistant to a wider group of pests and diseases."),
    "brix": Crud(BrixReading, "brix", "Brix readings", ["bed", "planting", "date", "time", "brix", "tissue", "notes"],
                 [("Date", "date"), ("Time", "time"), ("Bed", "bed"), ("°Brix", "brix"), ("Tissue", "tissue"), ("Notes", "notes")],
                 singular="Brix reading", icon="🍬", app="garden", edit_role=Role.HELPER, filters=BED_FILTER,
                 initial=lambda r: {**_with_bed(r), "time": timezone.localtime().time().replace(second=0, microsecond=0)}),
    "lab-tests": Crud(LabTest, "lab-tests", "Lab tests", [], [
        ("Date", "sample_date"), ("Type", "type"), ("Lab", "lab"), ("Beds", lambda o: ", ".join(b.name for b in o.beds.all())),
        ("Results", lambda o: len(o.values or {})), ("Report", lambda o: "📄" if o.report_id else "")],
        icon="🧫", app="garden", form_class=LabTestForm, after_save=save_report,
        filters=[("type", "Type", "type", lambda f: LabTest.Type.choices)],
        initial=lambda r: {"sample_date": timezone.localdate()},
        intro="Soil tests, sap analysis (new vs old leaf), tissue, water and biology tests. Attach the lab's PDF."),
    "field-tests": Crud(FieldTest, "field-tests", "Field tests", [
        "bed", "date", "ph", "ec_us_cm", "soil_temp_f", "moisture_pct", "compaction_psi", "compaction_depth_in",
        "infiltration_min_per_in", "slake_score", "worms_per_sqft", "smell", "notes"],
        [("Date", "date"), ("Bed", "bed"), ("pH", "ph"), ("EC", "ec_us_cm"), ("Infiltration", "infiltration_min_per_in"),
         ("Slake", "slake_score"), ("Worms", "worms_per_sqft")],
        icon="🔬", app="garden", edit_role=Role.HELPER, initial=_with_bed, filters=BED_FILTER),
    "harvests": Crud(Harvest, "harvests", "Harvests", ["bed", "planting", "date", "quantity", "unit", "brix", "quality",
                                                       "shelf_life_days", "notes"],
                     [("Date", "date"), ("Bed", "bed"), ("Crop", lambda o: o.planting.crop.name if o.planting_id else ""),
                      ("Qty", "quantity"), ("Unit", "unit"), ("°Brix", "brix"), ("Quality", "quality")],
                     icon="🧺", app="garden", edit_role=Role.HELPER, initial=_with_bed, filters=BED_FILTER),
}


def _wk(v):
    if v is None:
        return ""
    return f"{v:+d} wk" if v else "frost date"


@farm_role(Role.VIEWER)
def garden_home(request, farm):
    f = request.farm
    blocks = list(Block.objects.for_farm(f).prefetch_related("beds"))
    loose = Bed.objects.for_farm(f).filter(block__isnull=True)
    year = timezone.localdate().year
    plantings = Planting.objects.for_farm(f).filter(Planting.in_year(year)).exclude(status__in=["done", "failed"]) \
        .select_related("crop", "bed")
    by_bed = {}
    for p in plantings:
        by_bed.setdefault(p.bed_id, []).append(p)
    totals = Bed.objects.for_farm(f).filter(active=True).aggregate(n=Count("id"), ft=Sum("length_ft"))
    return render(request, "garden/home.html", {
        "blocks": blocks, "loose": loose, "by_bed": by_bed, "year": year, "totals": totals,
        "harvest_lb": Harvest.objects.for_farm(f).filter(date__year=year, unit="lb").aggregate(s=Sum("quantity"))["s"],
        "avg_brix": BrixReading.objects.for_farm(f).filter(date__year=year).aggregate(a=Avg("brix"))["a"],
    })


@farm_role(Role.VIEWER)
def bed_detail(request, farm, pk):
    bed = Bed.objects.for_farm(request.farm).filter(pk=pk).select_related("block").first()
    if bed is None:
        raise Http404
    from inputs.models import Application
    events = []
    for p in bed.plantings.select_related("crop", "variety"):
        for field, verb in (("start_indoors_date", "Seeded indoors"), ("sow_date", "Direct sown"),
                            ("transplant_date", "Transplanted"), ("first_harvest_date", "First harvest"),
                            ("end_date", "Finished")):
            d = getattr(p, field)
            if d:
                events.append((d, "🌱", f"{verb}: {p.crop.name}{' – ' + p.variety.name if p.variety_id else ''}",
                               f"plantings/{p.pk}/edit/"))
    for o in bed.observations.prefetch_related("photos"):
        events.append((o.date, "👀", f"Observation — pyramid level {o.pyramid_level or '?'}"
                       + (f", pests {o.pest_pressure}/5" if o.pest_pressure is not None else "")
                       + (f": {o.notes[:120]}" if o.notes else ""), f"observations/{o.pk}/edit/", list(o.photos.all())))
    for b in bed.brix_readings.all():
        events.append((b.date, "🍬", f"Brix {b.brix}° {b.tissue}", f"brix/{b.pk}/edit/"))
    for t in bed.field_tests.all():
        events.append((t.date, "🔬", "Field test" + (f" pH {t.ph}" if t.ph else "") + (f", EC {t.ec_us_cm}" if t.ec_us_cm else ""),
                       f"field-tests/{t.pk}/edit/"))
    for t in bed.lab_tests.all():
        events.append((t.sample_date, "🧫", f"{t.get_type_display()} ({t.lab})", f"lab-tests/{t.pk}/edit/"))
    for h in bed.harvests.all():
        events.append((h.date, "🧺", f"Harvest {h.quantity} {h.unit}" + (f", {h.brix}° Brix" if h.brix else ""),
                       f"harvests/{h.pk}/edit/"))
    for a in Application.objects.for_farm(request.farm).filter(beds=bed).select_related("batch__recipe", "material", "tank_mix"):
        events.append((a.date, "💦", f"{a.get_method_display()}: {a.batch or a.material or a.tank_mix or ''} "
                       f"{a.rate_note} (${a.cost})", f"../inputs/applications/{a.pk}/edit/"))
    def link(rel):  # "plantings/3/edit/" → garden page; "../inputs/…" → farm page
        return request.farm.base_url + rel[3:] if rel.startswith("../") else f"{request.farm.base_url}garden/{rel}"
    events = [(e[0], e[1], e[2], link(e[3]), e[4] if len(e) > 4 else ()) for e in events]
    events.sort(key=lambda e: e[0], reverse=True)
    tasks = bed.tasks.filter(completed=False).order_by("due_date")[:10]
    return render(request, "garden/bed.html", {"bed": bed, "events": events, "tasks": tasks,
                                               "plantings": bed.current_plantings().select_related("crop", "variety"),
                                               "brix_chart": trends.bed_brix(bed), "yield_chart": trends.bed_yield(bed)})


def _copy_name(farm, name: str) -> str:
    """Next free name for a copy: A-01 → A-02 (skipping names in use, keeping zero-padding); else "X copy"."""
    taken = set(Bed.objects.for_farm(farm).values_list("name", flat=True))
    m = re.match(r"^(.*?)(\d+)$", name)
    if m:
        prefix, digits = m.groups()
        n = int(digits)
        while True:
            n += 1
            cand = f"{prefix}{str(n).zfill(len(digits))}"
            if len(cand) > 40:
                break
            if cand not in taken:
                return cand
    base = f"{name[:35]} copy"
    cand, n = base, 2
    while cand in taken:
        cand, n = f"{base} {n}", n + 1
    return cand


@require_POST
@farm_role(Role.MANAGER)
def bed_duplicate(request, farm, pk):
    """Copy a bed's settings (not its plantings, records or map spot) and open the copy for editing."""
    bed = Bed.objects.for_farm(request.farm).filter(pk=pk).first()
    if bed is None:
        raise Http404
    copy = Bed.objects.create(farm=request.farm, block=bed.block, name=_copy_name(request.farm, bed.name),
                              length_ft=bed.length_ft, width_in=bed.width_in, perennial=bed.perennial,
                              active=bed.active, notes=bed.notes, sort=bed.sort)
    messages.success(request, f"Bed {bed.name} duplicated as {copy.name}. Adjust it and save.")
    return redirect(f"{request.farm.base_url}garden/beds/{copy.pk}/edit/")


@farm_role(Role.MANAGER)
def beds_bulk(request, farm):
    form = BulkBedsForm(request.POST or None, farm=request.farm)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        width = max(2, len(str(d["start"] + d["count"] - 1)))
        made = 0
        with transaction.atomic():
            for i in range(d["start"], d["start"] + d["count"]):
                name = f"{d['prefix']}{str(i).zfill(width)}"
                try:
                    with transaction.atomic():
                        Bed.objects.create(farm=request.farm, block=d["block"], name=name, length_ft=d["length_ft"],
                                           width_in=d["width_in"], sort=i)
                    made += 1
                except IntegrityError:
                    pass
        messages.success(request, f"Created {made} bed{'s' if made != 1 else ''}.")
        return redirect(f"{request.farm.base_url}garden/")
    return render(request, "garden/beds_bulk.html", {"form": form})


@farm_role(Role.HELPER)
def quick_log(request, farm):
    beds = Bed.objects.for_farm(request.farm).filter(active=True)
    return render(request, "garden/quick_log.html", {"beds": beds, "bed": request.GET.get("bed", "")})


@farm_role(Role.VIEWER)
def crop_calendar(request, farm):
    f = request.farm
    year = int(request.GET.get("year") or timezone.localdate().year)
    lf, ff = f.frost_dates_for(year)
    rows = []
    for c in Crop.objects.visible_to(f).order_by("name"):
        w = c.windows(f, year)
        if w or c.harvest_windows():
            rows.append({"crop": c, **w})
    key = request.GET.get("sort", "start")
    far = date(year + 1, 1, 1)
    rows.sort(key=lambda r: (r.get("start_indoors") or r.get("direct_sow") or r.get("transplant") or far)
              if key == "start" else r["crop"].name)
    return render(request, "garden/calendar.html", {"rows": rows, "year": year, "lf": lf, "ff": ff,
                                                    "missing_frost": not (lf and ff)})



def _year(request):
    y = request.GET.get("year", "")
    return int(y) if y.isdigit() and 2000 <= int(y) <= 2100 else timezone.localdate().year


@farm_role(Role.VIEWER)
def bed_map(request, farm):
    f = request.farm
    mode = request.GET.get("color", "crop")
    if mode not in dict(bedmap.MODES):
        mode = "crop"
    year = _year(request)
    beds = bedmap.layout(f)
    legend = bedmap.colour(f, beds, mode, year, timezone.localdate())
    x, y, w, h = bedmap.extent(beds)
    return render(request, "garden/map.html", {
        "beds": beds, "frames": bedmap.block_frames(beds), "vb": f"{x:.1f} {y:.1f} {w:.1f} {h:.1f}",
        "aspect": f"{w:.1f} / {h:.1f}", "ar": f"{w / h:.4f}", "modes": bedmap.MODES, "mode": mode, "legend": legend, "year": year,
        "years": [int(v) for v, _ in _year_choices(f)], "unplaced": sum(1 for b in beds if not b.placed),
        "label_ft": 1.3, "edit": request.GET.get("edit") == "1" and request.membership.can_edit,
    })


@require_POST
@farm_role(Role.MANAGER)
def bed_map_save(request, farm):
    if request.POST.get("reset") == "1":
        n = bedmap.clear_positions(request.farm)
        messages.success(request, f"Map reset: {n} beds back in their default rows.")
        return redirect(f"{request.farm.base_url}garden/map/?edit=1")
    try:
        items = json.loads(request.POST.get("positions") or request.body or "[]")
        if isinstance(items, dict):
            items = items.get("beds", [])
        n = bedmap.save_positions(request.farm, items)
    except (ValueError, TypeError, KeyError):
        return HttpResponseBadRequest("Bad positions")
    if request.headers.get("Accept", "").startswith("application/json"):
        return JsonResponse({"saved": n})
    messages.success(request, f"Map saved ({n} beds).")
    return redirect(f"{request.farm.base_url}garden/map/")


@farm_role(Role.VIEWER)
def garden_trends(request, farm):
    year = _year(request)
    return render(request, "garden/trends.html", {"year": year, "t": trends.farm_trends(request.farm, year),
                                                  "years": [int(v) for v, _ in _year_choices(request.farm)]})
