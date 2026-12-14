"""Phase 7: hypotheses, trials, results, recommendations with reasons, season comparison, agronomist drafts."""
import json
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from agronomist import context
from agronomist.models import ChatSession, LogDraft
from knowledge.models import Claim
from garden.models import Bed, BrixReading, Crop, Harvest, Observation, Planting
from trials import measure
from trials.models import Hypothesis, Recommendation, Trial

from .test_agronomist import beds, keyed  # noqa: F401  (fixtures)
from .test_phase6 import ask, text, tfake, tool_use  # noqa: F401

TODAY = timezone.localdate()


@pytest.fixture
def setup(keyed, users):  # noqa: F811
    claim = Claim.objects.create(farm=None, statement="Kelp foliar raises Brix in tomatoes.", confidence="plausible")
    h = Hypothesis.objects.create(farm=keyed, statement="If I spray kelp, Brix goes up", metric="brix", direction="up",
                                  created_by=users["manager"])
    h.claims.add(claim)
    names = ["T1", "T2", "T3", "C1", "C2", "C3"]
    bs = {n: Bed.objects.create(farm=keyed, name=n, length_ft=50) for n in names}
    t = Trial.objects.create(farm=keyed, hypothesis=h, name="Kelp 2027", start_date=TODAY - timedelta(days=20))
    t.treatment_beds.set([bs["T1"], bs["T2"], bs["T3"]])
    t.control_beds.set([bs["C1"], bs["C2"], bs["C3"]])
    return claim, h, t, bs


def brix(farm, bed, value, days_ago=5):
    BrixReading.objects.create(farm=farm, bed=bed, date=TODAY - timedelta(days=days_ago), brix=Decimal(str(value)))


# ----------------------------------------------------------------------------- results
def test_results_compare_treatment_with_control(keyed, setup):
    claim, h, t, bs = setup
    for n in ("T1", "T2", "T3"):
        brix(keyed, bs[n], 10)
    for n in ("C1", "C2", "C3"):
        brix(keyed, bs[n], 8)
    r = measure.trial_results(t)
    assert r["treatment"]["mean"] == 10 and r["control"]["mean"] == 8 and r["diff"] == 2 and r["toward"] is True
    assert "higher" in r["verdict"][0] and "25%" in r["verdict"][0] and r["enough"]
    assert not any("indication" in v for v in r["verdict"])


def test_results_are_cautious_with_few_beds_or_no_control(keyed, setup):
    claim, h, t, bs = setup
    t.control_beds.clear()
    brix(keyed, bs["T1"], 9)
    brix(keyed, bs["T1"], 7, days_ago=30)  # before the trial
    r = measure.trial_results(t)
    assert r["diff"] == 2 and "before" in r["verdict"][0]
    assert any("indication, not proof" in v and "no control beds" in v for v in r["verdict"])
    assert r["enough"] is False


def test_results_with_no_data_or_opposite_direction(keyed, setup):
    claim, h, t, bs = setup
    assert "No brix records" in measure.trial_results(t)["verdict"][0]
    brix(keyed, bs["T1"], 6)
    brix(keyed, bs["C1"], 9)
    r = measure.trial_results(t)
    assert r["toward"] is False and "opposite" in " ".join(r["verdict"])


def test_yield_metric_converts_units_per_100_feet(keyed):
    bed = Bed.objects.create(farm=keyed, name="Y1", length_ft=50)
    Harvest.objects.create(farm=keyed, bed=bed, date=TODAY, quantity=Decimal("20"), unit="lb")
    Harvest.objects.create(farm=keyed, bed=bed, date=TODAY, quantity=Decimal("160"), unit="oz")
    Harvest.objects.create(farm=keyed, bed=bed, date=TODAY, quantity=Decimal("9"), unit="bunch")  # not convertible
    value, n = measure.bed_value(keyed, bed, "yield", TODAY - timedelta(days=1), TODAY)
    assert value == pytest.approx(60.0) and n == 2  # (20 + 10) lb on a 50 ft bed = 60 lb / 100 ft


def test_season_rows_group_by_year(keyed):
    crop = Crop.objects.create(farm=None, name="Tomato")
    bed = Bed.objects.create(farm=keyed, name="S1", length_ft=100)
    for year, val in ((2026, 6), (2027, 9)):
        Planting.objects.create(farm=keyed, bed=bed, crop=crop, year=year)
        BrixReading.objects.create(farm=keyed, bed=bed, date=date(year, 7, 1), brix=Decimal(val))
    rows = measure.season_rows(keyed, crop)
    assert [r["year"] for r in rows] == [2027, 2026] and rows[0]["brix"] == 9 and rows[1]["brix"] == 6


# ----------------------------------------------------------------------------- pages and permissions
def test_hypothesis_to_outcome_flow_and_claim_evidence(keyed, setup, users, login):
    claim, h, t, bs = setup
    c = login(users["manager"])
    r = c.post("/f/farm-a/trials/new/", {"statement": "If I add kelp, Brix rises", "metric": "brix",
                                          "direction": "up", "claims": [claim.pk]})
    new = Hypothesis.objects.exclude(pk=h.pk).get()
    assert r.url == new.url() and list(new.claims.all()) == [claim]
    c.post(f"{new.url()}trial/new/", {"name": "Run 1", "treatment": [bs["T1"].pk, bs["C1"].pk], "control": [bs["C1"].pk, bs["C2"].pk]})
    t2 = Trial.objects.get(name="Run 1")
    assert set(t2.treatment_beds.all()) == {bs["T1"], bs["C1"]} and set(t2.control_beds.all()) == {bs["C2"]}
    new.refresh_from_db()
    assert new.status == "running"
    assert c.get(t2.url()).status_code == 200 and c.get(new.url()).status_code == 200
    c.post(f"{t2.url()}conclude/", {"outcome": "worked", "outcome_note": "Sweeter"})
    t2.refresh_from_db()
    new.refresh_from_db()
    assert t2.outcome == "worked" and new.status == "concluded"
    page = c.get(f"/f/farm-a/knowledge/?claim={claim.pk}").content.decode()
    assert "worked 1" in page and "Test this on my farm" in page
    c.post(f"{t2.url()}conclude/", {"reopen": "1"})
    new.refresh_from_db()
    assert new.status == "running"


def test_trial_permissions_and_tenancy(keyed, farm_b, setup, users, login):
    claim, h, t, bs = setup
    assert login(users["helper"]).post("/f/farm-a/trials/new/", {"statement": "x"}).status_code == 403
    assert login(users["viewer"]).get(h.url()).status_code == 200
    assert login(users["viewer"]).post(f"{t.url()}conclude/", {"outcome": "worked"}).status_code == 403
    assert login(users["b_owner"]).get(t.url().replace("farm-a", "farm-b")).status_code == 404
    page = login(users["b_owner"]).get("/f/farm-b/trials/").content.decode()
    assert h.statement not in page
    assert login(users["viewer"]).get("/f/farm-a/trials/").status_code == 200
    assert login(users["viewer"]).get("/f/farm-a/trials/seasons/").status_code == 200


def test_recommendation_rating(keyed, setup, users, login):
    claim, h, t, bs = setup
    rec = Recommendation.objects.create(farm=keyed, title="Spray kelp at flowering", ai=True,
                                        reasons=[{"label": "Claim", "url": "/x"}])
    assert "Spray kelp at flowering" in login(users["viewer"]).get("/f/farm-a/trials/recs/").content.decode()
    assert login(users["viewer"]).post(f"/f/farm-a/trials/recs/{rec.pk}/feedback/", {"feedback": "worked"}).status_code == 403
    login(users["helper"]).post(f"/f/farm-a/trials/recs/{rec.pk}/feedback/", {"feedback": "worked", "feedback_note": "Sweeter"})
    rec.refresh_from_db()
    assert rec.feedback == "worked" and rec.status == "done"
    assert "Past recommendation" in context.trials_text(keyed) and "Kelp 2027" in context.trials_text(keyed)


# ----------------------------------------------------------------------------- the agronomist drafts them
def test_agronomist_drafts_recommendation_with_reasons(tfake, keyed, beds, users, login):  # noqa: F811
    claim = Claim.objects.create(farm=None, statement="Kelp foliar raises Brix in tomatoes.", confidence="plausible")
    tfake.replies += [[tool_use("search_claims", query="kelp brix")],
                      lambda reqs: [tool_use("make_recommendation", title="Spray kelp on A-01 at flowering",
                                              body="1 tbsp per gal.", bed="A-01", source_numbers=[_n(reqs[-1])]),
                                    tool_use("create_hypothesis", statement="If I spray kelp on A-01, Brix rises",
                                             metric="brix", direction="up", source_numbers=[_n(reqs[-1])])],
                      "Drafted a recommendation and a hypothesis; check and press Save."]
    s = ask(login(users["manager"]), "What should I do about low Brix on A-01?")
    drafts = {d.kind: d for d in LogDraft.objects.all()}
    assert set(drafts) == {"recommendation", "hypothesis"}
    assert drafts["recommendation"].data["claims"] == [claim.pk] and drafts["recommendation"].data["reasons"][0]["label"].startswith("Claim")
    assert not Recommendation.objects.exists() and not Hypothesis.objects.exists()
    helper = login(users["helper"])
    assert helper.post(f"{s.url()}draft/{drafts['recommendation'].pk}/save/").status_code in (403, 404)
    c = login(users["manager"])
    c.post(f"{s.url()}draft/{drafts['recommendation'].pk}/save/")
    c.post(f"{s.url()}draft/{drafts['hypothesis'].pk}/save/")
    rec, hyp = Recommendation.objects.get(), Hypothesis.objects.get()
    assert rec.ai and rec.bed.name == "A-01" and list(rec.claims.all()) == [claim] and rec.reasons[0]["url"].endswith(f"claim={claim.pk}")
    assert list(hyp.claims.all()) == [claim] and hyp.status == "idea"


def _n(request_body):
    import re
    return int(re.search(r'id=\\"S(\d+)\\"', json.dumps(request_body["messages"][-1])).group(1))


def test_recommendation_needs_a_real_source_and_hypothesis_is_validated(keyed, beds, users):  # noqa: F811
    from agronomist.models import ChatMessage
    from agronomist.tools import ToolBox
    s = ChatSession.objects.create(farm=keyed, owner=users["owner"])
    box = ToolBox(keyed, users["owner"], ChatMessage.objects.create(session=s, role="assistant"), [])
    assert "at least one source" in box("make_recommendation", {"title": "Do it", "source_numbers": [4]})
    assert "at least one source" in box("make_recommendation", {"title": "Do it", "source_numbers": [0]})
    assert "not one of" in box("create_hypothesis", {"statement": "x", "metric": "luck", "direction": "up"})
    assert not LogDraft.objects.exists()


# ----------------------------------------------------------------------------- reminders and charts
def test_trial_end_reminder_follows_the_trial(keyed, setup, client, users):
    from planner.models import Task
    claim, h, t, bs = setup
    client.force_login(users["manager"])
    end = TODAY + timedelta(days=10)
    r = client.post(t.url() + "save/", {"name": t.name, "start_date": t.start_date.isoformat(), "end_date": end.isoformat(),
                                        "treatment": [bs["T1"].pk], "control": [bs["C1"].pk]})
    assert r.status_code == 302
    task = Task.objects.get(farm=keyed, source_key="end")
    assert task.due_date == end and not task.completed and task.source_url() == t.url()
    client.post(t.url() + "save/", {"name": t.name, "start_date": t.start_date.isoformat(), "end_date": (end + timedelta(days=3)).isoformat()})
    assert Task.objects.filter(farm=keyed, source_key="end").count() == 1
    client.post(t.url() + "conclude/", {"outcome": "worked", "outcome_note": "ok"})
    assert not Task.objects.filter(farm=keyed, source_key="end").exists()
    client.post(t.url() + "conclude/", {"reopen": "1"})
    assert Task.objects.filter(farm=keyed, source_key="end").exists()
    client.post(t.url() + "delete/")
    assert not Task.objects.filter(farm=keyed, source_key="end").exists()


def test_trial_and_season_charts(keyed, setup, client, users):
    claim, h, t, bs = setup
    for n, v in (("T1", 10), ("T2", 11), ("C1", 8)):
        brix(keyed, bs[n], v, days_ago=5)
        brix(keyed, bs[n], v + 1, days_ago=2)
    s = measure.trial_series(t)
    assert [x["name"] for x in s] == ["Treatment", "Control"] and len(s[0]["points"]) == 2
    client.force_login(users["manager"])
    html = client.get(t.url()).content.decode()
    assert "<svg" in html and "Treatment" in html
    assert client.get(keyed.base_url + "trials/seasons/").status_code == 200
