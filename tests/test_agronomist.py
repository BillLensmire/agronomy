"""AI Agronomist: Claude is replaced by a mock HTTP transport, so the real SDK builds and parses every
request but nothing leaves the machine."""
import io
import json
from datetime import date, timedelta
from decimal import Decimal

import anthropic
import httpx2 as httpx
import pytest
from django.utils import timezone
from PIL import Image

from agronomist import claude
from agronomist.models import (AIUsage, ChatMessage, ChatSession, LabInterpretation, PhotoDiagnosis, Proposal,
                               RunStatus)
from agronomist.templatetags.ai import ai_md
from core import files
from core.jobs import run_pending
from core.models import Job
from garden.models import Bed, Crop, LabTest, Observation, Planting
from library.models import Item
from library.search import index_item
from planner.models import Board, Task, ensure_defaults

KEY = "sk-ant-test-0123456789abcdefghij"


class FakeClaude:
    """Queue replies; each is a str (text reply), a dict (structured output), or an int (HTTP error status)."""
    def __init__(self):
        self.replies = []
        self.requests = []

    def handler(self, request):
        body = json.loads(request.content)
        self.requests.append(body)
        reply = self.replies.pop(0)
        if isinstance(reply, int):
            return httpx.Response(reply, json={"type": "error", "error": {"type": "authentication_error",
                                                                          "message": "invalid x-api-key"}})
        stop = "end_turn"
        if isinstance(reply, tuple):
            reply, stop = reply
        text = reply if isinstance(reply, str) else json.dumps(reply)
        return httpx.Response(200, headers={"request-id": "req_test"}, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": text}], "stop_reason": stop, "stop_sequence": None,
            "usage": {"input_tokens": 1000, "output_tokens": 500, "cache_read_input_tokens": 2000,
                      "cache_creation_input_tokens": 0}})

    def body_text(self, i=-1):
        return json.dumps(self.requests[i])


@pytest.fixture
def fake(monkeypatch):
    f = FakeClaude()

    def _client(farm):
        if not farm.get_anthropic_key():
            raise claude.NoKeyError("no key")
        return anthropic.Anthropic(api_key=farm.get_anthropic_key(), max_retries=0,
                                   http_client=anthropic.DefaultHttpxClient(transport=httpx.MockTransport(f.handler)))
    monkeypatch.setattr(claude, "_client", _client)
    return f


@pytest.fixture
def keyed(farm_a):
    farm_a.set_anthropic_key(KEY)
    farm_a.save()
    ensure_defaults(farm_a)
    return farm_a


@pytest.fixture
def beds(keyed, farm_b):
    a1 = Bed.objects.create(farm=keyed, name="A-01", length_ft=50)
    a2 = Bed.objects.create(farm=keyed, name="A-02", length_ft=50)
    Bed.objects.create(farm=farm_b, name="SECRET-B1")
    return a1, a2


def task_out(title, beds=(), due="", area="soil"):
    return {"title": title, "notes": "Do it.", "area": area, "due_date": due, "bed_names": list(beds), "priority": 1}


# ----------------------------------------------------------------------------- chat
def test_chat_answer_with_citations_and_usage(fake, keyed, beds, farm_b, users, login):
    for farm, title in ((None, "Calcium and Brix"), (farm_b, "Farm B private notes")):
        index_item(Item.objects.create(farm=farm, title=title, content_text="Calcium raises Brix in tomatoes."))
    c = login(users["helper"])
    r = c.post("/f/farm-a/agronomist/chat/new/", {"q": "How does calcium affect Brix in A-01?"})
    s = ChatSession.objects.get(farm=keyed)
    assert r.url == s.url()
    pending = s.messages.get(role="assistant")
    assert pending.status == RunStatus.PENDING
    assert c.get(s.url() + "?poll=1").status_code == 204
    assert "HX-Refresh" not in c.get(s.url() + "?poll=1")

    fake.replies.append("Calcium moves sugars [S1]. Your bed A-01 shows it [S99].")
    assert run_pending() == 1
    m = ChatMessage.objects.get(pk=pending.pk)
    assert m.status == RunStatus.DONE and "Calcium moves sugars" in m.content
    assert [src["n"] for src in m.sources] == [1]  # [S99] was never given, so it is not a source
    body = fake.body_text()
    assert "Calcium and Brix" in body and "A-01" in body
    assert "SECRET-B1" not in body and "Farm B private" not in body  # nothing from another farm
    assert fake.requests[0]["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert fake.requests[0]["fallbacks"] == "default"
    page = c.get(s.url()).content.decode()
    assert 'class="cite"' in page and "[S99]" in page
    assert c.get(s.url() + "?poll=1")["HX-Refresh"] == "true"
    u = AIUsage.objects.get(farm=keyed)
    assert u.feature == "chat" and u.ok and u.user == users["helper"]
    assert u.cost_usd == Decimal("0.0144")  # 1000×$4 + 500×$20 + 2000×$0.20 per million


def test_chat_follow_up_sends_history(fake, keyed, users, login):
    c = login(users["helper"])
    c.post("/f/farm-a/agronomist/chat/new/", {"q": "First question"})
    fake.replies.append("First answer")
    run_pending()
    s = ChatSession.objects.get()
    c.post(s.url(), {"q": "Second question"})
    fake.replies.append("Second answer")
    run_pending()
    msgs = fake.requests[-1]["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert msgs[0]["content"] == "First question" and msgs[1]["content"] == "First answer"
    assert s.messages.count() == 4


def test_no_key_means_no_call(fake, farm_a, users, login):
    c = login(users["helper"])
    c.post("/f/farm-a/agronomist/chat/new/", {"q": "hello"})
    assert not ChatSession.objects.exists() and not Job.objects.exists()
    assert "no Anthropic API key" in c.get("/f/farm-a/agronomist/").content.decode()


def test_api_error_is_reported_not_retried(fake, keyed, users, login):
    c = login(users["helper"])
    c.post("/f/farm-a/agronomist/chat/new/", {"q": "hello"})
    fake.replies.append(401)
    run_pending()
    m = ChatMessage.objects.get(role="assistant")
    assert m.status == RunStatus.FAILED and "key was rejected" in m.error
    assert Job.objects.get().status == Job.Status.FAILED
    assert not AIUsage.objects.get().ok
    fake.replies.append("Now it works")
    c.post(f"{m.session.url()}m/{m.pk}/retry/")
    run_pending()
    assert ChatMessage.objects.get(pk=m.pk).content == "Now it works"


def test_refusal_is_a_failure(fake, keyed, users, login):
    c = login(users["helper"])
    c.post("/f/farm-a/agronomist/chat/new/", {"q": "hello"})
    fake.replies.append(("", "refusal"))
    run_pending()
    assert "declined" in ChatMessage.objects.get(role="assistant").error


def test_private_chats_and_roles(fake, keyed, users, login):
    s = ChatSession.objects.create(farm=keyed, owner=users["helper"], title="Mine")
    assert login(users["manager"]).get(s.url()).status_code == 404
    s.shared = True
    s.save()
    c = login(users["manager"])
    assert c.get(s.url()).status_code == 200
    assert c.post(s.url(), {"q": "can I add?"}).status_code == 403
    assert login(users["viewer"]).post("/f/farm-a/agronomist/chat/new/", {"q": "hi"}).status_code == 403
    assert login(users["helper"]).get("/f/farm-a/agronomist/plan/").status_code == 403
    assert login(users["helper"]).get("/f/farm-a/agronomist/usage/").status_code == 403
    assert login(users["viewer"]).get("/f/farm-a/agronomist/").status_code == 200


def test_other_farm_cannot_reach_anything(keyed, users, login):
    s = ChatSession.objects.create(farm=keyed, owner=users["owner"], title="A", shared=True)
    p = Proposal.objects.create(farm=keyed, source="plan", title="A plan")
    t = LabTest.objects.create(farm=keyed, sample_date=date.today(), values={"pH": 6})
    li = LabInterpretation.objects.create(farm=keyed, lab_test=t)
    d = PhotoDiagnosis.objects.create(farm=keyed)
    c = login(users["b_owner"])
    for url in (s.url(), p.url(), li.url(), d.url(), "/f/farm-a/agronomist/"):
        assert c.get(url).status_code == 404
    for url in (f"/f/farm-b/agronomist/chat/{s.pk}/", f"/f/farm-b/agronomist/proposals/{p.pk}/",
                f"/f/farm-b/agronomist/lab/{li.pk}/", f"/f/farm-b/agronomist/photos/{d.pk}/"):
        assert c.get(url).status_code == 404
    assert c.post(f"/f/farm-b/agronomist/lab/test/{t.pk}/").status_code == 404
    assert c.post(f"/f/farm-b/agronomist/proposals/{p.pk}/apply/", {"task": []}).status_code == 404


# ----------------------------------------------------------------------------- plans
def test_plan_proposal_then_approve_selected(fake, keyed, beds, users, login):
    Crop.objects.create(farm=None, name="Lettuce", days_to_maturity=50)
    Board.objects.filter(farm=keyed, area="pest").delete()  # this farm has no Pest board
    c = login(users["manager"])
    c.post("/f/farm-a/agronomist/plan/", {"request": "Spring prep", "horizon_weeks": 6})
    p = Proposal.objects.get()
    assert p.run_status == RunStatus.PENDING
    soon = (timezone.localdate() + timedelta(days=7)).isoformat()
    fake.replies.append({
        "title": "Spring prep", "summary_md": "Compost first.",
        "tasks": [task_out("Spread compost", ["A-01", "A-02", "SECRET-B1"], soon),
                  task_out("Broadfork", ["a-01"], soon, area="pest")],
        "plantings": [
            {"bed_name": "A-01", "crop_name": "lettuce", "variety_name": "", "start_indoors_date": "",
             "sow_date": soon, "transplant_date": "", "first_harvest_date": "", "bed_feet": 0, "notes": ""},
            {"bed_name": "A-02", "crop_name": "Dragonfruit", "variety_name": "", "start_indoors_date": "",
             "sow_date": soon, "transplant_date": "", "first_harvest_date": "", "bed_feet": 25, "notes": ""}]})
    run_pending()
    p.refresh_from_db()
    assert p.run_status == RunStatus.DONE and p.title == "Spring prep"
    assert "Dragonfruit" in p.summary  # skipped, and the grower is told
    compost, broadfork = p.tasks.order_by("pk")
    assert {b.name for b in compost.beds.all()} == {"A-01", "A-02"}  # farm B's bed is never matched
    assert "SECRET-B1" in compost.notes
    assert broadfork.area == "general"
    assert p.plantings.count() == 1
    assert Task.objects.filter(farm=keyed).count() == 0  # nothing real yet

    assert login(users["helper"]).post(p.url() + "apply/", {"task": [compost.pk]}).status_code == 403
    c = login(users["manager"])
    c.post(p.url() + "apply/", {"task": [compost.pk], "planting": [p.plantings.get().pk]})
    p.refresh_from_db()
    assert p.status == Proposal.Status.APPLIED
    task = Task.objects.get(farm=keyed, title="Spread compost")
    assert task.bed is None and "A-01, A-02" in task.notes
    assert not Task.objects.filter(title="Broadfork").exists()
    planting = Planting.objects.get(farm=keyed)
    assert planting.crop.name == "Lettuce" and planting.bed.name == "A-01"
    assert Task.objects.filter(farm=keyed, title__startswith="Direct sow").exists()  # planting dates → reminders
    c.post(p.url() + "apply/", {"task": [broadfork.pk]})  # a second approval does nothing
    assert not Task.objects.filter(title="Broadfork").exists()


def test_discard(fake, keyed, users, login):
    p = Proposal.objects.create(farm=keyed, source="plan", title="x")
    login(users["manager"]).post(p.url() + "discard/")
    p.refresh_from_db()
    assert p.status == Proposal.Status.DISCARDED


# ----------------------------------------------------------------------------- lab tests
def test_lab_report_is_read_then_interpreted(fake, keyed, beds, users, login):
    pdf = files.save_bytes(b"%PDF-1.4 fake report", "logan.pdf", keyed, mime="application/pdf")
    t = LabTest.objects.create(farm=keyed, sample_date=date.today(), report=pdf)
    t.beds.set([beds[0]])
    c = login(users["manager"])
    r = c.post(f"/f/farm-a/agronomist/lab/test/{t.pk}/")
    li = LabInterpretation.objects.get()
    assert r.url == li.url()
    fake.replies += [
        {"lab": "Logan Labs", "sample_date": "", "test_type": "soil", "leaf": "",
         "values": [{"name": "pH", "value": 7.4, "text": "", "unit": ""},
                    {"name": "Ca sat %", "value": 78.2, "text": "", "unit": "%"},
                    {"name": "Texture", "value": None, "text": "silt loam", "unit": ""}], "notes": ""},
        {"summary_md": "## High calcium, low magnesium", "findings": [
            {"nutrient": "Ca:Mg", "status": "imbalance", "detail": "Ca 78 %"}],
         "tasks": [task_out("Apply Epsom-free Mg source", ["A-01"])]}]
    run_pending()
    li.refresh_from_db()
    t.refresh_from_db()
    assert li.status == RunStatus.DONE
    assert t.values == {"pH": 7.4, "Ca sat %": 78.2, "Texture": "silt loam"} and t.lab == "Logan Labs"
    assert "High calcium" in t.interpretation
    assert fake.requests[0]["messages"][0]["content"][0]["type"] == "document"
    assert "Ca sat %: 78.2" in fake.body_text(1)
    assert li.proposal.tasks.get().beds.get() == beds[0]
    assert "imbalance" in c.get(li.url()).content.decode()
    assert AIUsage.objects.filter(feature="lab").count() == 2


def test_lab_without_results_is_refused(keyed, users, login):
    t = LabTest.objects.create(farm=keyed, sample_date=date.today())
    login(users["manager"]).post(f"/f/farm-a/agronomist/lab/test/{t.pk}/")
    assert not LabInterpretation.objects.exists()


# ----------------------------------------------------------------------------- photos
def _png():
    buf = io.BytesIO()
    Image.new("RGB", (2400, 1600), (40, 160, 60)).save(buf, "PNG")
    buf.seek(0)
    buf.name = "leaf.png"
    return buf


def test_photo_diagnosis_and_observation(fake, keyed, beds, users, login):
    c = login(users["helper"])
    r = c.post("/f/farm-a/agronomist/photos/new/", {"bed": beds[0].pk, "question": "yellow leaves",
                                                    "photos": [_png()]})
    d = PhotoDiagnosis.objects.get()
    assert r.url == d.url()
    fake.replies.append({"summary_md": "Looks like **magnesium** deficiency.", "pyramid_level": 1,
                         "issues": [{"name": "Magnesium deficiency", "kind": "nutrient", "likelihood": "high",
                                     "evidence": "interveinal chlorosis on old leaves", "what_to_check": "sap test"}],
                         "tasks": [task_out("Sap test A-01", ["A-01"], area="crops")]})
    run_pending()
    d.refresh_from_db()
    assert d.status == RunStatus.DONE and d.pyramid_level == 1 and d.proposal.tasks.count() == 1
    img = fake.requests[0]["messages"][0]["content"][0]
    assert img["type"] == "image" and img["source"]["media_type"] == "image/jpeg"
    c.post(d.url() + "observe/")
    obs = Observation.objects.get(farm=keyed)
    assert obs.bed == beds[0] and obs.pyramid_level == 1 and obs.photos.count() == 1


def test_photo_needs_an_image(keyed, users, login):
    login(users["helper"]).post("/f/farm-a/agronomist/photos/new/", {"question": "?"})
    assert not PhotoDiagnosis.objects.exists()


# ----------------------------------------------------------------------------- safety and keys
def test_ai_markdown_is_escaped():
    html = ai_md('Hi <script>alert(1)</script> [x](javascript:alert(1)) [ok](https://example.com) **b**')
    assert "<script>" not in html and "javascript:" not in html
    assert 'href="https://example.com"' in html and "<strong>b</strong>" in html


def test_key_is_never_shown(keyed, users, login):
    page = login(users["owner"]).get("/f/farm-a/settings/").content.decode()
    assert KEY not in page and KEY[:7] in page
    assert KEY not in keyed.anthropic_key_enc


def test_cost_prices():
    assert claude.cost("claude-opus-5-5", {"input": 1_000_000, "output": 1_000_000}) == Decimal("24.0000")
    assert claude.cost("unknown-model", {"output": 1_000_000}) == Decimal("20.0000")


def test_every_page_renders(fake, keyed, beds, users, login):
    c = login(users["owner"])
    c.post("/f/farm-a/agronomist/chat/new/", {"q": "hi"})
    c.post("/f/farm-a/agronomist/plan/", {"request": "Fall", "horizon_weeks": 4})
    c.post("/f/farm-a/agronomist/photos/new/", {"bed": beds[0].pk, "photos": [_png()]})
    t = LabTest.objects.create(farm=keyed, sample_date=date.today(), values={"pH": 6.1})
    c.post(f"/f/farm-a/agronomist/lab/test/{t.pk}/")
    busy = [ChatSession.objects.get().url(), Proposal.objects.get().url(), PhotoDiagnosis.objects.get().url(),
            LabInterpretation.objects.get().url()]
    for url in busy:
        r = c.get(url)
        assert r.status_code == 200 and "?poll=1" in r.content.decode(), url
    fake.replies += ["Answer", {"title": "Fall", "summary_md": "s", "tasks": [task_out("Sow rye", ["A-01"])],
                                "plantings": []},
                     {"summary_md": "s", "issues": [], "pyramid_level": 0, "tasks": []},
                     {"summary_md": "s", "findings": [], "tasks": [task_out("Lime", ["A-02"])]}]
    run_pending()
    for url in busy + ["/f/farm-a/agronomist/", "/f/farm-a/agronomist/plan/", "/f/farm-a/agronomist/proposals/",
                       "/f/farm-a/agronomist/photos/new/", "/f/farm-a/agronomist/usage/",
                       f"/f/farm-a/garden/lab-tests/{t.pk}/edit/", f"/f/farm-a/garden/beds/{beds[0].pk}/", "/f/farm-a/"]:
        r = c.get(url)
        assert r.status_code == 200, url
        assert "?poll=1" not in r.content.decode(), url
    assert "Interpret with AI" in c.get(f"/f/farm-a/garden/lab-tests/{t.pk}/edit/").content.decode()
