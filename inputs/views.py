import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import ProtectedError, Sum
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import farm_role, require_edit_shared, require_role
from core import files
from core.crud import Crud
from garden.models import Bed

from . import formulation as fm
from . import units
from .copying import COPIERS
from .publishing import Published, move_to_core, publish
from .forms import (ApplicationForm, ApplicatorForm, BatchForm, ComponentFormSet, PurchaseForm, PurchaseLineFormSet, RecipeForm,
                    TankLineFormSet, TankMixForm, TargetFormSet)
from .models import (Application, Applicator, InventoryItem, Material, Purchase, Recipe, RecipeBatch, SprayEvent,
                     Supplier, TankMix)


def split_steps(text: str) -> list[str]:
    """One step per line; drop the '1.' / '-' markers (the page numbers them)."""
    return [re.sub(r"^\s*(?:\d+[.)]|[-*•])\s*", "", ln).strip() for ln in (text or "").splitlines() if ln.strip()]


def _f(v, default=None):
    try:
        return float(Decimal(str(v)))
    except (InvalidOperation, TypeError, ValueError):
        return default


def _app_initial(request):
    init = {"date": timezone.localdate(), "time": timezone.localtime().time().replace(second=0, microsecond=0)}
    if request.GET.get("bed"):
        init["beds"] = [request.GET["bed"]]
    for k in ("tank_mix", "batch", "material", "quantity", "spray_volume_gal", "rate_note", "method"):
        if request.GET.get(k):
            init[k] = request.GET[k]
    if request.GET.get("beds"):
        init["beds"] = request.GET["beds"].split(",")
    from environment.weather import conditions_text
    init["weather"] = conditions_text(request.farm)  # live conditions now, else today's recorded weather
    return init


def _set_applied_by(obj, request, created):
    fields = []
    if created and not obj.applied_by_id:
        obj.applied_by = request.user
        fields.append("applied_by")
    if created and not obj.weather:
        # e.g. logged later for an earlier day: use that day's recorded weather
        from environment.weather import conditions_text
        obj.weather = conditions_text(request.farm, obj.date, live=False)
        if obj.weather:
            fields.append("weather")
    if fields:
        obj.save(update_fields=fields)


def _batch_initial(request):
    init = {"made_on": timezone.localtime().replace(second=0, microsecond=0), "volume": 1, "unit": "gal"}
    if request.GET.get("recipe"):
        init["recipe"] = request.GET["recipe"]
        r = Recipe.objects.filter(pk=request.GET["recipe"]).first()
        if r:
            init["volume"], init["unit"] = request.GET.get("volume") or r.batch_volume, request.GET.get("unit") or r.batch_unit
    return init


def _batch_saved(obj, request, created):
    if created and not obj.made_by_id:
        obj.made_by = request.user
        obj.save(update_fields=["made_by"])


CRUDS = {
    "suppliers": Crud(Supplier, "suppliers", "Suppliers",
                      ["name", "website", "phone", "email", "account_no", "location", "notes"],
                      [("Supplier", "name"), ("Location", "location"), ("Phone", "phone"), ("Website", "website")],
                      icon="🏪", app="inputs", search_fields=("name", "location")),
    "applicators": Crud(Applicator, "applicators", "Applicators", [], [
        ("Applicator", "name"), ("Type", "kind"), ("Tank", lambda o: f"{units.plain(o.tank_gal)} gal"),
        ("Output", lambda o: f"{units.plain(o.gal_per_100ft)} gal/100 ft"),
        ("Calibrated", lambda o: o.calibrated_on.strftime("%b %-d, %Y") if o.calibrated_on else "—")],
        icon="🎒", app="inputs", form_class=ApplicatorForm,
        intro="Sprayers, injectors and cans. Core lists typical ones — copy one to your farm and calibrate it, so "
              "spray programs know how many gallons each 100 bed-feet takes."),
    "materials": Crud(Material, "materials", "Materials", [
        "name", "role", "formula", "molecular_weight", "elements", "purity", "supplies", "typical_rates",
        "organic_status", "safety_notes", "default_unit", "price", "price_unit", "suppliers", "notes"],
        [("Material", "name"), ("Type", "role"), ("Supplies", "supplies"), ("Organic", "organic_status"),
         ("Ref. price", lambda o: f"${o.price}/{o.price_unit}" if o.price is not None else "")],
        icon="🧪", app="inputs", search_fields=("name", "supplies", "formula"),
        filters=[("role", "Type", "role", lambda f: Material.Role.choices)],
        intro="The Core catalog of organic inputs, with what each supplies. Add your own, or copy a Core material to "
              "set your own price and notes."),
    "batches": Crud(RecipeBatch, "batches", "Batches", [], [
        ("Recipe", "recipe"), ("Made", lambda o: timezone.localtime(o.made_on).strftime("%b %-d, %Y")),
        ("Volume", lambda o: f"{o.volume} {o.unit}"), ("Left", lambda o: f"{units.from_base(o.remaining_ml, 'ml'):.0f} mL"),
        ("Ready", lambda o: "✔" if o.is_ready else timezone.localtime(o.ready_at).strftime("%a %H:%M")),
        ("Cost", lambda o: f"${o.cost}")],
        singular="Batch", icon="🫙", app="inputs", edit_role=Role.HELPER, form_class=BatchForm,
        initial=_batch_initial, after_save=_batch_saved,
        detail_url=lambda o, farm: f"{farm.base_url}inputs/batches/{o.pk}/"),
    "applications": Crud(Application, "applications", "Applications", [], [
        ("Date", "date"), ("What", lambda o: str(o.batch or o.material or o.tank_mix or "")),
        ("Beds", lambda o: ", ".join(b.name for b in o.beds.all())), ("Method", "method"), ("Rate", "rate_note"),
        ("Cost", lambda o: f"${o.cost}"), ("Per 100 ft", lambda o: f"${o.cost_per_100ft()}" if o.cost_per_100ft() else "")],
        icon="💦", app="inputs", edit_role=Role.HELPER, form_class=ApplicationForm, initial=_app_initial,
        after_save=_set_applied_by, search_fields=("rate_note", "notes"),
        intro="Every soil or foliar application, its cost (from your purchase prices or batch cost) and the test that justified it."),
    "inventory": Crud(InventoryItem, "inventory", "Inventory", ["material", "on_hand", "unit", "reorder_at", "location", "notes"],
                      [("Material", "material"), ("On hand", lambda o: f"{units.plain(o.on_hand)} {o.unit}"),
                       ("Reorder at", "reorder_at"), ("Low?", lambda o: "⚠ reorder" if o.low else ""), ("Where", "location")],
                      singular="Inventory item", icon="📦", app="inputs",
                      intro="Purchases add to inventory automatically. Adjust counts here after a stock-take."),
}


# ----------------------------------------------------------------------------------- overview
@farm_role(Role.VIEWER)
def inputs_home(request, farm):
    f = request.farm
    year = timezone.localdate().year
    apps = Application.objects.for_farm(f).filter(date__year=year)
    return render(request, "inputs/home.html", {
        "recipes": Recipe.objects.visible_to(f).order_by("kind", "name"),
        "tank_mixes": TankMix.objects.visible_to(f),
        "batches": RecipeBatch.objects.for_farm(f).filter(remaining_ml__gt=0).select_related("recipe")[:10],
        "low": [i for i in InventoryItem.objects.for_farm(f).select_related("material") if i.low],
        "spend": Purchase.objects.for_farm(f).filter(date__year=year),
        "app_cost": apps.aggregate(s=Sum("cost"))["s"] or 0, "app_count": apps.count(), "year": year,
        "sprays": SprayEvent.objects.for_farm(f).filter(
            status="planned", program__active=True, date__lte=timezone.localdate() + timedelta(days=14))
        .select_related("program").order_by("date")[:8],
        "today": timezone.localdate(),
    })


# ----------------------------------------------------------------------------------- recipes
def _recipe(request, pk) -> Recipe:
    r = Recipe.objects.visible_to(request.farm).filter(pk=pk).first()
    if r is None:
        raise Http404
    return r


@farm_role(Role.VIEWER)
def recipe_list(request, farm):
    qs = Recipe.objects.visible_to(request.farm)
    kind = request.GET.get("kind", "")
    if kind:
        qs = qs.filter(kind=kind)
    return render(request, "inputs/recipe_list.html", {"recipes": qs, "kind": kind, "kinds": Recipe.Kind.choices})


@farm_role(Role.VIEWER)
def recipe_detail(request, farm, pk):
    r = _recipe(request, pk)
    f = request.farm
    # batch size & tank size chosen by the user (defaults: the recipe's own batch, 1 gallon tank)
    vol = _f(request.GET.get("volume"), float(r.batch_volume))
    vunit = request.GET.get("unit") or r.batch_unit
    vol_ml = float(units.to_base(vol, vunit))
    factor = vol_ml / r.batch_ml if r.batch_ml else 1.0
    tank = _f(request.GET.get("tank"), 1.0)
    tunit = request.GET.get("tank_unit") or "gal"
    tank_ml = float(units.to_base(tank, tunit))
    comps = []
    for c in r.components.select_related("material"):
        scaled = c.amount * Decimal(str(factor))
        p = c.material.price_per_base(f)
        comps.append({"c": c, "amount": scaled, "cost": (p * units.to_base(scaled, c.unit)) if p is not None else None,
                      "oz": units.convert(scaled, c.unit, "oz") if units.kind(c.unit) == "mass" else None})
    stock = r.analyze(f, vol_ml)
    table, audit = [], []
    if stock:
        table = fm.dilution_table(stock, [(t.label, float(t.ppm), t.recommended) for t in r.targets.all()], tank_ml)
        base_stock = r.analyze(f)  # stated figures refer to the recipe's own batch size
        audit = fm.audit(base_stock, r.stated or {}) if r.stated else []
    steps = split_steps(r.steps)
    return render(request, "inputs/recipe_detail.html", {
        "r": r, "comps": comps, "stock": stock, "table": table, "audit": audit, "steps": steps,
        "vol": vol, "vunit": vunit, "tank": tank, "tunit": tunit, "unit_choices": units.UNIT_CHOICES,
        "batch_cost": sum((x["cost"] for x in comps if x["cost"] is not None), Decimal(0)),
        "missing_prices": [x["c"].material for x in comps if x["cost"] is None],
        "editable": r.farm_id == f.pk and request.membership.can_edit or (r.farm_id is None and request.user.can_curate()),
        "my_copies": Recipe.objects.filter(copied_from=r, farm=f) if r.farm_id is None else [],
        "my_suggestions": r.suggestions.order_by("-created")[:3] if r.farm_id else [],
        "batches": r.batches.filter(farm=f)[:10],
    })


@farm_role(Role.VIEWER)  # Core rows: curators; farm rows: managers (checked below)
def recipe_edit(request, farm, pk=None):
    r = _recipe(request, pk) if pk else None
    if r is not None:
        require_edit_shared(request, r)
    elif not (request.membership.can_edit or request.user.can_curate()):
        require_role(request, Role.MANAGER)
    elif request.method == "POST" and not request.membership.can_edit and not _wants_core(request):
        raise PermissionDenied("Your role here only allows saving this to Core.")
    form = RecipeForm(request.POST or None, instance=r, farm=request.farm)
    inst = r or Recipe(farm=request.farm)
    comps = ComponentFormSet(request.POST or None, instance=inst, prefix="c", form_kwargs={"farm": request.farm})
    targets = TargetFormSet(request.POST or None, instance=inst, prefix="t", form_kwargs={"farm": request.farm})
    if request.method == "POST" and form.is_valid() and comps.is_valid() and targets.is_valid():
        with transaction.atomic():
            obj = form.save(commit=False)
            if obj.pk is None:
                obj.farm = request.farm
            elif obj.farm_id is None:
                obj.version += 1
            obj.save()
            comps.instance = targets.instance = obj
            comps.save()
            targets.save()
            if r is None and _wants_core(request):
                obj, extra = move_to_core(obj)
                _core_saved_message(request, "Recipe", extra)
            else:
                messages.success(request, "Recipe saved.")
        return redirect(f"{request.farm.base_url}inputs/recipes/{obj.pk}/")
    return render(request, "inputs/recipe_form.html", {"form": form, "comps": comps, "targets": targets, "r": r})


@require_POST
@farm_role(Role.VIEWER)  # require_edit_shared decides
def recipe_delete(request, farm, pk):
    r = _recipe(request, pk)
    require_edit_shared(request, r)
    if r.batches.exists():
        messages.error(request, "This recipe has batches recorded, so it can't be deleted.")
        return redirect(f"{request.farm.base_url}inputs/recipes/{r.pk}/")
    r.delete()
    messages.success(request, "Recipe deleted.")
    return redirect(f"{request.farm.base_url}inputs/recipes/")


# ----------------------------------------------------------------------------------- batches
@farm_role(Role.VIEWER)
def batch_detail(request, farm, pk):
    b = RecipeBatch.objects.for_farm(request.farm).filter(pk=pk).select_related("recipe").first()
    if b is None:
        raise Http404
    r = b.recipe
    factor = float(b.volume_ml) / r.batch_ml if r.batch_ml else 1
    comps = [{"c": c, "amount": c.amount * Decimal(str(factor))} for c in r.components.select_related("material")]
    return render(request, "inputs/batch_detail.html", {
        "b": b, "r": r, "comps": comps, "steps": split_steps(r.steps),
        "apps": b.applications.prefetch_related("beds"), "remaining_gal": units.from_base(b.remaining_ml, "gal")})


# ----------------------------------------------------------------------------------- tank mixes
def _tm(request, pk) -> TankMix:
    t = TankMix.objects.visible_to(request.farm).filter(pk=pk).first()
    if t is None:
        raise Http404
    return t


@farm_role(Role.VIEWER)
def tank_mix_list(request, farm):
    return render(request, "inputs/tank_mix_list.html", {"mixes": TankMix.objects.visible_to(request.farm)})


@farm_role(Role.VIEWER)
def tank_mix_detail(request, farm, pk):
    t = _tm(request, pk)
    f = request.farm
    beds = Bed.objects.for_farm(f).filter(active=True)
    chosen = [int(x) for x in request.GET.getlist("beds") if x.isdigit()]
    rate = _f(request.GET.get("rate"), 1.0)  # gallons of spray per 100 bed-feet
    bed_ft = sum((float(b.length_ft) for b in beds if b.pk in chosen), 0.0)
    area_sqft = sum((float(b.area_sqft) for b in beds if b.pk in chosen), 0.0)
    if chosen and bed_ft:
        tank_gal = round(bed_ft / 100 * rate, 2)
    else:
        tank_gal = _f(request.GET.get("tank"), float(units.from_base(t.tank_ml, "gal")))
    tank_ml = tank_gal * fm.GALLON_ML
    rows, result = t.calculate(f, tank_ml, area_sqft=area_sqft or None)
    return render(request, "inputs/tank_mix_detail.html", {
        "area_sqft": area_sqft,
        "t": t, "rows": rows, "result": result, "tank_gal": tank_gal, "beds": beds, "chosen": chosen, "rate": rate,
        "bed_ft": bed_ft, "per_gal": result.cost / tank_gal if tank_gal else 0,
        "editable": (t.farm_id == f.pk and request.membership.can_edit) or (t.farm_id is None and request.user.can_curate()),
        "my_copies": TankMix.objects.filter(copied_from=t, farm=f) if t.farm_id is None else [],
        "my_suggestions": t.suggestions.order_by("-created")[:3] if t.farm_id else [],
        "beds_csv": ",".join(str(b) for b in chosen),
    })


@farm_role(Role.VIEWER)  # Core rows: curators; farm rows: managers (checked below)
def tank_mix_edit(request, farm, pk=None):
    t = _tm(request, pk) if pk else None
    if t is not None:
        require_edit_shared(request, t)
    elif not (request.membership.can_edit or request.user.can_curate()):
        require_role(request, Role.MANAGER)
    elif request.method == "POST" and not request.membership.can_edit and not _wants_core(request):
        raise PermissionDenied("Your role here only allows saving this to Core.")
    form = TankMixForm(request.POST or None, instance=t, farm=request.farm)
    lines = TankLineFormSet(request.POST or None, instance=t or TankMix(farm=request.farm), prefix="l",
                            form_kwargs={"farm": request.farm})
    if request.method == "POST" and form.is_valid() and lines.is_valid():
        with transaction.atomic():
            obj = form.save(commit=False)
            if obj.pk is None:
                obj.farm = request.farm
            elif obj.farm_id is None:
                obj.version += 1
            obj.save()
            lines.instance = obj
            lines.save()
            if t is None and _wants_core(request):
                obj, extra = move_to_core(obj)
                _core_saved_message(request, "Tank mix", extra)
            else:
                messages.success(request, "Tank mix saved.")
        return redirect(f"{request.farm.base_url}inputs/tank-mixes/{obj.pk}/")
    return render(request, "inputs/tank_mix_form.html", {"form": form, "lines": lines, "t": t})


@require_POST
@farm_role(Role.VIEWER)  # require_edit_shared decides
def tank_mix_delete(request, farm, pk):
    t = _tm(request, pk)
    require_edit_shared(request, t)
    try:
        t.delete()
    except ProtectedError:
        messages.error(request, "This tank mix is used by a spray program. Delete or change the program first.")
        return redirect(f"{request.farm.base_url}inputs/tank-mixes/{t.pk}/")
    messages.success(request, "Tank mix deleted.")
    return redirect(f"{request.farm.base_url}inputs/tank-mixes/")


# ----------------------------------------------------------------------------------- purchases
@farm_role(Role.VIEWER)
def purchase_list(request, farm):
    qs = Purchase.objects.for_farm(request.farm).select_related("supplier", "receipt").prefetch_related("lines__material")
    return render(request, "inputs/purchase_list.html", {"purchases": qs})


@farm_role(Role.MANAGER)
def purchase_edit(request, farm, pk=None):
    p = Purchase.objects.for_farm(request.farm).filter(pk=pk).first() if pk else None
    if pk and p is None:
        raise Http404
    form = PurchaseForm(request.POST or None, request.FILES or None, instance=p, farm=request.farm,
                        initial=None if p else {"date": timezone.localdate()})
    lines = PurchaseLineFormSet(request.POST or None, instance=p or Purchase(farm=request.farm), prefix="p",
                                form_kwargs={"farm": request.farm})
    if request.method == "POST" and form.is_valid() and lines.is_valid():
        receipt = request.FILES.get("receipt_upload")
        stored = files.save_upload(receipt, request.farm, request.user) if receipt else None
        with transaction.atomic():
            obj = form.save(commit=False)
            obj.farm = request.farm
            if stored:
                obj.receipt = stored
            obj.save()
            lines.instance = obj
            lines.save()
        messages.success(request, "Purchase saved; inventory updated.")
        return redirect(f"{request.farm.base_url}inputs/purchases/")
    return render(request, "inputs/purchase_form.html", {"form": form, "lines": lines, "p": p})


@require_POST
@farm_role(Role.MANAGER)
def purchase_delete(request, farm, pk):
    p = Purchase.objects.for_farm(request.farm).filter(pk=pk).first()
    if p is None:
        raise Http404
    with transaction.atomic():
        for ln in p.lines.all():
            ln.delete()  # takes the quantity back out of inventory
        p.delete()
    messages.success(request, "Purchase deleted.")
    return redirect(f"{request.farm.base_url}inputs/purchases/")


# ----------------------------------------------------------------------------------- copy Core → farm
@require_POST
@farm_role(Role.MANAGER)
def copy_to_farm(request, farm, kind, pk):
    if kind not in COPIERS:
        raise Http404
    model, fn, url = COPIERS[kind]
    obj = model.objects.filter(pk=pk, farm__isnull=True).first()
    if obj is None:
        raise Http404
    new = fn(obj, request.farm)
    messages.success(request, f"Copied “{obj}” to your farm. Change it as you like — the Core original stays as it is.")
    return redirect(request.farm.base_url + url.format(pk=new.pk))



# ----------------------------------------------------------------------------------- publish farm → Core
def _wants_core(request) -> bool:
    return request.POST.get("to_core") == "1" and request.user.can_curate()


def _core_saved_message(request, what, extra):
    messages.success(request, f"{what} saved to Core — every farm can now use it."
                     + (f" Also published (used by it): {', '.join(map(str, extra))}." if extra else ""))


@require_POST
@farm_role(Role.VIEWER)  # curators only — checked below
def publish_to_core(request, farm, kind, pk):
    if not request.user.can_curate():
        raise PermissionDenied("Only Core Curators can publish to Core. Use “Suggest to Core” instead.")
    if kind not in COPIERS:
        raise Http404
    model, _copy, url = COPIERS[kind]
    obj = model.objects.filter(pk=pk, farm=request.farm).first()
    if obj is None:
        raise Http404
    mode = "update" if request.POST.get("mode") == "update" else "new"
    done = Published()
    try:
        core = publish(obj, mode, done)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(request.farm.base_url + url.format(pk=obj.pk))
    extra = [str(x) for x in done if x is not core]
    verb = f"Updated the Core original (now version {core.version})" if mode == "update" else "Published to Core"
    messages.success(request, f"{verb}: “{core}”. Your farm copy stays yours and tracks it."
                     + (f" Also published (used by it): {', '.join(extra)}." if extra else ""))
    return redirect(request.farm.base_url + url.format(pk=core.pk))


# ----------------------------------------------------------------------------------- suggest farm → Core
SUGGESTABLE = {"recipes": (Recipe, "recipe", "inputs/recipes/{pk}/"),
               "tank-mixes": (TankMix, "tank_mix", "inputs/tank-mixes/{pk}/")}


@require_POST
@farm_role(Role.MANAGER)
def suggest_to_core(request, farm, kind, pk):
    """Propose this farm recipe / tank mix for Core — as new, or as a change to the Core item it was copied from."""
    from library.models import Suggestion
    if kind not in SUGGESTABLE:
        raise Http404
    model, field, url = SUGGESTABLE[kind]
    obj = model.objects.filter(pk=pk, farm=request.farm).first()
    if obj is None:
        raise Http404
    as_change = request.POST.get("as") == "change" and bool(obj.copied_from_id and obj.copied_from.farm_id is None)
    message = request.POST.get("message", "").strip()
    pending = Suggestion.objects.filter(**{field: obj}, status=Suggestion.Status.PENDING).first()
    if pending:  # one open suggestion per item: update it rather than piling up duplicates
        pending.message, pending.as_change, pending.proposed_by = message, as_change, request.user
        pending.save()
        messages.success(request, "Your suggestion was updated. The Core Curators will review it.")
    else:
        Suggestion.objects.create(farm=request.farm, proposed_by=request.user, message=message, as_change=as_change,
                                  **{field: obj})
        messages.success(request, "Suggestion sent to the Core Curators. Thank you!")
    return redirect(request.farm.base_url + url.format(pk=obj.pk))
