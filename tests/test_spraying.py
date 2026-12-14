"""Spray programs: coverage, tank math, the season on the planner, recording (stock draw), purchases on order,
spray needs, applicators in Core."""
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command
from django.utils import timezone

from garden.models import Bed, Block, Crop, Planting
from inputs import spraying
from inputs.models import (Applicator, Application, InventoryItem, Material, Purchase, PurchaseLine, Recipe,
                           RecipeBatch, SprayEvent, SprayProgram, TankMix, TankMixLine)
from planner.models import Task
from planner.services import save_task, set_completed

D = Decimal
JUNE1 = date(2026, 6, 1)


@pytest.fixture
def setup(farm_a):
    farm_a.first_frost = date(2000, 10, 1)
    farm_a.save()
    block = Block.objects.create(farm=farm_a, name="North")
    b1 = Bed.objects.create(farm=farm_a, name="A-01", length_ft=D("100"), width_in=30, block=block)
    b2 = Bed.objects.create(farm=farm_a, name="A-02", length_ft=D("50"), width_in=30, block=block)
    b3 = Bed.objects.create(farm=farm_a, name="B-01", length_ft=D("100"), width_in=36)
    Bed.objects.create(farm=farm_a, name="B-02", length_ft=D("100"), width_in=36)   # not targeted
    tomato = Crop.objects.create(farm=None, name="Tomato")
    Planting.objects.create(farm=farm_a, bed=b3, crop=tomato, year=2026, bed_feet=D("60"),
                            status=Planting.Status.GROWING)
    kelp = Material.objects.create(farm=farm_a, name="Kelp", default_unit="ml", price=D("38"), price_unit="gal")
    humic = Material.objects.create(farm=farm_a, name="Humic", default_unit="g", price=D("10"), price_unit="lb")
    tm = TankMix.objects.create(farm=farm_a, name="Kelp foliar")
    TankMixLine.objects.create(tank_mix=tm, order=1, material=kelp, rate_per_gal=D("10"))           # 10 mL/gal
    TankMixLine.objects.create(tank_mix=tm, order=2, material=humic, rate_per_acre=D("2"), rate_unit="lb")
    ap = Applicator.objects.create(farm=farm_a, name="Backpack", tank_gal=D("4"), gal_per_100ft=D("1.5"))
    prog = SprayProgram.objects.create(farm=farm_a, name="Weekly kelp", tank_mix=tm, applicator=ap,
                                       start_date=JUNE1, repeat="weekly", until_first_frost=True)
    prog.blocks.set([block])
    prog.crops.set([tomato])
    return dict(farm=farm_a, block=block, beds=(b1, b2, b3), tomato=tomato, kelp=kelp, humic=humic, tm=tm, ap=ap,
                prog=prog)


def test_coverage_from_blocks_and_crop_plantings(setup):
    cov = spraying.coverage(setup["prog"], JUNE1)
    assert [b.name for b in cov.bed_objs] == ["A-01", "A-02", "B-01"]
    assert cov.bed_ft == 210                                 # 100 + 50 + the tomato planting's 60 ft
    assert cov.sqft == pytest.approx(100 * 2.5 + 50 * 2.5 + 60 * 3)
    # the crop only counts in the planting's year
    assert [b.name for b in spraying.coverage(setup["prog"], date(2027, 6, 1)).bed_objs] == ["A-01", "A-02"]


def test_plan_per_gallon_and_per_acre_lines(setup):
    p = spraying.plan(setup["prog"], JUNE1)
    assert p.gallons == pytest.approx(3.15)                  # 210 bed-ft × 1.5 gal/100 ft
    assert (p.full_tanks, p.partial_gal) == (0, pytest.approx(3.15))
    kelp, humic = p.lines
    assert kelp.total == pytest.approx(31.5)                 # 10 mL × 3.15 gal
    assert humic.total == pytest.approx(2 * 453.592 * 555 / 43560)   # 2 lb/acre on 555 sq ft
    assert humic.unit_kind == "mass" and humic.rate == "2 lb/acre"
    assert kelp.cost == pytest.approx(31.5 * 38 / 3785.4)


def test_plan_tanks_split_full_and_partial(setup):
    prog = setup["prog"]
    prog.water_mode, prog.fixed_gal = SprayProgram.Water.FIXED, D("10")
    prog.save()
    p = spraying.plan(prog, JUNE1)
    assert (p.full_tanks, p.partial_gal) == (2, pytest.approx(2))
    kelp = p.lines[0]
    assert (kelp.per_tank, kelp.partial) == (pytest.approx(40), pytest.approx(20))
    assert "2 full tanks + 1 partial" in p.tanks_text


def test_tank_mix_without_area_flags_per_acre_line(setup):
    rows, _ = setup["tm"].calculate(setup["farm"], 3785.4)
    assert rows[1]["needs_area"] and rows[1]["amount"] == 0


def _tasks(farm):
    return Task.objects.filter(farm=farm, source_type=ContentType.objects.get_for_model(SprayEvent))


def test_season_materializes_onto_the_planner(setup):
    spraying.materialize(setup["prog"])
    evs = list(setup["prog"].events.all())
    assert evs[0].date == JUNE1 and evs[-1].date == date(2026, 9, 28)   # weekly, stops before first frost Oct 1
    assert len(evs) == 18
    tasks = _tasks(setup["farm"])
    assert tasks.count() == 18 and tasks.filter(area="crops").count() == 18
    assert tasks.first().title.startswith("Spray: Kelp foliar → North, Tomato")
    # re-running doesn't duplicate; shortening the season removes planned sprays and their reminders
    spraying.materialize(setup["prog"])
    assert setup["prog"].events.count() == 18
    setup["prog"].until = date(2026, 6, 30)
    setup["prog"].save()
    spraying.materialize(setup["prog"])
    assert setup["prog"].events.count() == 5 and _tasks(setup["farm"]).count() == 5


def test_tick_records_application_and_draws_stock_untick_reverses(setup, users):
    farm = setup["farm"]
    InventoryItem.objects.create(farm=farm, material=setup["kelp"], on_hand=D("1"), unit="gal")
    spraying.materialize(setup["prog"])
    ev = setup["prog"].events.first()
    task = spraying.event_task(ev)
    set_completed(task, True, users["helper"])                       # the reminder-list tick
    ev.refresh_from_db()
    assert ev.status == "done" and ev.application is not None
    app = ev.application
    assert app.lines.count() == 2 and app.applicator == setup["ap"] and app.applied_by == users["helper"]
    assert set(app.beds.values_list("name", flat=True)) == {"A-01", "A-02", "B-01"}
    assert app.cost > 0 and app.spray_volume_gal == D("3.15")
    inv = InventoryItem.objects.get(material=setup["kelp"])
    assert inv.on_hand == pytest.approx(D("1") - D("31.5") / D("3785.4"), abs=D("0.001"))
    set_completed(task, False)                                       # untick
    ev.refresh_from_db()
    inv.refresh_from_db()
    assert ev.status == "planned" and ev.application is None
    assert not Application.objects.filter(pk=app.pk).exists()
    assert inv.on_hand == D("1")


def test_record_with_actuals_and_skip(setup, users):
    spraying.materialize(setup["prog"])
    ev1, ev2 = setup["prog"].events.all()[:2]
    app = spraying.record(ev1, users["helper"], actuals={0: 50, 1: 0})   # used 50 mL kelp, no humic
    assert [(ln.material.name, ln.quantity) for ln in app.lines.all()] == [("Kelp", D("50.000"))]
    assert spraying.event_task(ev1).completed
    spraying.skip(ev2, users["helper"], "rain")
    ev2.refresh_from_db()
    assert ev2.status == "skipped" and ev2.application is None and spraying.event_task(ev2).completed
    spraying.reopen(ev2)
    ev2.refresh_from_db()
    assert ev2.status == "planned" and not spraying.event_task(ev2).completed


def test_dragging_the_reminder_moves_the_spray(setup):
    spraying.materialize(setup["prog"])
    ev = setup["prog"].events.first()
    task = spraying.event_task(ev)
    task.due_date = date(2026, 6, 3)
    save_task(task)
    ev.refresh_from_db()
    assert ev.date == date(2026, 6, 3)


def test_ordered_purchase_adds_stock_only_when_received(setup):
    farm, kelp = setup["farm"], setup["kelp"]
    p = Purchase.objects.create(farm=farm, status=Purchase.Status.ORDERED)
    PurchaseLine.objects.create(purchase=p, material=kelp, quantity=D("2"), unit="gal", total_cost=D("76"))
    assert not InventoryItem.objects.filter(material=kelp).exists() or \
        InventoryItem.objects.get(material=kelp).on_hand == 0
    # an order's price doesn't count as a purchase price yet
    assert kelp.price_per_base(farm) == D("38") / D("3785.4")
    p.status = Purchase.Status.RECEIVED
    p.save()
    assert InventoryItem.objects.get(material=kelp).on_hand == D("2")
    p.save()                                                         # saving again doesn't add twice
    assert InventoryItem.objects.get(material=kelp).on_hand == D("2")
    p.status = Purchase.Status.ORDERED
    p.save()
    assert InventoryItem.objects.get(material=kelp).on_hand == D("0")


def test_needs_counts_inventory_and_orders_then_creates_orders(setup):
    from inputs.models import Supplier
    farm, kelp = setup["farm"], setup["kelp"]
    sup = Supplier.objects.create(farm=farm, name="Ag Supply")
    kelp.suppliers.add(sup)
    spraying.materialize(setup["prog"])
    grouped, stocks, n = spraying.needs(farm, JUNE1, date(2026, 6, 30))
    assert n == 5
    rows = {r.material.name: r for _, rs in grouped for r in rs}
    assert rows["Kelp"].needed == pytest.approx(D("157.5"), abs=D("0.01"))   # 5 × 31.5 mL
    assert rows["Kelp"].supplier == sup and rows["Humic"].supplier is None
    InventoryItem.objects.create(farm=farm, material=kelp, on_hand=D("100"), unit="ml")
    grouped, _, _ = spraying.needs(farm, JUNE1, date(2026, 6, 30))
    kelp_row = next(r for _, rs in grouped for r in rs if r.material == kelp)
    assert kelp_row.short == pytest.approx(D("57.5"), abs=D("0.01"))
    orders = spraying.create_orders(farm, grouped)
    assert {o.supplier for o in orders} == {sup, None}
    assert all(o.status == "ordered" for o in orders)
    assert InventoryItem.objects.get(material=kelp).on_hand == D("100")     # nothing received yet
    grouped, _, _ = spraying.needs(farm, JUNE1, date(2026, 6, 30))
    assert all(r.short == 0 for _, rs in grouped for r in rs)               # now covered by the orders


@pytest.fixture
def seeded(db, tmp_path):
    call_command("seed_core", "--no-embed", "--pdf", str(tmp_path / "none.pdf"))


def test_stock_lines_draw_from_a_batch_and_expand_in_needs(seeded, setup):
    farm = setup["farm"]
    ca = Recipe.objects.get(name="Complexed Calcium stock (Ca acetate + glycine)")
    TankMixLine.objects.create(tank_mix=setup["tm"], order=0, recipe=ca, target_ppm=D("100"))
    spraying.materialize(setup["prog"])
    ev = setup["prog"].events.first()
    p = spraying.plan(setup["prog"], ev.date)
    stock = next(ln for ln in p.lines if ln.kind == "stock")
    assert stock.total == pytest.approx(100 / 13208.6 * 3.15 * 3785.4, rel=0.01)
    # no batch yet → needs says how many batches to make and their ingredients
    grouped, stocks, _ = spraying.needs(farm, JUNE1, JUNE1)
    assert stocks[0].recipe == ca and stocks[0].short_ml == pytest.approx(stock.total)
    ingredient_names = {r.material.name for _, rs in grouped for r in rs if r.for_stock}
    assert len(ingredient_names) == 2
    batch = RecipeBatch.objects.create(farm=farm, recipe=ca, volume=D("1"), unit="gal",
                                       made_on=timezone.now() - timedelta(days=3))
    batch.ready_at = None
    batch.save()
    app = spraying.record(ev)
    line = app.lines.get(recipe=ca)
    assert line.batch == batch
    batch.refresh_from_db()
    assert batch.remaining_ml == pytest.approx(D("3785.4") - line.quantity, abs=D("0.1"))


def test_applicator_core_copy_and_calibration(login, users, farm_a):
    core = Applicator.objects.create(farm=None, name="4 gal backpack", tank_gal=D("4"), gal_per_100ft=D("1"))
    c = login(users["manager"])
    assert c.get("/f/farm-a/inputs/applicators/").status_code == 200
    r = c.post(f"/f/farm-a/copy/applicators/{core.pk}/")
    assert r.status_code == 302
    mine = Applicator.objects.get(farm=farm_a, copied_from=core)
    assert mine.name == core.name
    # 40 s to walk 100 ft; 16 fl oz caught in 20 s → 0.8 oz/s × 40 s = 32 oz = 0.25 gal
    assert Applicator.calibrate(40, 16, 20) == D("0.25")
    assert Applicator.calibrate(0, 16, 20) is None
    # helpers can't edit Core applicators
    assert login(users["helper"]).post(f"/f/farm-a/inputs/applicators/{core.pk}/edit/", {}).status_code == 403


def test_other_farm_cannot_see_programs_or_sprays(setup, login, users):
    spraying.materialize(setup["prog"])
    ev = setup["prog"].events.first()
    c = login(users["b_owner"])
    for url in (f"/f/farm-b/inputs/spray-programs/{setup['prog'].pk}/", f"/f/farm-b/inputs/sprays/{ev.pk}/",
                f"/f/farm-b/inputs/spray-programs/{setup['prog'].pk}/edit/"):
        assert c.get(url).status_code == 404
    assert c.post(f"/f/farm-b/inputs/sprays/{ev.pk}/record/").status_code == 404


def test_pages_and_full_flow_through_views(setup, login, users):
    farm, base = setup["farm"], "/f/farm-a/inputs/"
    InventoryItem.objects.create(farm=farm, material=setup["kelp"], on_hand=D("500"), unit="ml")
    m = login(users["manager"])
    assert m.get(f"{base}spray-programs/new/?tank_mix={setup['tm'].pk}").status_code == 200
    r = m.post(f"{base}spray-programs/new/", {
        "name": "Bed B kelp", "tank_mix": setup["tm"].pk, "method": "foliar", "applicator": setup["ap"].pk,
        "beds": [setup["beds"][2].pk], "water_mode": "per_100ft", "gal_per_100ft": "2",
        "start_date": "2026-06-02", "repeat": "bi_weekly", "until": "2026-07-31", "active": "on"})
    assert r.status_code == 302, r.content.decode()[:2000]
    prog = SprayProgram.objects.get(name="Bed B kelp")
    assert prog.events.count() == 5                       # Jun 2, 16, 30, Jul 14, 28
    ev = prog.events.first()
    for url in (f"{base}spray-programs/", f"{base}spray-programs/{prog.pk}/", f"{base}spray-programs/{prog.pk}/edit/",
                f"{base}sprays/{ev.pk}/", f"{base}sprays/{ev.pk}/record/", f"{base}spray-needs/",
                f"{base}spray-needs/?start=2026-06-01&end=2026-07-31", f"{base}applicators/", f"{base}applicators/new/",
                f"{base}purchases/", f"{base}", f"{base}tank-mixes/{setup['tm'].pk}/?beds={setup['beds'][0].pk}&rate=1"):
        assert m.get(url).status_code == 200, url
    # the spray is on the reminder list and the calendar
    assert "Spray: Kelp foliar → B-01" in m.get("/f/farm-a/reminders/").content.decode()
    assert "Kelp foliar" in m.get("/f/farm-a/planner/calendar/?view=month&date=2026-06-01").content.decode()
    # a helper records it with an edited amount: 20 mL kelp, no humic
    h = login(users["helper"])
    r = h.post(f"{base}sprays/{ev.pk}/record/", {"date": "2026-06-02", "gallons": "2", "weather": "calm",
                                                 "notes": "", "line_0": "20", "line_1": "0"})
    assert r.status_code == 302
    ev.refresh_from_db()
    assert ev.status == "done" and ev.application.lines.get().quantity == D("20")
    assert InventoryItem.objects.get(material=setup["kelp"]).on_hand == D("480")
    assert spraying.event_task(ev).completed
    # needs → orders → receive
    m = login(users["manager"])
    r = m.post(f"{base}spray-needs/?start=2026-06-01&end=2026-07-31")
    assert r.status_code == 302
    order = Purchase.objects.get(farm=farm, status="ordered", lines__material=setup["humic"])
    assert m.post(f"{base}purchases/{order.pk}/receive/").status_code == 302
    order.refresh_from_db()
    assert order.status == "received" and InventoryItem.objects.get(material=setup["humic"]).on_hand > 0
    # viewers can look but not plan; helpers can't create programs
    assert login(users["viewer"]).get(f"{base}sprays/{ev.pk}/").status_code == 200
    assert login(users["viewer"]).post(f"{base}sprays/{ev.pk}/skip/").status_code == 403
    assert login(users["helper"]).get(f"{base}spray-programs/new/").status_code == 403


def test_seed_loads_core_applicators(seeded):
    assert Applicator.objects.core().count() == 7
    bp = Applicator.objects.get(farm=None, name="Backpack sprayer, 4 gal")
    assert bp.tank_gal == D("4") and bp.gal_per_100ft == D("0.35") and bp.import_batch


def test_tank_mix_in_use_cannot_be_deleted(setup, login, users):
    r = login(users["manager"]).post(f"/f/farm-a/inputs/tank-mixes/{setup['tm'].pk}/delete/")
    assert r.status_code == 302 and TankMix.objects.filter(pk=setup["tm"].pk).exists()
