"""Phase 2 planner: area boards, the All board, My tasks, the combined calendar, templates, crop windows, digest."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.core import mail
from django.utils import timezone

from garden.models import Crop
from planner.models import Board, DigestLog, FarmTemplate, Task, TaskTemplate
from planner.scheduler import generate_template_tasks, send_digests
from planner.services import add_crop_windows, set_completed, subscribe


def task(farm, user, **kw):
    kw.setdefault("title", "Card")
    kw.setdefault("due_date", timezone.localdate())
    return Task.objects.create(farm=farm, owner=user, **kw)


def board_titles(resp):
    return [t.title for _, _, cards in resp.context["columns"] for t in cards]


def test_new_farm_gets_default_boards(farm_a):
    assert list(Board.objects.for_farm(farm_a).values_list("area", flat=True)) == ["soil", "crops", "pest", "general"]


def test_task_only_on_its_area_board_all_board_and_calendar(login, users, farm_a):
    task(farm_a, users["owner"], title="Gypsum on block B", area="soil")
    c = login(users["owner"])
    assert board_titles(c.get("/f/farm-a/planner/b/soil/")) == ["Gypsum on block B"]
    assert board_titles(c.get("/f/farm-a/planner/b/crops/")) == []
    rows = c.get("/f/farm-a/planner/").context["rows"]
    where = {r["area"]: [t.title for _, _, cards in r["columns"] for t in cards] for r in rows}
    assert where["soil"] == ["Gypsum on block B"] and not where["crops"] and not where["pest"]
    days = c.get("/f/farm-a/planner/calendar/").context["days"]
    assert any(e["task"].title == "Gypsum on block B" for d in days for e in d["entries"] if e["kind"] == "task")


def test_moving_card_between_boards_changes_area(login, users, farm_a):
    t = task(farm_a, users["helper"], area="crops")
    r = login(users["helper"]).post(f"/f/farm-a/planner/cards/{t.pk}/move/", {"area": "pest", "status": "doing"})
    assert r.status_code == 200
    t.refresh_from_db()
    assert t.area == "pest" and t.status == "doing"


def test_moving_card_to_done_completes_and_repeats(login, users, farm_a):
    t = task(farm_a, users["owner"], area="crops", repeat="weekly", due_date=date(2026, 6, 1))
    r = login(users["owner"]).post(f"/f/farm-a/planner/cards/{t.pk}/move/", {"status": "done"})
    t.refresh_from_db()
    assert t.completed and r.json()["next"]
    nxt = Task.objects.get(farm=farm_a, due_date=date(2026, 6, 8))
    assert nxt.area == "crops" and not nxt.completed


def test_viewer_cannot_move_cards_and_unknown_board_rejected(login, users, farm_a):
    t = task(farm_a, users["owner"], area="crops")
    assert login(users["viewer"]).post(f"/f/farm-a/planner/cards/{t.pk}/move/", {"area": "soil"}).status_code == 403
    assert login(users["owner"]).post(f"/f/farm-a/planner/cards/{t.pk}/move/", {"area": "nope"}).status_code == 400


def test_other_farm_cannot_move_card(login, users, farm_a):
    t = task(farm_a, users["owner"], area="crops")
    assert login(users["b_owner"]).post(f"/f/farm-b/planner/cards/{t.pk}/move/", {"area": "soil"}).status_code == 404


def test_custom_board(login, users, farm_a):
    c = login(users["manager"])
    r = c.post("/f/farm-a/planner/boards-setup/new/", {"name": "Water", "area": "water", "color": "#1f78b4", "sort": 9})
    assert r.status_code == 302
    t = task(farm_a, users["owner"], title="Check pond level", area="water")
    page = c.get("/f/farm-a/planner/b/water/")
    assert board_titles(page) == ["Check pond level"]
    assert page.context["board_name"] == "Water"
    # its colour and label follow the task everywhere
    rem = c.get("/f/farm-a/reminders/")
    shown = [x for _, _, g in rem.context["sections"] for _, ts in g for x in ts if x.pk == t.pk][0]
    assert shown.area_label == "Water" and shown.area_color == "#1f78b4"
    # 'personal' and duplicates are refused
    assert c.post("/f/farm-a/planner/boards-setup/new/", {"name": "P", "area": "personal", "color": "#000000", "sort": 1}).status_code == 200


def test_private_task_not_on_others_boards(login, users, farm_a):
    task(farm_a, users["owner"], title="Dentist", area="personal", visibility="private")
    rows = login(users["helper"]).get("/f/farm-a/planner/").context["rows"]
    assert all(t.title != "Dentist" for r in rows for _, _, cards in r["columns"] for t in cards)
    days = login(users["helper"]).get("/f/farm-a/planner/calendar/").context["days"]
    assert all(e["task"].title != "Dentist" for d in days for e in d["entries"] if e["kind"] == "task")


def test_calendar_area_toggles(login, users, farm_a):
    task(farm_a, users["owner"], title="Soil job", area="soil")
    task(farm_a, users["owner"], title="Crop job", area="crops")
    c = login(users["owner"])

    def shown(qs):
        days = c.get("/f/farm-a/planner/calendar/" + qs).context["days"]
        return {e["task"].title for d in days for e in d["entries"] if e["kind"] == "task"}
    assert shown("") == {"Soil job", "Crop job"}
    assert shown("?hide=soil") == {"Crop job"}
    assert shown("?hide=soil,crops") == set()
    toggles = c.get("/f/farm-a/planner/calendar/?hide=soil").context["toggles"]
    soil = next(t for t in toggles if t["area"] == "soil")
    assert soil["on"] is False and soil["hide"] == ""  # clicking it shows soil again
    for view in ("week", "agenda"):
        assert "Crop job" in {e["task"].title for d in c.get(f"/f/farm-a/planner/calendar/?view={view}&hide=soil")
                              .context["days"] for e in d["entries"] if e["kind"] == "task"}


def test_my_tasks_and_digest_toggle(login, users, farm_a):
    task(farm_a, users["owner"], title="Mine", assignee=users["helper"])
    task(farm_a, users["owner"], title="Someone else's", assignee=users["manager"])
    c = login(users["helper"])
    r = c.get("/f/farm-a/planner/mine/")
    titles = [t.title for _, _, _, ts in r.context["by_area"] for t in ts]
    assert titles == ["Mine"]
    c.post("/f/farm-a/planner/digest/", {"on": "0"})
    assert not users["helper"].memberships.get(farm=farm_a).daily_digest


@pytest.fixture
def frost_farm(farm_a):
    farm_a.last_frost, farm_a.first_frost = date(2000, 5, 12), date(2000, 10, 3)
    farm_a.save()
    return farm_a


def test_recurring_template_lands_on_right_board_and_stops_at_season_end(frost_farm, users):
    tpl = TaskTemplate.objects.create(title="Weekly Brix walk", area="crops", anchor="last_frost", offset_days=21,
                                      repeat="weekly", end_anchor="first_frost", end_offset_days=0)
    with timezone.override(ZoneInfo("America/Chicago")):
        sub, made = subscribe(frost_farm, tpl)
    t = made[0]
    assert t.area == "crops" and t.repeat == "weekly"
    assert t.repeat_until.month == 10 and t.repeat_until.day == 3
    # completing the last occurrence before the end date ends the series
    t.due_date = t.repeat_until - timedelta(days=3)
    t.save()
    assert set_completed(t, True) is None


def test_fixed_template_and_worker_horizon(frost_farm, users):
    tpl = TaskTemplate.objects.create(title="Order seed", area="general", anchor="fixed", month=1, day=10)
    sub = FarmTemplate.objects.create(farm=frost_farm, template=tpl)
    assert generate_template_tasks(today=date(2026, 9, 1)) == 0      # more than 60 days ahead
    assert generate_template_tasks(today=date(2026, 12, 1)) == 1     # Jan 10 2027 is within 60 days
    assert generate_template_tasks(today=date(2026, 12, 2)) == 0     # never twice
    t = Task.objects.get(farm=frost_farm, title="Order seed")
    assert t.due_date == date(2027, 1, 10) and t.area == "general"


def test_template_subscribe_view_and_unsubscribe(login, users, frost_farm):
    tpl = TaskTemplate.objects.create(title="Fall soil samples", area="soil", anchor="first_frost", offset_days=-14)
    c = login(users["manager"])
    c.post(f"/f/farm-a/planner/templates/{tpl.pk}/subscribe/")
    assert Task.objects.filter(farm=frost_farm, title="Fall soil samples", area="soil").count() == 1
    c.post(f"/f/farm-a/planner/templates/{tpl.pk}/subscribe/", {"off": "1"})
    assert not Task.objects.filter(farm=frost_farm, title="Fall soil samples").exists()
    assert login(users["helper"]).post(f"/f/farm-a/planner/templates/{tpl.pk}/subscribe/").status_code == 403


def test_crop_windows_become_reminders_per_farm(frost_farm, farm_b, users):
    farm_b.last_frost, farm_b.first_frost = date(2000, 4, 20), date(2000, 10, 20)
    farm_b.save()
    crop = Crop.objects.create(name="Tomato", start_indoors_wk=-7, transplant_wk=1)
    assert add_crop_windows(frost_farm, crop, 2027) == 2
    assert add_crop_windows(frost_farm, crop, 2027) == 2  # updates, no duplicates
    assert add_crop_windows(farm_b, crop, 2027) == 2      # a Core crop is a source for many farms
    a = Task.objects.filter(farm=frost_farm, title__startswith="Transplant window").get()
    b = Task.objects.filter(farm=farm_b, title__startswith="Transplant window").get()
    assert a.due_date == date(2027, 5, 19) and b.due_date == date(2027, 4, 27) and a.area == "crops"


def test_digest_sent_once_after_hour(frost_farm, users, settings):
    settings.DIGEST_HOUR = 6
    task(frost_farm, users["owner"], title="Turn compost", due_date=date(2026, 6, 2))
    early = datetime(2026, 6, 2, 10, 0, tzinfo=ZoneInfo("UTC"))   # 5 AM in Wisconsin
    later = datetime(2026, 6, 2, 12, 0, tzinfo=ZoneInfo("UTC"))   # 7 AM
    assert send_digests(now=early) == 0
    n = send_digests(now=later)
    assert n >= 1 and any("Turn compost" in m.body for m in mail.outbox)
    assert send_digests(now=later) == 0
    assert DigestLog.objects.filter(farm=frost_farm, date=date(2026, 6, 2)).count() == 4  # every member considered


def test_pages_render(login, users, frost_farm):
    c = login(users["owner"])
    task(frost_farm, users["owner"], title="x", area="pest")
    for url in ["planner/", "planner/b/soil/", "planner/mine/", "planner/calendar/", "planner/calendar/?view=week",
                "planner/calendar/?view=agenda", "planner/calendar/?windows=1", "planner/templates/",
                "planner/template-library/", "planner/template-library/new/", "planner/boards-setup/",
                "garden/crops/calendar/", "weather/", "weather/readings/", "weather/readings/new/", "weather/sensors/new/", ""]:
        assert c.get(f"/f/farm-a/{url}").status_code == 200, url


def test_done_column_on_edit_form_completes_task(login, users, farm_a):
    t = task(farm_a, users["owner"], title="Spread compost", area="soil", repeat="monthly", due_date=date(2026, 6, 1))
    c = login(users["owner"])
    data = {"title": t.title, "due_date": "2026-06-01", "area": "soil", "visibility": "farm", "priority": 0,
            "repeat": "monthly", "status": "done"}
    assert c.post(f"/f/farm-a/reminders/{t.pk}/edit/", data).status_code == 302
    t.refresh_from_db()
    assert t.completed and Task.objects.filter(farm=farm_a, due_date=date(2026, 7, 1), completed=False).exists()
