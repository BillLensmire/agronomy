"""Farms suggest recipes and tank mixes for Core; curators review and approve/reject."""
from decimal import Decimal

import pytest

from inputs.copying import copy_recipe
from inputs.models import Material, Recipe, RecipeComponent, TankMix, TankMixLine
from library.models import Suggestion


@pytest.fixture
def a_recipe(farm_a):
    zn = Material.objects.create(farm=farm_a, name="My zinc sulfate", role="mineral",
                                 molecular_weight=Decimal("179.47"), elements={"Zn": 36.4})
    r = Recipe.objects.create(farm=farm_a, name="Zinc stock", kind="stock", target_element="Zn")
    RecipeComponent.objects.create(recipe=r, material=zn, amount=Decimal("50"), unit="g", role="mineral")
    return r


def test_manager_suggests_new_recipe_and_curator_approves(a_recipe, login, users):
    c = login(users["manager"])
    r = c.post(f"/f/farm-a/suggest/recipes/{a_recipe.pk}/", {"message": "Brix up 2 points on kale"})
    assert r.status_code == 302
    s = Suggestion.objects.get(recipe=a_recipe)
    assert s.status == "pending" and not s.as_change and s.farm.slug == "farm-a"

    cur = login(users["curator"])
    page = cur.get("/core/suggestions/").content.decode()
    assert "Zinc stock" in page and "My zinc sulfate" in page and "Brix up 2 points" in page
    cur.post(f"/core/suggestions/{s.pk}/", {"action": "approve", "note": "Thanks!"})
    s.refresh_from_db()
    assert s.status == "approved" and s.review_note == "Thanks!"
    core = Recipe.objects.get(farm=None, name="Zinc stock")
    assert core.components.get().material.farm_id is None              # its farm material came along
    a_recipe.refresh_from_db()
    assert a_recipe.copied_from == core


def test_suggest_change_to_core_original(farm_a, login, users):
    core = Recipe.objects.create(farm=None, name="Calcium stock", kind="general", summary="old")
    mine = copy_recipe(core, farm_a)
    mine.summary = "improved"
    mine.save()
    login(users["manager"]).post(f"/f/farm-a/suggest/recipes/{mine.pk}/", {"as": "change"})
    s = Suggestion.objects.get(recipe=mine)
    assert s.as_change and s.core_target == core
    assert "Current Core" in login(users["curator"]).get("/core/suggestions/").content.decode()
    login(users["curator"]).post(f"/core/suggestions/{s.pk}/", {"action": "approve"})
    core.refresh_from_db()
    assert core.summary == "improved" and core.version == 2
    assert Recipe.objects.filter(farm=None).count() == 1


def test_resuggest_updates_pending_instead_of_duplicating(a_recipe, login, users):
    c = login(users["manager"])
    c.post(f"/f/farm-a/suggest/recipes/{a_recipe.pk}/", {"message": "first"})
    c.post(f"/f/farm-a/suggest/recipes/{a_recipe.pk}/", {"message": "second"})
    assert Suggestion.objects.filter(recipe=a_recipe).count() == 1
    assert Suggestion.objects.get(recipe=a_recipe).message == "second"


def test_reject_leaves_core_alone(a_recipe, login, users):
    login(users["manager"]).post(f"/f/farm-a/suggest/recipes/{a_recipe.pk}/")
    s = Suggestion.objects.get()
    login(users["curator"]).post(f"/core/suggestions/{s.pk}/", {"action": "reject", "note": "Needs a sap test"})
    s.refresh_from_db()
    assert s.status == "rejected"
    assert not Recipe.objects.filter(farm=None).exists()
    page = login(users["manager"]).get(f"/f/farm-a/inputs/recipes/{a_recipe.pk}/").content.decode()
    assert "Rejected" in page and "Needs a sap test" in page


def test_tank_mix_suggestion(farm_a, a_recipe, login, users):
    tm = TankMix.objects.create(farm=farm_a, name="Zinc pass")
    TankMixLine.objects.create(tank_mix=tm, recipe=a_recipe, target_ppm=Decimal("30"))
    login(users["manager"]).post(f"/f/farm-a/suggest/tank-mixes/{tm.pk}/")
    s = Suggestion.objects.get(tank_mix=tm)
    assert "Zinc pass" in login(users["curator"]).get("/core/suggestions/").content.decode()
    login(users["curator"]).post(f"/core/suggestions/{s.pk}/", {"action": "approve"})
    core = TankMix.objects.get(farm=None, name="Zinc pass")
    assert core.lines.get().recipe.farm_id is None


def test_permissions(a_recipe, farm_b, login, users):
    assert login(users["helper"]).post(f"/f/farm-a/suggest/recipes/{a_recipe.pk}/").status_code == 403
    assert login(users["b_owner"]).post(f"/f/farm-b/suggest/recipes/{a_recipe.pk}/").status_code == 404
    assert login(users["manager"]).post(f"/f/farm-a/suggest/recipes/{a_recipe.pk}/").status_code == 302
    s = Suggestion.objects.get()
    assert login(users["owner"]).post(f"/core/suggestions/{s.pk}/", {"action": "approve"}).status_code == 403
    assert login(users["owner"]).get("/core/suggestions/").status_code == 403


def test_suggest_panel_shown_to_managers_not_curators(a_recipe, login, users):
    assert "Suggest this recipe" in login(users["manager"]).get(f"/f/farm-a/inputs/recipes/{a_recipe.pk}/").content.decode()
    assert "Suggest this recipe" not in login(users["helper"]).get(f"/f/farm-a/inputs/recipes/{a_recipe.pk}/").content.decode()


def test_library_item_suggestion_still_works(farm_a, login, users):
    from library.capture import create_note
    from library.models import Item
    item = create_note(farm_a, users["manager"], title="Our cover crop trial", notes="rye + vetch did well")
    login(users["manager"]).post(f"/f/farm-a/library/item/{item.pk}/suggest/", {"message": "useful"})
    s = Suggestion.objects.get(item=item)
    assert "Our cover crop trial" in login(users["curator"]).get("/core/suggestions/").content.decode()
    login(users["curator"]).post(f"/core/suggestions/{s.pk}/", {"action": "approve"})
    assert Item.objects.filter(farm=None, title="Our cover crop trial").exists()
