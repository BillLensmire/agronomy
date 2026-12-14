"""Every page renders (no template/view errors) for each role, with Core seed data and some farm records."""
from datetime import date
from decimal import Decimal

import pytest
from django.core.management import call_command

from garden.models import Bed, Block, BrixReading, Crop, Harvest, LabTest, Observation, Planting
from inputs.models import Application, Material, Purchase, PurchaseLine, Recipe, RecipeBatch, TankMix
from library.capture import create_note
from library.models import Item
from planner.models import Task

GARDEN = ["blocks", "beds", "crops", "varieties", "plantings", "observations", "brix", "lab-tests", "field-tests",
          "harvests"]
INPUTS = ["suppliers", "materials", "batches", "applications", "inventory"]


@pytest.fixture
def world(db, tmp_path, farm_a, users):
    call_command("seed_core", "--no-embed", "--pdf", str(tmp_path / "none.pdf"))
    block = Block.objects.create(farm=farm_a, name="North")
    bed = Bed.objects.create(farm=farm_a, block=block, name="N-01", length_ft=Decimal("60"))
    crop = Crop.objects.get(farm=None, name="Tomato")
    p = Planting.objects.create(farm=farm_a, bed=bed, crop=crop, year=2027, transplant_date=date(2027, 5, 20))
    Observation.objects.create(farm=farm_a, bed=bed, planting=p, date=date(2027, 6, 1), pyramid_level=2, notes="aphids")
    BrixReading.objects.create(farm=farm_a, bed=bed, date=date(2027, 6, 1), brix=Decimal("9.5"))
    lab = LabTest.objects.create(farm=farm_a, sample_date=date(2027, 5, 1), values={"Ca": 1200})
    Harvest.objects.create(farm=farm_a, bed=bed, planting=p, date=date(2027, 7, 15), quantity=Decimal("20"))
    ca = Recipe.objects.get(name__startswith="Complexed Calcium")
    batch = RecipeBatch.objects.create(farm=farm_a, recipe=ca, volume=Decimal("1"))
    app = Application.objects.create(farm=farm_a, batch=batch, quantity=Decimal("100"), justified_by=lab)
    app.beds.set([bed])
    pur = Purchase.objects.create(farm=farm_a)
    PurchaseLine.objects.create(purchase=pur, material=Material.objects.get(name="Glycine"), quantity=1, unit="kg",
                                total_cost=Decimal("25"))
    Task.objects.create(farm=farm_a, owner=users["owner"], title="Spray Ca", due_date=date(2027, 6, 2), repeat="weekly")
    note = create_note(farm_a, users["owner"], title="My compost log", notes="**turned**", tags=["compost"])
    return dict(bed=bed, crop=crop, planting=p, ca=ca, batch=batch, app=app, pur=pur, note=note,
                ferment=Recipe.objects.get(name__startswith="FPJ"), tm=TankMix.objects.first(),
                core_item=Item.objects.filter(farm=None).first())


def urls(w):
    f = "/f/farm-a/"
    out = ["/", "/accounts/profile/", "/help/", "/capture/bookmarklet/", f, f + "reminders/", f + "reminders/new/",
           f + "reminders/?done=1&area=crops", f + "library/", f + "library/?q=brix", f + "library/?shelf=teachers",
           f + f"library/?item={w['note'].pk}", f + f"library/?item={w['core_item'].pk}", f + "garden/",
           f + "garden/log/", f + "garden/crops/calendar/", f + f"garden/beds/{w['bed'].pk}/", f + "garden/beds/bulk/",
           f + "inputs/", f + "inputs/recipes/", f + "inputs/recipes/new/", f + f"inputs/recipes/{w['ca'].pk}/",
           f + f"inputs/recipes/{w['ca'].pk}/?volume=5&unit=gal", f + f"inputs/recipes/{w['ferment'].pk}/",
           f + f"inputs/batches/{w['batch'].pk}/", f + "inputs/tank-mixes/", f + "inputs/tank-mixes/new/",
           f + f"inputs/tank-mixes/{w['tm'].pk}/", f + f"inputs/tank-mixes/{w['tm'].pk}/?beds={w['bed'].pk}",
           f + "inputs/purchases/", f + "inputs/purchases/new/", f + f"inputs/purchases/{w['pur'].pk}/edit/",
           f + "settings/", f + "members/", f + f"garden/plantings/new/?crop={w['crop'].pk}&bed={w['bed'].pk}"]
    for s in GARDEN:
        out += [f + f"garden/{s}/", f + f"garden/{s}/new/"]
    for s in INPUTS:
        out += [f + f"inputs/{s}/", f + f"inputs/{s}/new/"]
    out += [f + f"garden/plantings/{w['planting'].pk}/edit/", f + f"inputs/applications/{w['app'].pk}/edit/",
            f + f"garden/crops/{w['crop'].pk}/edit/"]
    return out


@pytest.mark.parametrize("role", ["owner", "helper", "viewer"])
def test_pages_render(world, login, users, role):
    c = login(users[role])
    bad = []
    for u in urls(world):
        r = c.get(u)
        if r.status_code >= 500 or (role == "owner" and r.status_code not in (200, 302)):
            bad.append((u, r.status_code))
    assert not bad


def test_curator_pages(world, login, users):
    c = login(users["curator"])
    assert c.get("/core/suggestions/").status_code == 200
    assert c.get(f"/f/farm-b/inputs/recipes/{world['ca'].pk}/edit/").status_code == 200
