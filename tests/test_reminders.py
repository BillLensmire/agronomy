"""Reminder list (U-Pick style): sections, repeats, private tasks, drag-to-move, .ics import, auto tasks."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from garden.models import Bed, Crop, Planting
from planner.models import Task
from planner.recurrence import next_date
from planner.services import set_completed


@pytest.mark.parametrize("start,rule,expected", [
    (date(2026, 12, 9), "daily", date(2026, 12, 10)),
    (date(2026, 12, 9), "bi_weekly", date(2026, 12, 23)),
    (date(2026, 12, 11), "weekdays", date(2026, 12, 14)),     # Fri → Mon
    (date(2026, 12, 9), "weekends", date(2026, 12, 12)),
    (date(2026, 1, 31), "monthly", date(2026, 2, 28)),
    (date(2026, 12, 9), "second_tuesday_of_month", date(2027, 1, 12)),
    (date(2026, 12, 1), "second_tuesday_of_month", date(2026, 12, 8)),
    (date(2026, 12, 9), "none", None),
])
def test_next_date(start, rule, expected):
    assert next_date(start, rule) == expected


def task(farm, user, **kw):
    kw.setdefault("title", "Check FPJ ferment")
    return Task.objects.create(farm=farm, owner=user, **kw)


def test_completing_repeating_task_creates_next(farm_a, users):
    t = task(farm_a, users["owner"], due_date=date(2026, 12, 9), repeat="weekly")
    nxt = set_completed(t, True, users["owner"])
    assert nxt.due_date == date(2026, 12, 16) and nxt.repeat == "weekly" and not nxt.completed
    t.refresh_from_db()
    assert t.completed and t.repeat == "none"


def test_sections(login, users, farm_a):
    today = timezone.localdate()
    task(farm_a, users["owner"], title="Overdue compost turn", due_date=today - timedelta(days=2))
    task(farm_a, users["owner"], title="Brix the kale", due_date=today)
    task(farm_a, users["owner"], title="Order glycine", due_date=today + timedelta(days=1))
    r = login(users["owner"]).get("/f/farm-a/reminders/")
    keys = {k: [t.title for _, ts in groups for t in ts] for k, _, groups in r.context["sections"]}
    assert keys["pastdue"] == ["Overdue compost turn"]
    assert keys["today"] == ["Brix the kale"]
    assert keys["tomorrow"] == ["Order glycine"]


def test_today_uses_farm_timezone(login, users, farm_a, monkeypatch):
    # 03:30 UTC on Dec 10 is still Dec 9 in Wisconsin.
    fixed = datetime(2026, 12, 10, 3, 30, tzinfo=ZoneInfo("UTC"))
    monkeypatch.setattr(timezone, "now", lambda: fixed)
    task(farm_a, users["owner"], title="Evening task", due_date=date(2026, 12, 9))
    r = login(users["owner"]).get("/f/farm-a/reminders/")
    assert r.context["today"] == date(2026, 12, 9)
    today = [t.title for k, _, groups in r.context["sections"] if k == "today" for _, ts in groups for t in ts]
    assert today == ["Evening task"]


def test_private_tasks_hidden_from_others(login, users, farm_a):
    task(farm_a, users["owner"], title="Furnace filter", visibility=Task.Visibility.PRIVATE, area="personal",
         due_date=timezone.localdate())
    assert "Furnace filter" in login(users["owner"]).get("/f/farm-a/reminders/").content.decode()
    assert "Furnace filter" not in login(users["helper"]).get("/f/farm-a/reminders/").content.decode()


def test_quick_add_toggle_move(login, users, farm_a):
    c = login(users["helper"])
    c.post("/f/farm-a/reminders/add/", {"title": "Make WCA", "due_date": "2026-12-09", "area": "soil"})
    t = Task.objects.get(title="Make WCA")
    assert t.area == "soil" and t.owner == users["helper"]
    r = c.post(f"/f/farm-a/reminders/{t.pk}/move/", {"due_date": "2026-12-20"})
    assert r.json()["due_date"] == "2026-12-20"
    r = c.post(f"/f/farm-a/reminders/{t.pk}/toggle/", {"completed": "1"})
    assert r.json()["completed"] is True


def test_viewer_cannot_add(login, users, farm_a):
    login(users["viewer"]).post("/f/farm-a/reminders/add/", {"title": "Nope"})
    assert not Task.objects.filter(title="Nope").exists()


def test_other_farm_cannot_touch_task(login, users, farm_a):
    t = task(farm_a, users["owner"], due_date=date(2026, 12, 9))
    r = login(users["b_owner"]).post(f"/f/farm-b/reminders/{t.pk}/toggle/", {"completed": "1"})
    assert r.status_code == 404
    t.refresh_from_db()
    assert not t.completed


ICS = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VTODO
UID:abc-123
SUMMARY:Turn compost pile
DTSTART;VALUE=DATE:20261215
RRULE:FREQ=WEEKLY
END:VTODO
END:VCALENDAR
"""


def test_ics_import_dedupes(login, users, farm_a):
    c = login(users["owner"])
    for _ in range(2):
        c.post("/f/farm-a/reminders/import/", {"file": SimpleUploadedFile("cal.ics", ICS.encode())})
    t = Task.objects.get(title="Turn compost pile")
    assert t.due_date == date(2026, 12, 15) and t.repeat == "weekly"


def test_planting_and_batch_create_tasks(farm_a, users):
    bed = Bed.objects.create(farm=farm_a, name="A-01")
    crop = Crop.objects.create(farm=None, name="Kale")
    p = Planting.objects.create(farm=farm_a, bed=bed, crop=crop, year=2027, transplant_date=date(2027, 4, 25))
    t = Task.objects.get(source_id=p.pk, source_key="transplant_date")
    assert "Kale" in t.title and t.due_date == date(2027, 4, 25)
    p.transplant_date = date(2027, 5, 1)
    p.save()
    t.refresh_from_db()
    assert t.due_date == date(2027, 5, 1)
    p.make_reminders = False
    p.save()
    assert not Task.objects.filter(source_id=p.pk, source_key="transplant_date").exists()

    from inputs.models import Recipe, RecipeBatch
    r = Recipe.objects.create(farm=None, name="Ca stock", kind="stock", stabilization_hours=24)
    b = RecipeBatch.objects.create(farm=farm_a, recipe=r, volume=Decimal("1"))
    assert Task.objects.filter(source_id=b.pk, source_key="ready", farm=farm_a).exists()


def test_list_has_21_blank_days(login, users, farm_a):
    r = login(users["owner"]).get("/f/farm-a/reminders/")
    today = r.context["today"]
    days = {d for _, _, groups in r.context["sections"] for d, _ in groups}
    assert {today + timedelta(days=i) for i in range(21)} <= days
    assert today + timedelta(days=21) not in days


def test_quick_add_defaults_to_personal_just_me(login, users, farm_a):
    c = login(users["helper"])
    r = c.get("/f/farm-a/reminders/")
    assert r.context["add_area"] == "personal"
    c.post("/f/farm-a/reminders/add/", {"title": "Call vet", "due_date": "2026-12-20"})
    t = Task.objects.get(title="Call vet")
    assert t.area == "personal" and t.visibility == Task.Visibility.PRIVATE
    assert login(users["owner"]).get("/f/farm-a/reminders/new/").context["form"].initial["visibility"] == "private"


def test_just_me_board_and_calendar_are_private(login, users, farm_a):
    today = timezone.localdate()
    task(farm_a, users["owner"], title="Secret errand", visibility=Task.Visibility.PRIVATE, area="personal", due_date=today)
    task(farm_a, users["owner"], title="Secret crops", visibility=Task.Visibility.PRIVATE, area="crops", due_date=today)
    mine = login(users["owner"])
    html = mine.get("/f/farm-a/planner/b/personal/").content.decode()
    assert "Personal" in html and "Secret errand" in html and "Secret crops" in html
    assert "Secret errand" in mine.get("/f/farm-a/planner/calendar/").content.decode()
    assert "built in" in mine.get("/f/farm-a/planner/boards-setup/").content.decode()
    other = login(users["manager"])
    for url in ("planner/b/personal/", "planner/calendar/", "planner/", "planner/b/crops/"):
        assert "Secret" not in other.get(f"/f/farm-a/{url}").content.decode()


def test_repeat_until_lists_every_occurrence(login, users, farm_a):
    today = timezone.localdate()
    task(farm_a, users["owner"], title="Weekly Brix", due_date=today, repeat="weekly",
         repeat_until=today + timedelta(days=15))
    task(farm_a, users["owner"], title="Forever", due_date=today, repeat="weekly")
    r = login(users["owner"]).get("/f/farm-a/reminders/")
    got = sorted(t.due_date for _, _, groups in r.context["sections"] for _, ts in groups for t in ts if t.title == "Weekly Brix")
    assert got == [today, today + timedelta(days=7), today + timedelta(days=14)]
    forever = [t for _, _, groups in r.context["sections"] for _, ts in groups for t in ts if t.title == "Forever"]
    assert len(forever) == 1
    assert Task.objects.filter(title="Weekly Brix").count() == 1  # projections are never saved


def test_calendar_shows_repeat_until_occurrences(login, users, farm_a):
    today = timezone.localdate()
    task(farm_a, users["owner"], title="Weekly Brix", due_date=today, repeat="weekly",
         repeat_until=today + timedelta(days=20))
    r = login(users["owner"]).get("/f/farm-a/planner/calendar/?view=agenda")
    dates = sorted(d["date"] for d in r.context["days"] for e in d["entries"] if e["task"].title == "Weekly Brix")
    assert dates == [today + timedelta(days=n) for n in (0, 7, 14)]


@pytest.mark.parametrize("rule", ["daily", "weekly", "monthly", "weekdays"])
def test_repeat_until_any_rule_in_list_and_calendar(login, users, farm_a, rule):
    today = timezone.localdate()
    task(farm_a, users["owner"], title="R", due_date=today, repeat=rule, repeat_until=today + timedelta(days=40))
    c = login(users["owner"])
    r = c.get("/f/farm-a/reminders/")
    n = sum(1 for _, _, g in r.context["sections"] for _, ts in g for t in ts if t.title == "R")
    r2 = c.get("/f/farm-a/planner/calendar/?view=agenda")
    m = sum(1 for d in r2.context["days"] for e in d["entries"] if e["task"].title == "R")
    assert n > 1 and m > 1
    if rule == "daily":
        assert n == 41 and m == 41
