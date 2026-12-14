"""Annual vs perennial crops: life cycle, expected life, calendar harvest windows, multi-year plantings."""
from datetime import date

import pytest
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError

from core import monthday
from garden.models import Bed, Crop, Planting, Variety
from planner.models import Task
from planner.services import sync_perennial_harvests

P = Crop.LifeCycle.PERENNIAL


@pytest.mark.parametrize("text,value", [("Jun 10", 610), ("june 10", 610), ("6/10", 610), ("06-10", 610),
                                        ("Feb 29", 229), ("", None), (None, None)])
def test_monthday_parse(text, value):
    assert monthday.parse(text) == value


@pytest.mark.parametrize("text", ["Jun 31", "13/1", "Smarch 3", "10"])
def test_monthday_parse_rejects(text):
    with pytest.raises(ValueError):
        monthday.parse(text)


def test_monthday_helpers():
    assert monthday.fmt(610) == "Jun 10"
    assert monthday.fmt_range(605, 705) == "Jun 5 – Jul 5"
    assert monthday.on(229, 2027) == date(2027, 2, 28)
    assert monthday.on(229, 2028) == date(2028, 2, 29)


def _strawberry(farm=None, **kw):
    d = dict(name="Strawberry", life_cycle=P, life_years=4, years_to_first_harvest=1,
             harvest_start=605, harvest_end=705)
    d.update(kw)
    return Crop.objects.create(farm=farm, **d)


@pytest.mark.django_db
def test_crop_clean_drops_fields_that_do_not_apply():
    c = Crop(name="Asparagus", life_cycle=P, life_years=15, days_to_maturity=90, succession_days=14,
             last_sow_wk_before_fall_frost=4, harvest_start=501, harvest_end=615)
    c.full_clean()
    assert (c.days_to_maturity, c.succession_days, c.last_sow_wk_before_fall_frost) == (None, None, None)
    assert c.life_years == 15 and c.harvest_label() == "May 1 – Jun 15"

    a = Crop(name="Lettuce", life_cycle=Crop.LifeCycle.ANNUAL, life_years=3, harvest_start=601, harvest_end=630,
             succession_days=14)
    a.full_clean()
    assert (a.life_years, a.harvest_start, a.succession_days) == (None, None, 14)
    assert a.life_label() == "Annual" and c.life_label() == "Perennial · 15 yr"


@pytest.mark.django_db
@pytest.mark.parametrize("windows,field", [
    (dict(harvest_start=605), "harvest_end"),
    (dict(harvest_start=705, harvest_end=605), "harvest_end"),
    (dict(harvest2_start=801, harvest2_end=901), "harvest_start"),
    (dict(harvest_start=605, harvest_end=815, harvest2_start=801, harvest2_end=1001), "harvest2_start"),
])
def test_harvest_window_validation(windows, field):
    with pytest.raises(ValidationError) as e:
        Crop(name="X", life_cycle=P, **windows).full_clean()
    assert field in e.value.message_dict


@pytest.mark.django_db
def test_variety_overrides_life_and_windows():
    crop = _strawberry()
    plain = Variety.objects.create(crop=crop, name="Jewel")
    ever = Variety.objects.create(crop=crop, name="Albion", life_years=3, harvest_start=601, harvest_end=715,
                                  harvest2_start=820, harvest2_end=1005)
    assert plain.harvest_windows() == [(605, 705)] and plain.effective_life_years() == 4
    assert ever.harvest_label() == "Jun 1 – Jul 15 · Aug 20 – Oct 5" and ever.effective_life_years() == 3

    tomato = Crop.objects.create(name="Tomato", days_to_maturity=70)
    v = Variety(crop=tomato, name="Sungold", days_to_maturity=60, life_years=5, harvest_start=701, harvest_end=801)
    v.full_clean()
    assert (v.days_to_maturity, v.life_years, v.harvest_start) == (60, None, None)
    pv = Variety(crop=crop, name="Honeoye", days_to_maturity=60)
    pv.full_clean()
    assert pv.days_to_maturity is None


@pytest.mark.django_db
def test_planting_spans_years(farm_a):
    crop = _strawberry()
    bed = Bed.objects.create(farm=farm_a, name="S-01")
    p = Planting.objects.create(farm=farm_a, bed=bed, crop=crop, year=2026, make_reminders=False)
    assert (p.first_harvest_year, p.last_year) == (2027, 2029)
    assert p.harvest_dates(2026) == [] and p.harvest_dates(2030) == []
    assert p.harvest_dates(2028) == [(date(2028, 6, 5), date(2028, 7, 5))]
    albion = Variety.objects.create(crop=crop, name="Albion", life_years=6)
    p.variety = albion
    assert p.last_year == 2031
    # Still current in later years until it is marked finished.
    ids = set(Planting.objects.filter(Planting.in_year(2028)).values_list("pk", flat=True))
    assert p.pk in ids
    annual = Planting.objects.create(farm=farm_a, bed=bed, crop=Crop.objects.create(name="Kale"), year=2026,
                                     make_reminders=False)
    assert annual.pk not in set(Planting.objects.filter(Planting.in_year(2028)).values_list("pk", flat=True))


def _harvest_tasks(p):
    return dict(Task.objects.filter(source_type=ContentType.objects.get_for_model(p), source_id=p.pk,
                                    source_key__startswith="harvest-", completed=False)
                .values_list("source_key", "due_date"))


@pytest.mark.django_db
def test_yearly_harvest_reminders(farm_a):
    crop = _strawberry(harvest2_start=820, harvest2_end=1001)
    bed = Bed.objects.create(farm=farm_a, name="S-01")
    p = Planting.objects.create(farm=farm_a, bed=bed, crop=crop, year=2026)
    # 2026 is the planting year (no harvest); 2027 window opens Jun 5: not yet within 60 days on Mar 1.
    sync_perennial_harvests(p, today=date(2027, 3, 1))
    assert _harvest_tasks(p) == {}
    sync_perennial_harvests(p, today=date(2027, 5, 1))
    assert _harvest_tasks(p) == {"harvest-2027-1": date(2027, 6, 5)}
    sync_perennial_harvests(p, today=date(2027, 7, 1))
    assert _harvest_tasks(p) == {"harvest-2027-1": date(2027, 6, 5), "harvest-2027-2": date(2027, 8, 20)}
    # Finished: open future harvest reminders go away.
    p.status = Planting.Status.DONE
    p.save()
    sync_perennial_harvests(p, today=date(2027, 7, 1))
    assert "harvest-2027-2" not in _harvest_tasks(p)


@pytest.mark.django_db
def test_no_reminders_past_expected_life(farm_a):
    crop = _strawberry(life_years=2)
    p = Planting.objects.create(farm=farm_a, bed=Bed.objects.create(farm=farm_a, name="S-02"), crop=crop, year=2026)
    sync_perennial_harvests(p, today=date(2028, 5, 1))
    assert _harvest_tasks(p) == {}


@pytest.mark.django_db
def test_planting_form_fills_first_harvest_from_window(login, users, farm_a):
    crop = _strawberry(farm=farm_a)
    bed = Bed.objects.create(farm=farm_a, name="S-01")
    c = login(users["manager"])
    r = c.post(f"{farm_a.base_url}garden/plantings/new/", {
        "bed": bed.pk, "crop": crop.pk, "year": 2026, "status": "growing", "fill_dates": "on", "make_reminders": "on"})
    assert r.status_code == 302, r.content
    p = Planting.objects.get(crop=crop)
    assert p.first_harvest_date == date(2027, 6, 5)
    # The 'First harvest' reminder covers 2027's first window; no duplicate harvest-window reminder.
    sync_perennial_harvests(p, today=date(2027, 5, 1))
    assert _harvest_tasks(p) == {}


@pytest.mark.django_db
def test_crop_and_variety_forms(login, users, farm_a):
    c = login(users["manager"])
    base = f"{farm_a.base_url}garden/"
    page = c.get(f"{base}crops/new/").content.decode()
    assert 'data-show-if="life_cycle=perennial"' in page and 'data-show-if="life_cycle!=perennial"' in page
    r = c.post(f"{base}crops/new/", {
        "name": "Rhubarb", "category": "veg", "life_cycle": "perennial", "life_years": 10,
        "years_to_first_harvest": 2, "harvest_start_0": 5, "harvest_start_1": 1, "harvest_end_0": 6,
        "harvest_end_1": 20, "succession_days": 14})
    assert r.status_code == 302, r.content
    rhubarb = Crop.objects.get(name="Rhubarb", farm=farm_a)
    assert (rhubarb.harvest_start, rhubarb.harvest_end, rhubarb.succession_days) == (501, 620, None)

    r = c.post(f"{base}crops/new/", {"name": "Bad", "category": "veg", "life_cycle": "perennial",
                                     "harvest_start_0": 2, "harvest_start_1": 30})
    assert r.status_code == 200 and "February has no day 30" in r.content.decode()

    page = c.get(f"{base}varieties/new/").content.decode()
    assert f'data-show-if="crop={rhubarb.pk}"' in page
    r = c.post(f"{base}varieties/new/", {"crop": rhubarb.pk, "name": "Canada Red", "harvest_start_0": 5,
                                         "harvest_start_1": 10, "harvest_end_0": 6, "harvest_end_1": 30})
    assert r.status_code == 302, r.content
    assert Variety.objects.get(name="Canada Red").harvest_label() == "May 10 – Jun 30"
    edit = c.get(f"{base}crops/{rhubarb.pk}/edit/").content.decode()
    assert 'value="20"' in edit  # the stored window shows again in the month/day inputs
    assert "May 1 – Jun 20" in c.get(f"{base}crops/").content.decode()
