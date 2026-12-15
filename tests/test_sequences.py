"""Reminder sequences: resolving dates, the builder form rules, tenancy, roles and creation."""
from datetime import date, time

import pytest
from django.utils import timezone

from planner.models import ReminderSequence, SequenceStep, Task
from planner.sequences import instantiate, resolve

U = "/f/farm-a/planner/sequences/"


@pytest.fixture
def seq(farm_a):
    s = ReminderSequence.objects.create(farm=farm_a, name="Spray series", lead_title="Spray", lead_time=time(20, 0), area="pest")
    SequenceStep.objects.create(sequence=s, position=0, title="Check leaves", delta_value=6, delta_unit="HOURS")
    SequenceStep.objects.create(sequence=s, position=1, title="Second spray", delta_value=2, delta_unit="WEEKS", start_time=time(7, 30))
    SequenceStep.objects.create(sequence=s, position=2, title="Re-scout", delta_value=3, delta_unit="DAYS", start_time=time(9, 0))
    return s


def test_resolve(seq):
    r = resolve(seq, date(2026, 12, 30))
    assert [(x.title, x.due_date, x.due_time) for x in r] == [
        ("Spray", date(2026, 12, 30), time(20, 0)),
        ("Check leaves", date(2026, 12, 31), time(2, 0)),      # hours cross midnight
        ("Second spray", date(2027, 1, 14), time(7, 30)),      # 2 weeks after the step above, across the year end
        ("Re-scout", date(2027, 1, 17), time(9, 0))]           # 3 days after that


def test_followers_chain_from_the_previous_step(farm_a):
    s = ReminderSequence.objects.create(farm=farm_a, name="Yogurt", lead_title="Start", lead_time=time(12, 0))
    for i, (t, n, u, at) in enumerate([("Cool", 4, "HOURS", None), ("Fridge", 1, "DAYS", time(8, 0)),
                                       ("Drain", 1, "DAYS", time(8, 0))]):
        SequenceStep.objects.create(sequence=s, position=i, title=t, delta_value=n, delta_unit=u, start_time=at)
    assert [(x.title, x.due_date, x.due_time) for x in resolve(s, date(2026, 12, 21))] == [
        ("Start", date(2026, 12, 21), time(12, 0)), ("Cool", date(2026, 12, 21), time(16, 0)),
        ("Fridge", date(2026, 12, 22), time(8, 0)), ("Drain", date(2026, 12, 23), time(8, 0))]


def test_preview_shows_both_clocks(login, users, seq):
    html = login(users["helper"]).get(f"{U}{seq.pk}/preview/?base_date=2026-12-30").content.decode()
    assert "20:00 (8:00 PM)" in html and "07:30 (7:30 AM)" in html


def test_resolve_hours_across_dst(farm_a):
    s = ReminderSequence.objects.create(farm=farm_a, name="x", lead_title="L", lead_time=time(23, 0))
    SequenceStep.objects.create(sequence=s, title="F", delta_value=5, delta_unit="HOURS")
    # US spring-forward is 2027-03-14 02:00 (America/Chicago): 23:00 + 5 h of real time = 05:00
    with timezone.override("America/Chicago"):
        r = resolve(s, date(2027, 3, 13))
    assert (r[1].due_date, r[1].due_time) == (date(2027, 3, 14), time(5, 0))


def test_instantiate(seq, users):
    made = instantiate(seq, date(2026, 12, 30), users["helper"])
    assert len(made) == 4 and {t.area for t in made} == {"pest"}
    assert len({t.source_key for t in made}) == 1 and all(t.source_id == seq.pk and t.farm_id == seq.farm_id for t in made)
    assert Task.objects.filter(farm=seq.farm).count() == 4


def post_data(**over):
    d = {"name": "Brix", "area": "general", "lead_title": "Walk", "lead_time": "08:00", "notes": "",
         "steps-TOTAL_FORMS": "1", "steps-INITIAL_FORMS": "0", "steps-MIN_NUM_FORMS": "1", "steps-MAX_NUM_FORMS": "1000",
         "steps-0-title": "Recheck", "steps-0-delta_value": "2", "steps-0-delta_unit": "DAYS", "steps-0-start_time": "09:00"}
    d.update(over)
    return d


def test_create_sequence(login, users, farm_a):
    r = login(users["manager"]).post(U + "new/", post_data())
    assert r.status_code == 302
    s = ReminderSequence.objects.get(farm=farm_a, name="Brix")
    assert s.followers.get().start_time == time(9, 0)


@pytest.mark.parametrize("over", [
    {"steps-TOTAL_FORMS": "0"},                           # no follower
    {"steps-0-delta_value": "0"},                         # zero
    {"steps-0-delta_value": "-3"},                        # negative
    {"steps-0-delta_value": "1.5"},                       # not an integer
    {"steps-0-start_time": ""},                           # days need a time
    {"steps-0-delta_unit": "WEEKS", "steps-0-start_time": ""},
    {"steps-0-start_time": "25:99"},
    {"lead_time": ""},
])
def test_invalid_sequences(login, users, farm_a, over):
    r = login(users["manager"]).post(U + "new/", post_data(**over))
    assert r.status_code == 200 and not ReminderSequence.objects.filter(farm=farm_a).exists()


def test_hours_follower_never_stores_a_time(login, users, farm_a):
    login(users["manager"]).post(U + "new/", post_data(**{"steps-0-delta_unit": "HOURS", "steps-0-start_time": "09:00"}))
    assert ReminderSequence.objects.get(farm=farm_a).followers.get().start_time is None


def test_tenancy(login, users, seq):
    c = login(users["b_owner"])
    for url in ("edit/", "delete/", "use/", "preview/"):
        assert c.get(f"/f/farm-b/planner/sequences/{seq.pk}/{url}").status_code == 404
    assert seq.name not in c.get("/f/farm-b/planner/sequences/").content.decode()
    assert c.post(f"/f/farm-b/planner/sequences/{seq.pk}/use/", {"base_date": "2026-12-30"}).status_code == 404
    assert not Task.objects.exclude(farm=seq.farm).exists()


def test_roles(login, users, seq):
    assert login(users["viewer"]).get(U).status_code == 200
    assert login(users["viewer"]).get(f"{U}{seq.pk}/use/").status_code == 403
    assert login(users["helper"]).get(f"{U}{seq.pk}/use/").status_code == 200
    assert login(users["helper"]).get(f"{U}new/").status_code == 403
    assert login(users["helper"]).post(f"{U}{seq.pk}/delete/").status_code == 403
    assert login(users["manager"]).get(f"{U}{seq.pk}/edit/").status_code == 200


def test_use_and_preview(login, users, seq):
    c = login(users["helper"])
    html = c.get(f"{U}{seq.pk}/preview/?base_date=2026-12-30").content.decode()
    assert "Second spray" in html and "Jan 14, 2027" in html
    assert "Pick a start date" in c.get(f"{U}{seq.pk}/preview/?base_date=nope").content.decode()
    r = c.post(f"{U}{seq.pk}/use/", {"base_date": "2026-12-30", "area": "pest", "visibility": "farm"})
    assert r.status_code == 302 and Task.objects.filter(farm=seq.farm).count() == 4


def test_anonymous_refused(client, seq):
    assert client.get(U).status_code in (302, 401, 403)


def test_edit_and_remove_follower(login, users, seq):
    steps = list(seq.followers.all())
    d = post_data(name="Spray series", **{"steps-TOTAL_FORMS": "3", "steps-INITIAL_FORMS": "3"})
    for i, s in enumerate(steps):
        d.update({f"steps-{i}-id": s.pk, f"steps-{i}-sequence": seq.pk, f"steps-{i}-title": s.title,
                  f"steps-{i}-delta_value": s.delta_value, f"steps-{i}-delta_unit": s.delta_unit,
                  f"steps-{i}-start_time": s.start_time.strftime("%H:%M") if s.start_time else ""})
    d["steps-2-DELETE"] = "on"
    c = login(users["manager"])
    assert c.get(f"{U}new/").status_code == 200
    assert c.post(f"{U}{seq.pk}/edit/", d).status_code == 302
    assert seq.followers.count() == 2
    d["steps-0-DELETE"] = d["steps-1-DELETE"] = "on"   # removing all of them is refused
    assert c.post(f"{U}{seq.pk}/edit/", d).status_code == 200 and seq.followers.count() == 2


def test_sunrise_values():
    import zoneinfo
    from planner.sun import before_sunrise, sunrise
    tz = zoneinfo.ZoneInfo("America/Chicago")  # 53036: Wisconsin
    assert sunrise(42.93, -88.0, date(2026, 6, 21), tz) == time(5, 12)
    assert before_sunrise(42.93, -88.0, date(2026, 12, 21), tz) == time(6, 49)
    assert sunrise(80.0, 0.0, date(2026, 6, 21), tz) is None   # midnight sun


def test_resolve_with_sunrise(farm_a):
    farm_a.latitude, farm_a.longitude = 42.93, -88.0
    s = ReminderSequence.objects.create(farm=farm_a, name="s", lead_title="Walk", lead_sunrise=True)
    SequenceStep.objects.create(sequence=s, title="Later", delta_value=1, delta_unit="HOURS")
    SequenceStep.objects.create(sequence=s, title="Next week", delta_value=1, delta_unit="WEEKS", sunrise=True)
    r = resolve(s, date(2026, 6, 21))
    assert (r[0].due_time, r[0].sunrise) == (time(4, 42), True)
    assert r[1].due_time == time(5, 42)                      # hours follow the step above
    assert (r[2].due_date, r[2].due_time) == (date(2026, 6, 28), time(4, 44))
    farm_a.latitude = None                                   # no location: a stand-in, never a crash
    assert resolve(s, date(2026, 6, 21))[0].due_time == time(6, 0)


def test_sunrise_forms(login, users, farm_a):
    c = login(users["manager"])
    d = post_data(lead_time="", lead_sunrise="True", **{"steps-0-start_time": "", "steps-0-sunrise": "True"})
    assert c.post(U + "new/", d).status_code == 302
    s = ReminderSequence.objects.get(farm=farm_a)
    assert s.lead_sunrise and s.lead_time is None and s.followers.get().sunrise
    bad = post_data(name="Other", lead_time="", lead_sunrise="False")
    assert c.post(U + "new/", bad).status_code == 200
    assert c.get(f"{U}{s.pk}/edit/").status_code == 200
    assert "Sunrise times are a 6:00" in c.get(f"{U}{s.pk}/preview/?base_date=2026-06-21").content.decode()


def test_reorder_followers(login, users, seq):
    steps = list(seq.followers.all())   # Check leaves, Second spray, Re-scout
    d = post_data(name="Spray series", **{"steps-TOTAL_FORMS": "3", "steps-INITIAL_FORMS": "3"})
    order = [2, 0, 1]                    # on-screen order: Re-scout first
    for i, s in enumerate(steps):
        d.update({f"steps-{i}-id": s.pk, f"steps-{i}-sequence": seq.pk, f"steps-{i}-title": s.title,
                  f"steps-{i}-delta_value": s.delta_value, f"steps-{i}-delta_unit": s.delta_unit,
                  f"steps-{i}-start_time": s.start_time.strftime("%H:%M") if s.start_time else "",
                  f"steps-{i}-position": order.index(i)})
    assert login(users["manager"]).post(f"{U}{seq.pk}/edit/", d).status_code == 302
    assert [f.title for f in ReminderSequence.objects.get(pk=seq.pk).followers.all()] == [
        "Re-scout", "Check leaves", "Second spray"]


def test_notify_flags_carry_to_tasks(login, users, farm_a):
    d = post_data(notify_1h="on", **{"steps-0-notify_2h": "on", "steps-0-notify_15m": "on"})
    c = login(users["manager"])
    assert c.post(U + "new/", d).status_code == 302
    s = ReminderSequence.objects.get(farm=farm_a)
    assert (s.notify_2h, s.notify_1h, s.notify_15m) == (False, True, False)
    assert c.post(f"{U}{s.pk}/use/", {"base_date": "2026-12-30", "area": "general", "visibility": "farm"}).status_code == 302
    lead, follower = Task.objects.filter(farm=farm_a).order_by("due_date", "due_time")
    assert (lead.notify_2h, lead.notify_1h, lead.notify_15m) == (False, True, False)
    assert (follower.notify_2h, follower.notify_1h, follower.notify_15m) == (True, False, True)
    assert "🔔" in c.get(f"{U}{s.pk}/preview/?base_date=2026-12-30").content.decode()


def test_bed_or_block_on_sequence_and_tasks(login, users, farm_a, farm_b):
    from garden.models import Bed, Block
    blk, bed = Block.objects.create(farm=farm_a, name="North"), Bed.objects.create(farm=farm_a, name="A-01")
    other = Block.objects.create(farm=farm_b, name="Theirs")
    c = login(users["manager"])
    assert c.post(U + "new/", post_data(bed=bed.pk, block=blk.pk)).status_code == 200      # not both
    assert c.post(U + "new/", post_data(block=other.pk)).status_code == 200                # other farm's block
    assert c.post(U + "new/", post_data(block=blk.pk)).status_code == 302
    s = ReminderSequence.objects.get(farm=farm_a)
    made = instantiate(s, date(2026, 12, 30), users["manager"])
    assert {(t.block_id, t.bed_id) for t in made} == {(blk.pk, None)}                      # followers inherit


def test_reminder_form_bed_or_block(login, users, farm_a):
    from garden.models import Bed, Block
    blk, bed = Block.objects.create(farm=farm_a, name="North"), Bed.objects.create(farm=farm_a, name="A-01")
    c = login(users["helper"])
    base = {"title": "Mow", "due_date": "2026-12-30", "area": "general", "visibility": "farm", "priority": 0,
            "repeat": "none", "status": "planned"}
    assert c.post("/f/farm-a/reminders/new/", {**base, "bed": bed.pk, "block": blk.pk}).status_code == 200
    assert c.post("/f/farm-a/reminders/new/", {**base, "block": blk.pk}).status_code == 302
    assert Task.objects.get(title="Mow").block == blk
    assert "North" in c.get("/f/farm-a/reminders/").content.decode()
