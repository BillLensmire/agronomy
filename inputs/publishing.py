"""Publish farm content to the Core Library (curators only) — the reverse of "Copy to my farm".

Build and test a recipe/tank mix on your own farm, then publish it so every farm can use it:

* **new**    — create a new Core item from the farm item.
* **update** — the farm item is a copy of a Core item: overwrite that Core original with the farm version
               (its version number goes up, so other farms' copies show "Core updated since you copied it").

Anything the item depends on must be Core too, or other farms couldn't see it. A farm-only material in a recipe,
a farm recipe in a tank mix, a farm crop behind a variety… is resolved like this:
  - already Core → used as is;
  - a farm copy of a Core item → the Core original is used;
  - farm-only → published to Core as well (reported back to the curator).
After publishing, the farm item becomes a tracked copy of the Core item (copied_from / copied_version).
"""
from django.db import transaction

from garden.models import Crop, Variety

from .models import Applicator, DilutionTarget, Material, Recipe, RecipeComponent, Supplier, TankMix, TankMixLine

PUBLISHABLE = (Recipe, TankMix, Material, Supplier, Crop, Variety, Applicator)
SKIP = {"id", "farm", "created", "updated", "version", "copied_version", "copied_from", "import_batch"}


class Published(list):
    """Every Core row created or updated during one publish (first = the item asked for)."""


def core_original(obj):
    """The Core item this farm item was copied from, if any."""
    src = getattr(obj, "copied_from", None)
    return src if src is not None and src.farm_id is None else None


def core_equivalent(obj, done: Published):
    if obj is None or obj.farm_id is None:
        return obj
    if not isinstance(obj, PUBLISHABLE):
        return None  # e.g. a farm-private library item: don't leak it, just drop the link
    return core_original(obj) or publish(obj, "new", done)


def _unique_name(model, name, farm, exclude_pk=None):
    qs = model.objects.filter(farm__isnull=True, name=name)
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    if not qs.exists():
        return name
    alt = f"{name} ({farm.name})"[:model._meta.get_field("name").max_length]
    n = 2
    while model.objects.filter(farm__isnull=True, name=alt).exclude(pk=exclude_pk).exists():
        alt = f"{name} ({farm.name} {n})"[:model._meta.get_field("name").max_length]
        n += 1
    return alt


@transaction.atomic
def publish(obj, mode: str = "new", done: Published | None = None):
    """Publish a farm row to Core. Returns the Core row. `done` collects every Core row touched."""
    if obj.farm_id is None:
        raise ValueError("Already Core.")
    done = Published() if done is None else done
    target = core_original(obj) if mode == "update" else None
    if mode == "update" and target is None:
        raise ValueError("This item wasn't copied from Core, so there is no Core original to update.")
    farm = obj.farm
    created = target is None
    if created:
        target = type(obj)(farm=None)

    for f in obj._meta.concrete_fields:
        if f.name in SKIP:
            continue
        val = getattr(obj, f.name)
        if f.is_relation and val is not None and hasattr(val, "farm_id"):
            val = core_equivalent(val, done)
        setattr(target, f.name, val)
    if hasattr(target, "name"):
        target.name = _unique_name(type(obj), obj.name, farm, exclude_pk=target.pk)
    if not created:
        target.version += 1
    target.save()
    done.append(target)

    if isinstance(obj, Material):
        target.suppliers.set([s for s in (core_equivalent(x, done) for x in obj.suppliers.all()) if s])
    elif isinstance(obj, Recipe):
        target.components.all().delete()
        for c in obj.components.select_related("material"):
            RecipeComponent.objects.create(recipe=target, material=core_equivalent(c.material, done), amount=c.amount,
                                           unit=c.unit, role=c.role, note=c.note, order=c.order)
        target.targets.all().delete()
        for t in obj.targets.all():
            DilutionTarget.objects.create(recipe=target, label=t.label, ppm=t.ppm, recommended=t.recommended,
                                          note=t.note)
    elif isinstance(obj, TankMix):
        target.lines.all().delete()
        for ln in obj.lines.select_related("recipe", "material"):
            TankMixLine.objects.create(tank_mix=target, order=ln.order, note=ln.note,
                                       recipe=core_equivalent(ln.recipe, done), target_ppm=ln.target_ppm,
                                       material=core_equivalent(ln.material, done), rate_per_gal=ln.rate_per_gal,
                                       rate_percent=ln.rate_percent, rate_per_acre=ln.rate_per_acre,
                                       rate_unit=ln.rate_unit)

    # The farm item now tracks the Core item, like any copy.
    type(obj).objects.filter(pk=obj.pk).update(copied_from=target, copied_version=target.version)
    return target


@transaction.atomic
def move_to_core(obj):
    """"Save to Core" on a new form: the row was saved in the farm first (so its formsets/M2M exist);
    publish it and remove the farm draft. Returns (core row, other rows published along with it)."""
    done = Published()
    core = publish(obj, "new", done)
    obj.delete()
    return core, [x for x in done if x is not core]
