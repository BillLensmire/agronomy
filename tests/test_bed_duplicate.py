"""Duplicate bed: copies settings, picks the next free name, opens the copy in the edit form."""
from decimal import Decimal

from garden.models import Bed, Block, Planting

F = "/f/farm-a/"


def test_duplicate_copies_settings_and_opens_edit(login, users, farm_a):
    blk = Block.objects.create(farm=farm_a, name="North")
    bed = Bed.objects.create(farm=farm_a, block=blk, name="A-01", length_ft=Decimal("75"), width_in=36,
                             perennial=True, notes="drip x2", sort=3, map_x=Decimal("10"), map_y=Decimal("5"))
    Bed.objects.create(farm=farm_a, name="A-02")  # taken, so the copy skips to A-03
    c = login(users["manager"])
    r = c.post(F + f"garden/beds/{bed.pk}/duplicate/")
    copy = Bed.objects.get(farm=farm_a, name="A-03")
    assert r.status_code == 302 and r["Location"] == F + f"garden/beds/{copy.pk}/edit/"
    assert (copy.block, copy.length_ft, copy.width_in, copy.perennial, copy.notes, copy.sort) == (
        blk, Decimal("75"), 36, True, "drip x2", 3)
    assert copy.map_x is None and not Planting.objects.filter(bed=copy).exists()
    page = c.get(r["Location"]).content.decode()
    assert 'value="A-03"' in page and "Duplicate bed" in page


def test_name_without_number_gets_copy_suffix(login, users, farm_a):
    bed = Bed.objects.create(farm=farm_a, name="Herb spiral")
    c = login(users["owner"])
    c.post(F + f"garden/beds/{bed.pk}/duplicate/")
    c.post(F + f"garden/beds/{bed.pk}/duplicate/")
    assert set(Bed.objects.filter(farm=farm_a).values_list("name", flat=True)) == {
        "Herb spiral", "Herb spiral copy", "Herb spiral copy 2"}


def test_helpers_and_other_farms_cannot_duplicate(login, users, farm_a):
    bed = Bed.objects.create(farm=farm_a, name="B-1")
    assert login(users["helper"]).post(F + f"garden/beds/{bed.pk}/duplicate/").status_code == 403
    assert login(users["b_owner"]).post(F + f"garden/beds/{bed.pk}/duplicate/").status_code == 404
    assert login(users["manager"]).get(F + f"garden/beds/{bed.pk}/duplicate/").status_code == 405
    assert Bed.objects.filter(farm=farm_a).count() == 1


def test_garden_overview_cards_have_duplicate_button_for_editors(login, users, farm_a):
    blk = Block.objects.create(farm=farm_a, name="North")
    bed = Bed.objects.create(farm=farm_a, block=blk, name="N-1")
    action = f'action="{F}garden/beds/{bed.pk}/duplicate/"'
    assert action in login(users["manager"]).get(F + "garden/").content.decode()
    assert action not in login(users["helper"]).get(F + "garden/").content.decode()


def test_beds_list_has_duplicate_button_for_editors(login, users, farm_a):
    bed = Bed.objects.create(farm=farm_a, name="L-1")
    action = f'action="{F}garden/beds/{bed.pk}/duplicate/"'
    assert action in login(users["manager"]).get(F + "garden/beds/").content.decode()
    assert action not in login(users["helper"]).get(F + "garden/beds/").content.decode()
