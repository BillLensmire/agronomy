"""Core recipes → farm copies, batches, purchases and cost per application, batch delete."""
from decimal import Decimal

import pytest
from django.core.management import call_command

from core.management.commands.delete_batch import delete_batch
from garden.models import Bed, Crop
from inputs.models import (Application, InventoryItem, Material, Purchase, PurchaseLine, Recipe, RecipeBatch,
                           TankMix)
from library.models import Item

CA = "Complexed Calcium stock (Ca acetate + glycine)"


@pytest.fixture
def seeded(db, tmp_path):
    call_command("seed_core", "--no-embed", "--pdf", str(tmp_path / "none.pdf"))


def test_seed_loads_core_content(seeded):
    assert Recipe.objects.core().filter(kind="stock").count() == 5
    assert Material.objects.core().count() >= 40
    assert Crop.objects.core().filter(name="Garlic").exists()
    assert TankMix.objects.core().count() == 2
    assert Item.objects.core().filter(shelf="teachers").count() >= 10
    # Prices back-calculated from the PDF reproduce its batch-cost total ($72.48).
    total = sum(r.batch_cost() for r in Recipe.objects.core().filter(kind="stock"))
    assert total == pytest.approx(Decimal("72.48"), abs=Decimal("0.02"))


def test_seed_is_idempotent(seeded):
    n = Recipe.objects.count()
    call_command("seed_core", "--no-embed", "--pdf", "/nonexistent.pdf")
    assert Recipe.objects.count() == n
    assert Recipe.objects.get(name=CA).components.count() == 2


def test_seeded_calcium_recipe_audits_ok(seeded):
    r = Recipe.objects.get(name=CA)
    a = r.analyze()
    assert a.stock_ppm == pytest.approx(13208.6, rel=0.001)


def test_copy_recipe_is_independent(seeded, login, users, farm_a, farm_b):
    core = Recipe.objects.get(name=CA)
    c = login(users["manager"])
    r = c.post(f"/f/farm-a/copy/recipes/{core.pk}/")
    assert r.status_code == 302
    copy = Recipe.objects.get(farm=farm_a, copied_from=core)
    assert copy.components.count() == 2 and copy.targets.count() == 3
    comp = copy.components.first()
    comp.amount = Decimal("1")
    comp.save()
    assert core.components.get(material=comp.material).amount != Decimal("1")
    assert not Recipe.objects.filter(farm=farm_b).exists()
    # Core version bump shows "updated since copy"
    core.version += 1
    core.save()
    copy.refresh_from_db()
    assert copy.core_updated_since_copy()


def test_helper_cannot_copy_or_edit_core_recipe(seeded, login, users):
    core = Recipe.objects.get(name=CA)
    c = login(users["helper"])
    assert c.post(f"/f/farm-a/copy/recipes/{core.pk}/").status_code == 403
    assert c.post(f"/f/farm-a/inputs/recipes/{core.pk}/delete/").status_code == 403
    assert login(users["owner"]).post(f"/f/farm-a/inputs/recipes/{core.pk}/delete/").status_code == 403
    assert Recipe.objects.filter(pk=core.pk).exists()
    c = login(users["helper"])
    assert c.get("/f/farm-a/inputs/recipes/new/").status_code == 403
    assert c.get("/f/farm-a/inputs/tank-mixes/new/").status_code == 403
    assert login(users["manager"]).get("/f/farm-a/inputs/recipes/new/").status_code == 200


def test_batch_from_core_recipe_and_application_cost(seeded, farm_a):
    core = Recipe.objects.get(name=CA)
    batch = RecipeBatch.objects.create(farm=farm_a, recipe=core, volume=Decimal("1"), unit="gal")
    assert batch.cost == Decimal("8.66")
    assert batch.ready_at is not None  # 24 h stabilisation
    bed1 = Bed.objects.create(farm=farm_a, name="A-01", length_ft=Decimal("50"))
    bed2 = Bed.objects.create(farm=farm_a, name="A-02", length_ft=Decimal("50"))
    # 325 ppm in 2 gal ≈ 186 mL of stock
    app = Application.objects.create(farm=farm_a, batch=batch, quantity=Decimal("186"), unit="ml",
                                     spray_volume_gal=Decimal("2"))
    app.beds.set([bed1, bed2])
    assert app.cost == (Decimal("8.66") / Decimal("3785.4") * 186).quantize(Decimal("0.01"))
    assert app.cost_per_100ft() == app.cost
    batch.refresh_from_db()
    assert batch.remaining_ml == Decimal("3785.4") - 186
    app.delete()
    batch.refresh_from_db()
    assert batch.remaining_ml == Decimal("3785.4")


def test_purchase_price_overrides_catalog_price(seeded, farm_a, farm_b):
    gly = Material.objects.get(farm=None, name="Glycine")
    p = Purchase.objects.create(farm=farm_a)
    PurchaseLine.objects.create(purchase=p, material=gly, quantity=Decimal("1"), unit="kg", total_cost=Decimal("10"))
    assert gly.price_per_base(farm_a) == Decimal("0.01")
    assert gly.price_per_base(farm_b) == Decimal("27.98") / 1000
    inv = InventoryItem.objects.get(farm=farm_a, material=gly)
    assert inv.on_hand > 0


def test_delete_batch_removes_seed_but_keeps_used_rows(seeded, farm_a):
    core = Recipe.objects.get(name=CA)
    RecipeBatch.objects.create(farm=farm_a, recipe=core, volume=Decimal("1"), unit="gal")
    deleted, blocked = delete_batch("seed-2026-12")
    assert not Item.objects.filter(import_batch="seed-2026-12").exists()
    assert not Crop.objects.filter(import_batch="seed-2026-12").exists()
    assert Recipe.objects.filter(pk=core.pk).exists()          # used by a farm batch → kept
    assert any(CA in b for b in blocked)
