"""Phase 6: the agronomist's tools (lookups + drafted records), confirm-to-save, unified search, voice/log entry points."""
import json
import re
from datetime import timedelta

import anthropic
import httpx2 as httpx
import pytest
from django.utils import timezone

from agronomist import claude
from agronomist.models import ChatMessage, ChatSession, LogDraft
from agronomist.tools import ToolBox
from core.jobs import run_pending
from garden.models import Bed, BrixReading, Harvest, Observation
from knowledge.models import Claim
from library.models import Item
from library.search import index_item
from planner.models import Task

from .test_agronomist import KEY, FakeClaude, beds, keyed  # noqa: F401  (fixtures)


def tool_use(name, **args):
    return {"type": "tool_use", "id": f"toolu_{name}_{len(args)}", "name": name, "input": args}


def text(t):
    return {"type": "text", "text": t}


class ToolFake(FakeClaude):
    """Replies may also be a list of content blocks, or a function of the requests so far returning text."""
    def handler(self, request):
        nxt = self.replies[0]
        if not (callable(nxt) or isinstance(nxt, list)):
            return super().handler(request)
        self.requests.append(json.loads(request.content))
        self.replies.pop(0)
        blocks = nxt(self.requests) if callable(nxt) else nxt
        if isinstance(blocks, str):
            blocks = [text(blocks)]
        stop = "tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn"
        return httpx.Response(200, headers={"request-id": "req_t"}, json={
            "id": "msg_t", "type": "message", "role": "assistant", "model": "claude-opus-5-5", "content": blocks,
            "stop_reason": stop, "stop_sequence": None,
            "usage": {"input_tokens": 100, "output_tokens": 50, "cache_read_input_tokens": 0,
                      "cache_creation_input_tokens": 0}})


@pytest.fixture
def tfake(monkeypatch):
    f = ToolFake()

    def _client(farm):
        return anthropic.Anthropic(api_key=KEY, max_retries=0, http_client=anthropic.DefaultHttpxClient(
            transport=httpx.MockTransport(f.handler)))
    monkeypatch.setattr(claude, "_client", _client)
    return f


def ask(client, q="Bed A-01 Brix 9 on the new leaf, some leaf curl"):
    client.post("/f/farm-a/agronomist/chat/new/", {"q": q})
    run_pending()
    return ChatSession.objects.latest("pk")


# ----------------------------------------------------------------------------- drafting records
def test_spoken_log_becomes_drafts_that_save_only_on_confirm(tfake, keyed, beds, users, login):  # noqa: F811
    tfake.replies += [
        [tool_use("log_brix", bed="A-01", brix=9, tissue="new leaf"),
         tool_use("log_observation", bed="A-01", disease_pressure=2, diseases_seen="leaf curl")],
        "I've drafted both below; check them and press Save. Leaf curl with 9° Brix can point to calcium.",
    ]
    c = login(users["helper"])
    s = ask(c)
    drafts = list(LogDraft.objects.order_by("pk"))
    assert [d.kind for d in drafts] == ["brix", "observation"] and all(d.status == "pending" for d in drafts)
    assert not BrixReading.objects.exists() and not Observation.objects.exists()  # nothing real yet
    result = json.dumps(tfake.requests[1]["messages"][-1])
    assert "NOT saved" in result and "tools" in tfake.requests[0]
    page = c.get(s.url()).content.decode()
    assert "Brix 9.0° on A-01" in page and "/draft/%d/save/" % drafts[0].pk in page
    c.post(f"{s.url()}draft/{drafts[0].pk}/save/")
    b = BrixReading.objects.get()
    assert str(b.brix) == "9.0" and b.bed.name == "A-01" and b.tissue == "new leaf"
    drafts[0].refresh_from_db()
    assert drafts[0].status == "saved" and drafts[0].saved_by == users["helper"]
    assert c.post(f"{s.url()}draft/{drafts[0].pk}/save/").status_code == 404  # can't save twice
    c.post(f"{s.url()}draft/{drafts[1].pk}/discard/")
    assert not Observation.objects.exists()


def test_only_owner_helper_can_save_drafts(tfake, keyed, beds, users, login):  # noqa: F811
    tfake.replies += [[tool_use("log_harvest", bed="A-02", quantity=12, unit="lb")], "Drafted."]
    s = ask(login(users["helper"]))
    d = LogDraft.objects.get()
    url = f"{s.url()}draft/{d.pk}/save/"
    assert login(users["viewer"]).post(url).status_code == 403
    assert login(users["manager"]).post(url).status_code == 404  # private chat: not theirs
    assert not Harvest.objects.exists()
    login(users["helper"]).post(url)
    assert Harvest.objects.get().quantity == 12


def test_tool_input_is_validated(tfake, keyed, beds, farm_b, users):  # noqa: F811
    s = ChatSession.objects.create(farm=keyed, owner=users["owner"])
    m = ChatMessage.objects.create(session=s, role="assistant")
    box = ToolBox(keyed, users["owner"], m, [])
    assert "No bed named 'SECRET-B1'" in box("log_brix", {"bed": "SECRET-B1", "brix": 9})  # other farm's bed
    assert "between 0 and 40" in box("log_brix", {"bed": "A-01", "brix": 90})
    future = (timezone.localdate() + timedelta(days=3)).isoformat()
    assert "future" in box("log_brix", {"bed": "A-01", "brix": 9, "date": future})
    assert "vigor must be 1-5" in box("log_observation", {"bed": "A-01", "vigor": 9})
    assert "unit must be" in box("log_harvest", {"bed": "A-01", "quantity": 3, "unit": "tons"})
    assert "not valid" in box("log_brix", {"bed": "A-01", "brix": 9, "bogus": 1})
    assert "Unknown tool" in box("drop_tables", {})
    assert not LogDraft.objects.exists()
    assert "SECRET" not in box("log_brix", {"bed": "nope", "brix": 9})  # bed list never leaks another farm


# ----------------------------------------------------------------------------- lookups become citable sources
def test_lookup_tool_results_are_citable_sources(tfake, keyed, beds, users, login):  # noqa: F811
    Claim.objects.create(farm=None, statement="Zinc is needed for auxin synthesis.", mechanism="Tryptophan route.",
                         confidence="established")

    def final(reqs):
        n = re.search(r'id=\\"S(\d+)\\"', json.dumps(reqs[-1]["messages"][-1])).group(1)
        return f"Zinc matters here [S{n}]."
    tfake.replies += [[tool_use("search_claims", query="zinc auxin")], final]
    c = login(users["helper"])
    s = ask(c, "Why are my new leaves small?")
    msg = s.messages.get(role="assistant")
    assert msg.status == "done" and "Zinc matters" in msg.content
    assert any(r["label"].startswith("Claim") and "Zinc" in r["label"] for r in msg.sources)


def test_claude_error_inside_tool_loop_is_reported(tfake, keyed, beds, users, login):  # noqa: F811
    tfake.replies += [[tool_use("get_bed_history", bed="A-01")], 429]
    s = ask(login(users["helper"]))
    assert s.messages.get(role="assistant").status == "failed"


# ----------------------------------------------------------------------------- unified search
def test_unified_search_covers_records_and_respects_privacy(keyed, farm_b, beds, users, login):  # noqa: F811
    a1 = beds[0]
    Observation.objects.create(farm=keyed, bed=a1, date=timezone.localdate(), notes="Marigold roots showed galls")
    Observation.objects.create(farm=farm_b, bed=Bed.objects.get(name="SECRET-B1"), date=timezone.localdate(),
                               notes="Marigold secret of farm B")
    Task.objects.create(farm=keyed, title="Marigold cover crop shared", owner=users["owner"], visibility="farm")
    Task.objects.create(farm=keyed, title="Marigold private reminder", owner=users["owner"], visibility="private")
    it = Item.objects.create(farm=None, title="Marigolds and nematodes", content_text="Marigold suppresses nematodes.")
    index_item(it)
    Claim.objects.create(farm=None, statement="Marigold roots release thiophenes toxic to nematodes.")
    claim_drafted = Claim.objects.create(farm=None, statement="Marigold draft idea", status="draft")
    c = login(users["helper"])
    page = c.get("/f/farm-a/search/?q=marigold").content.decode()
    for expected in ("Marigolds and nematodes", "thiophenes", "galls", "cover crop shared"):
        assert expected in page, expected
    for hidden in ("secret of farm B", "private reminder", claim_drafted.statement):
        assert hidden not in page, hidden
    assert "private reminder" in login(users["owner"]).get("/f/farm-a/search/?q=marigold").content.decode()
    assert c.get("/f/farm-a/search/").status_code == 200


def test_search_page_escapes_html_in_snippets(keyed, users, login):
    it = Item.objects.create(farm=keyed, title="X", content_text="spray <script>alert(1)</script> neem oil plenty")
    index_item(it)
    page = login(users["owner"]).get("/f/farm-a/search/?q=neem").content.decode()
    assert "<script>alert" not in page and "<mark>neem</mark>" in page


# ----------------------------------------------------------------------------- entry points
def test_save_answer_to_library_and_entry_points(tfake, keyed, beds, users, login):  # noqa: F811
    tfake.replies.append("Add compost and watch the Brix.")
    c = login(users["manager"])
    s = ask(c, "How do I raise Brix?")
    m = s.messages.get(role="assistant")
    c.post(f"{s.url()}m/{m.pk}/note/")
    note = Item.objects.get(farm=keyed)
    assert note.title == "How do I raise Brix?" and "Add compost" in note.notes and "AI-written" in note.notes
    assert "Just say it" in c.get("/f/farm-a/garden/log/").content.decode()
    claim = Claim.objects.create(farm=keyed, statement="Boron moves calcium.")
    assert "Teach me this" in c.get(f"/f/farm-a/knowledge/?claim={claim.pk}").content.decode()
    assert "Just say it" not in login(users["viewer"]).get("/f/farm-a/garden/log/").content.decode()
