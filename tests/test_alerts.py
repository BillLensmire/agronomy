"""Phase 8: alert rules, rotation check, offline queue wiring, photo-first quick log."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from alerts import engine, rotation
from alerts.models import Alert, Rule
from environment.models import WeatherDaily
from garden.models import Bed, BrixReading, Crop, FieldTest, LabTest, Planting
from knowledge.models import Claim

TODAY = timezone.localdate()


@pytest.fixture
def bed(farm_a):
    return Bed.objects.create(farm=farm_a, name="A-1")


def rule(farm, **kw):
    d = dict(farm=farm, name="Low Brix", metric="brix", op="lt", threshold=8, days=14)
    d.update(kw)
    return Rule.objects.create(**d)


def test_brix_rule_fires_once_dismisses_and_clears(farm_a, bed):
    r = rule(farm_a)
    BrixReading.objects.create(farm=farm_a, bed=bed, date=TODAY, brix=Decimal("6.5"))
    new, _ = engine.evaluate_rule(r, TODAY)
    assert len(new) == 1 and "6.5" in new[0].message and "A-1" in new[0].message
    assert engine.evaluate_rule(r, TODAY)[0] == []  # not repeated
    a = Alert.objects.get()
    a.status = "dismissed"
    a.save()
    assert engine.evaluate_rule(r, TODAY)[0] == [] and Alert.objects.get().status == "dismissed"
    BrixReading.objects.create(farm=farm_a, bed=bed, date=TODAY, brix=Decimal("11"))
    assert engine.evaluate_rule(r, TODAY)[1] == 1 and Alert.objects.get().status == "resolved"
    BrixReading.objects.create(farm=farm_a, bed=bed, date=TODAY, brix=Decimal("5"))  # latest dips again: new alert
    assert len(engine.evaluate_rule(r, TODAY)[0]) == 1


def test_old_records_are_ignored(farm_a, bed):
    BrixReading.objects.create(farm=farm_a, bed=bed, date=TODAY - timedelta(days=40), brix=Decimal("3"))
    assert engine.evaluate_rule(rule(farm_a), TODAY)[0] == []


def test_field_lab_and_forecast_rules(farm_a, bed):
    FieldTest.objects.create(farm=farm_a, bed=bed, date=TODAY, compaction_psi=Decimal("350"))
    assert len(engine.evaluate_rule(rule(farm_a, name="Hard", metric="compaction", op="gt", threshold=300), TODAY)[0]) == 1
    t = LabTest.objects.create(farm=farm_a, sample_date=TODAY, values={"Ca_sat_pct": 55})
    t.beds.add(bed)
    assert len(engine.evaluate_rule(rule(farm_a, name="Ca", metric="lab", lab_key="ca_sat_pct", threshold=65), TODAY)[0]) == 1
    WeatherDaily.objects.create(farm=farm_a, date=TODAY + timedelta(days=2), tmin_f=30, is_forecast=True)
    new = engine.evaluate_rule(rule(farm_a, name="Frost", metric="frost", threshold=34, days=5), TODAY)[0]
    assert len(new) == 1 and new[0].bed is None and "30" in new[0].message


def test_rules_are_per_farm_and_notify_managers(farm_a, farm_b, bed, users, settings):
    from core.jobs import Job
    BrixReading.objects.create(farm=farm_a, bed=bed, date=TODAY, brix=Decimal("5"))
    rule(farm_b, name="B rule")
    rule(farm_a)
    users["manager"].alert_email = True
    users["manager"].save()
    new, _ = engine.evaluate_farm(farm_a, TODAY)
    assert len(new) == 1 and Alert.objects.filter(farm=farm_b).count() == 0
    assert Job.objects.filter(kind="notify", payload__user_id=users["manager"].pk).exists()
    assert not Job.objects.filter(kind="notify", payload__user_id=users["helper"].pk).exists()


def test_rule_views_roles_and_tenancy(farm_a, farm_b, bed, users, login):
    claim = Claim.objects.create(farm=None, statement="Low Brix means stress.", status="accepted", confidence="plausible")
    url = farm_a.base_url + "alerts/"
    assert login(users["viewer"]).get(url).status_code == 200
    assert login(users["viewer"]).get(url + "rules/new/").status_code == 403
    assert login(users["helper"]).post(url + "rules/new/", {"name": "x", "metric": "brix", "threshold": 8}).status_code == 403
    c = login(users["manager"])
    assert c.get(url + f"rules/new/?claim={claim.pk}").status_code == 200
    BrixReading.objects.create(farm=farm_a, bed=bed, date=TODAY, brix=Decimal("5"))
    r = c.post(url + "rules/new/", {"name": "Low Brix", "metric": "brix", "op": "lt", "threshold": "8", "days": "14",
                                    "claim": claim.pk, "active": "on"})
    assert r.status_code == 302
    rl = Rule.objects.get(farm=farm_a)
    assert rl.claim == claim and Alert.objects.filter(rule=rl).count() == 1
    assert "Low Brix means stress" in c.get(url).content.decode()
    assert c.post(url + "rules/new/", {"name": "", "metric": "brix", "threshold": "x"}).status_code == 200  # errors, no save
    other = rule(farm_b, name="B")
    assert c.get(f"{url}rules/{other.pk}/").status_code == 404
    assert c.post(f"{url}rules/{other.pk}/delete/").status_code == 404
    a = Alert.objects.get(rule=rl)
    assert login(users["helper"]).post(f"{url}a/{a.pk}/", {"to": "dismiss"}).status_code == 302
    assert Alert.objects.get(pk=a.pk).status == "dismissed"
    assert login(users["viewer"]).post(f"{url}a/{a.pk}/", {"to": "open"}).status_code == 403


def test_rotation_conflicts(farm_a, bed):
    tom = Crop.objects.create(farm=farm_a, name="Tomato", family="Solanaceae", life_cycle="annual")
    pep = Crop.objects.create(farm=farm_a, name="Pepper", family="Solanaceae", life_cycle="annual")
    bean = Crop.objects.create(farm=farm_a, name="Bean", family="", life_cycle="annual")
    Planting.objects.create(farm=farm_a, bed=bed, crop=tom, year=2025)
    Planting.objects.create(farm=farm_a, bed=bed, crop=pep, year=2027)
    Planting.objects.create(farm=farm_a, bed=bed, crop=bean, year=2027)
    rows = rotation.conflicts(farm_a, 2027)
    assert len(rows) == 1 and rows[0]["years"] == [2025] and rows[0]["crops"] == ["Pepper"]
    assert rotation.conflicts(farm_a, 2030) == [] and rotation.missing_family(farm_a, 2027) == ["Bean"]


def test_rotation_page_and_nav(farm_a, users, login):
    c = login(users["viewer"])
    assert c.get(farm_a.base_url + "alerts/rotation/?year=2027").status_code == 200
    assert "/alerts/" in c.get(farm_a.base_url + "garden/").content.decode()


def test_offline_queue_and_photo_first(farm_a, users, login, client):
    sw = client.get("/sw.js").content.decode()
    assert "flush-queue" in sw and "QUEUE_PATH" in sw and "indexedDB" in sw
    html = login(users["helper"]).get(farm_a.base_url + "garden/log/").content.decode()
    assert "Photo first" in html and "agronomist/photos/new/" in html
    assert "Photo first" not in login(users["viewer"]).get(farm_a.base_url + "garden/log/").content.decode()
