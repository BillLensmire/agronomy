"""Copy Core content into a farm so it can be tailored (recipes, materials, tank mixes, crops…)."""
from django.db import transaction

from garden.models import Crop, Variety

from .models import Applicator, Material, Recipe, Supplier, TankMix


def _clone(obj, farm, **changes):
    src_pk, src_version = obj.pk, obj.version
    m2m = {f.name: list(getattr(obj, f.name).all()) for f in obj._meta.many_to_many}
    obj = type(obj).objects.get(pk=src_pk)
    obj.pk = obj.id = None
    obj.farm = farm
    obj.copied_from_id = src_pk
    obj.copied_version = src_version
    obj.version = 1
    obj.import_batch = ""
    for k, v in changes.items():
        setattr(obj, k, v)
    obj.save()
    for name, vals in m2m.items():
        getattr(obj, name).set(vals)
    return obj


@transaction.atomic
def copy_recipe(recipe: Recipe, farm) -> Recipe:
    comps, targets = list(recipe.components.all()), list(recipe.targets.all())
    new = _clone(recipe, farm)
    for c in comps:
        c.pk = None
        c.recipe = new
        c.save()
    for t in targets:
        t.pk = None
        t.recipe = new
        t.save()
    return new


@transaction.atomic
def copy_tank_mix(tm: TankMix, farm) -> TankMix:
    lines = list(tm.lines.all())
    new = _clone(tm, farm)
    for ln in lines:
        ln.pk = None
        ln.tank_mix = new
        ln.save()
    return new


COPIERS = {
    "recipes": (Recipe, copy_recipe, "inputs/recipes/{pk}/"),
    "tank-mixes": (TankMix, copy_tank_mix, "inputs/tank-mixes/{pk}/"),
    "materials": (Material, _clone, "inputs/materials/{pk}/edit/"),
    "suppliers": (Supplier, _clone, "inputs/suppliers/{pk}/edit/"),
    "applicators": (Applicator, _clone, "inputs/applicators/{pk}/edit/"),
    "crops": (Crop, _clone, "garden/crops/{pk}/edit/"),
    "varieties": (Variety, _clone, "garden/varieties/{pk}/edit/"),
}
