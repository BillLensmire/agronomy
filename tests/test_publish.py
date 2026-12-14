"""Curators publish farm recipes/tank mixes/materials/crops to Core ("Promote to Core" and "Save to Core")."""
from decimal import Decimal

import pytest

from garden.models import Crop, Variety
from inputs.copying import copy_recipe
from inputs.models import Material, Recipe, RecipeComponent, TankMix, TankMixLine
from inputs.publishing import publish


@pytest.fixture
def farm_recipe(farm_b):
    """A recipe built on the curator's farm, using one Core and one farm-only material."""
    core_gly = Material.objects.create(farm=None, name="Glycine", role="ligand", molecular_weight=Decimal("75.07"))
    my_zn = Material.objects.create(farm=farm_b, name="Zinc sulfate (my bag)", role="mineral",
                                    molecular_weight=Decimal("179.47"), elements={"Zn": 36.4})
    r = Recipe.objects.create(farm=farm_b, name="Chelated Zinc stock", kind="stock", target_element="Zn")
    RecipeComponent.objects.create(recipe=r, material=my_zn, amount=Decimal("50"), unit="g", role="mineral")
    RecipeComponent.objects.create(recipe=r, material=core_gly, amount=Decimal("20"), unit="g", role="ligand")
    r.targets.create(label="MID", ppm=Decimal("30"), recommended=True)
    return r


def test_publish_new_recipe_publishes_farm_materials(farm_recipe, farm_b):
    core = publish(farm_recipe)
    assert core.farm_id is None and core.name == "Chelated Zinc stock"
    mats = {c.material.name: c.material for c in core.components.all()}
    assert all(m.farm_id is None for m in mats.values())               # every ingredient is Core
    assert Material.objects.filter(farm=None, name="Zinc sulfate (my bag)").count() == 1
    assert core.targets.count() == 1
    farm_recipe.refresh_from_db()
    assert farm_recipe.copied_from == core and farm_recipe.copied_version == core.version
    assert farm_recipe.components.get(role="mineral").material.farm == farm_b   # farm copy untouched


def test_update_core_original_bumps_version(farm_recipe, farm_a):
    core = publish(farm_recipe)
    a_copy = copy_recipe(core, farm_a)                                 # another farm uses it
    farm_recipe.components.filter(role="mineral").update(amount=Decimal("55"))
    farm_recipe.refresh_from_db()
    same = publish(farm_recipe, "update")
    assert same.pk == core.pk and same.version == 2
    assert same.components.get(role="mineral").amount == Decimal("55")
    a_copy.refresh_from_db()
    assert a_copy.core_updated_since_copy()                            # farm A is told
    farm_recipe.refresh_from_db()
    assert not farm_recipe.core_updated_since_copy()


def test_update_requires_core_original(farm_recipe):
    with pytest.raises(ValueError):
        publish(farm_recipe, "update")


def test_name_clash_gets_farm_suffix(farm_recipe):
    Recipe.objects.create(farm=None, name="Chelated Zinc stock")
    assert publish(farm_recipe).name == "Chelated Zinc stock (Farm B)"


def test_tank_mix_publishes_its_farm_recipe(farm_recipe, farm_b):
    tm = TankMix.objects.create(farm=farm_b, name="Zinc pass")
    TankMixLine.objects.create(tank_mix=tm, recipe=farm_recipe, target_ppm=Decimal("30"))
    core = publish(tm)
    line = core.lines.get()
    assert line.recipe.farm_id is None and line.recipe.name == "Chelated Zinc stock"


def test_variety_publishes_farm_crop(farm_b):
    crop = Crop.objects.create(farm=farm_b, name="Ground cherry")
    v = Variety.objects.create(farm=farm_b, crop=crop, name="Aunt Molly's")
    core = publish(v)
    assert core.crop.farm_id is None and core.crop.name == "Ground cherry"


def test_publish_view_curator_only(farm_recipe, login, users):
    url = f"/f/farm-b/publish/recipes/{farm_recipe.pk}/"
    assert login(users["b_owner"]).post(url).status_code == 403        # owner but not curator
    r = login(users["curator"]).post(url, {"mode": "new"})
    assert r.status_code == 302
    assert Recipe.objects.filter(farm=None, name="Chelated Zinc stock").exists()


def test_cannot_publish_other_farms_item(farm_recipe, login, users, farm_a):
    from accounts.models import Membership, Role
    Membership.objects.create(user=users["curator"], farm=farm_a, role=Role.OWNER)
    r = login(users["curator"]).post(f"/f/farm-a/publish/recipes/{farm_recipe.pk}/")
    assert r.status_code == 404


def test_save_to_core_checkbox_on_new_material(login, users, farm_b):
    c = login(users["curator"])
    data = {"name": "Kelp meal", "role": "fertility", "purity": "100", "organic_status": "allowed",
            "default_unit": "lb", "price_unit": "lb", "to_core": "1"}
    r = c.post("/f/farm-b/inputs/materials/new/", data)
    assert r.status_code == 302, r.content.decode()[:2000]
    assert Material.objects.filter(farm=None, name="Kelp meal").exists()
    assert not Material.objects.filter(farm=farm_b, name="Kelp meal").exists()


def test_to_core_ignored_for_non_curator(login, users, farm_a):
    c = login(users["manager"])
    c.post("/f/farm-a/inputs/materials/new/", {"name": "Kelp meal", "role": "fertility", "purity": "100",
                                               "organic_status": "allowed", "default_unit": "lb",
                                               "price_unit": "lb", "to_core": "1"})
    assert Material.objects.filter(farm=farm_a, name="Kelp meal").exists()
    assert not Material.objects.filter(farm=None).exists()


def test_save_to_core_new_recipe_form(login, users, farm_b):
    Material.objects.create(farm=None, name="Glycine", role="ligand")
    gly = Material.objects.get(name="Glycine")
    data = {"name": "Test Core stock", "kind": "general", "batch_volume": "1", "batch_unit": "gal",
            "stabilization_hours": "0", "ferment_days": "0", "default_area": "crops", "to_core": "1",
            "c-TOTAL_FORMS": "1", "c-INITIAL_FORMS": "0", "c-MIN_NUM_FORMS": "0", "c-MAX_NUM_FORMS": "1000",
            "c-0-material": gly.pk, "c-0-amount": "10", "c-0-unit": "g", "c-0-role": "ligand", "c-0-order": "0",
            "t-TOTAL_FORMS": "0", "t-INITIAL_FORMS": "0", "t-MIN_NUM_FORMS": "0", "t-MAX_NUM_FORMS": "1000"}
    r = login(users["curator"]).post("/f/farm-b/inputs/recipes/new/", data)
    assert r.status_code == 302, r.content.decode()[:3000]
    core = Recipe.objects.get(farm=None, name="Test Core stock")
    assert core.components.count() == 1
    assert not Recipe.objects.filter(farm=farm_b).exists()


def test_buttons_show_for_curator(farm_recipe, login, users):
    html = login(users["curator"]).get(f"/f/farm-b/inputs/recipes/{farm_recipe.pk}/").content.decode()
    assert "Publish to Core" in html
    html = login(users["b_owner"]).get(f"/f/farm-b/inputs/recipes/{farm_recipe.pk}/").content.decode()
    assert "Publish to Core" not in html
    html = login(users["curator"]).get("/f/farm-b/inputs/recipes/new/").content.decode()
    assert 'type="hidden" name="to_core"' in html                     # viewer here → Core only
    assert 'name="to_core"' not in login(users["b_owner"]).get("/f/farm-b/inputs/recipes/new/").content.decode()


def test_curator_who_manages_farm_gets_checkbox(login, users, farm_b):
    from accounts.models import Membership
    Membership.objects.filter(user=users["curator"], farm=farm_b).update(role="owner")
    html = login(users["curator"]).get("/f/farm-b/inputs/materials/new/").content.decode()
    assert 'type="checkbox" name="to_core"' in html
