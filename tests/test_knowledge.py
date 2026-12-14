"""Claims: extraction (Claude mocked), draft review, tenancy, Core vs farm permissions, search, chat context."""
import pytest

from accounts.models import Membership, Role

from agronomist import context
from agronomist.models import AIUsage
from core.jobs import run_pending
from knowledge import services
from knowledge.models import Claim, ClaimLink, ClaimSource, Confidence, ExtractionRun
from knowledge.search import search_claims
from library.models import Item

from .test_agronomist import KEY, fake, keyed  # noqa: F401  (fixtures)

PASSAGE = ("Calcium moves through the plant only in the xylem, carried by the transpiration stream, so fast-growing "
           "fruit that transpire little receive too little of it. Boron is needed for calcium to be used in the "
           "cell wall. ")
TEXT = PASSAGE * 3


@pytest.fixture
def item(keyed):  # noqa: F811
    return Item.objects.create(farm=keyed, title="Calcium transport", content_text=TEXT)


def reply(**over):
    c = {"statement": "Calcium moves only in the xylem, so low-transpiring fruit get little.",
         "mechanism": "Xylem flow follows transpiration.", "quote": PASSAGE.split(", so")[0],
         "topic": "uptake", "crop": "", "confidence": "established", "confidence_note": "textbook plant physiology"}
    return {"claims": [{**c, **over}]}


def extract(client, user, item_pk):
    r = client.post(f"/f/farm-a/knowledge/extract/{item_pk}/")
    run_pending()
    return r


# ----------------------------------------------------------------------------- extraction
def test_quote_check_ignores_case_and_punctuation():
    assert services.quote_in_text("calcium moves through the plant ONLY in the xylem", TEXT)
    assert not services.quote_in_text("calcium moves through phloem", TEXT)
    assert not services.quote_in_text("short", TEXT)


def test_extraction_creates_drafts_with_verified_quote(fake, keyed, item, users, login):
    fake.replies.append({"claims": reply()["claims"] + reply(
        statement="Boron is a fungicide.", quote="Boron kills every fungus in the soil within a day")["claims"]})
    extract(login(users["manager"]), users["manager"], item.pk)
    run = ExtractionRun.objects.get()
    assert run.status == "done" and run.claims_found == 2
    good, bad = Claim.objects.order_by("id")
    assert good.status == Claim.Status.DRAFT and good.farm == keyed and good.ai_confidence == "established"
    assert good.confidence == Confidence.UNRATED  # a person rates it; Claude only suggests
    assert good.sources.get().quote_verified and not bad.sources.get().quote_verified
    assert AIUsage.objects.get(feature="claims").ok


def test_extraction_skips_duplicates_and_short_items(fake, keyed, item, users, login):
    c = login(users["manager"])
    fake.replies += [reply(), reply()]
    extract(c, users["manager"], item.pk)
    extract(c, users["manager"], item.pk)
    assert Claim.objects.count() == 1
    short = Item.objects.create(farm=keyed, title="tiny", content_text="too short")
    extract(c, users["manager"], short.pk)
    assert ExtractionRun.objects.get(item=short).status == "failed"


def test_helper_cannot_extract_and_only_curators_extract_core(fake, keyed, farm_b, item, users, login):
    assert login(users["helper"]).post(f"/f/farm-a/knowledge/extract/{item.pk}/").status_code == 403
    core = Item.objects.create(farm=None, title="Core paper", content_text=TEXT)
    assert login(users["manager"]).post(f"/f/farm-a/knowledge/extract/{core.pk}/").status_code == 403
    Membership.objects.filter(user=users["curator"]).update(role=Role.MANAGER)  # curators write Core as farm managers
    farm_b.set_anthropic_key(KEY)  # the curator's own farm pays
    farm_b.save()
    fake.replies.append(reply())
    login(users["curator"]).post(f"/f/farm-b/knowledge/extract/{core.pk}/")
    run_pending()
    draft = Claim.objects.get()
    assert draft.farm_id is None and draft.status == "draft" and ExtractionRun.objects.get().farm == farm_b
    # a Core draft is invisible to ordinary farm members
    assert login(users["manager"]).get(f"/f/farm-a/knowledge/?claim={draft.pk}").context["claim"] is None


def test_claude_error_is_shown_not_retried(fake, keyed, item, users, login):
    fake.replies.append(401)
    extract(login(users["manager"]), users["manager"], item.pk)
    run = ExtractionRun.objects.get()
    assert run.status == "failed" and "rejected" in run.error
    assert Claim.objects.count() == 0


# ----------------------------------------------------------------------------- review and visibility
def test_drafts_hidden_until_accepted(fake, keyed, item, users, login):
    fake.replies.append(reply())
    extract(login(users["manager"]), users["manager"], item.pk)
    claim = Claim.objects.get()
    assert claim.statement[:20] not in login(users["viewer"]).get("/f/farm-a/knowledge/").content.decode()
    assert login(users["viewer"]).get(f"/f/farm-a/knowledge/?claim={claim.pk}").context["claim"] is None
    assert claim.statement[:20] in login(users["manager"]).get("/f/farm-a/knowledge/?view=draft").content.decode()
    assert search_claims(Claim.objects.filter(status="accepted"), "calcium xylem") == []
    login(users["manager"]).post(f"/f/farm-a/knowledge/{claim.pk}/accept/", {"use_ai": "1"})
    claim.refresh_from_db()
    assert claim.status == "accepted" and claim.confidence == "established"
    assert search_claims(Claim.objects.filter(status="accepted"), "calcium xylem", "keyword") == [claim.pk]


def test_reject_deletes_draft_and_accept_all(fake, keyed, item, users, login):
    c = login(users["manager"])
    fake.replies.append({"claims": reply()["claims"] + reply(statement="Boron helps calcium enter cell walls.")["claims"]})
    extract(c, users["manager"], item.pk)
    first = Claim.objects.order_by("id").first()
    c.post(f"/f/farm-a/knowledge/{first.pk}/accept/", {"action": "reject"})
    assert Claim.objects.count() == 1
    c.post(f"/f/farm-a/knowledge/accept-all/{item.pk}/")
    assert Claim.objects.get().status == "accepted"


def test_ai_rating_never_overwrites_person_until_accepted(keyed, users, login):
    claim = Claim.objects.create(farm=keyed, statement="x claim", confidence="plausible", ai_confidence="established")
    assert claim.ai_suggestion_open and claim.confidence == "plausible"
    login(users["manager"]).post(f"/f/farm-a/knowledge/{claim.pk}/accept-ai/")
    claim.refresh_from_db()
    assert claim.confidence == "established" and not claim.ai_suggestion_open


# ----------------------------------------------------------------------------- tenancy and Core
def test_farms_cannot_see_each_others_claims(keyed, farm_b, users, login):
    mine = Claim.objects.create(farm=keyed, statement="Farm A secret claim")
    theirs = Claim.objects.create(farm=farm_b, statement="Farm B secret claim")
    c = login(users["owner"])
    body = c.get("/f/farm-a/knowledge/").content.decode()
    assert "Farm A secret" in body and "Farm B secret" not in body
    assert c.get(f"/f/farm-a/knowledge/?claim={theirs.pk}").context["claim"] is None
    assert c.post(f"/f/farm-a/knowledge/{theirs.pk}/save/", {"statement": "hacked"}).status_code == 404
    theirs.refresh_from_db()
    assert theirs.statement == "Farm B secret claim" and mine.pk


def test_core_claims_curators_write_everyone_reads(keyed, farm_b, users, login):
    Membership.objects.filter(user=users["curator"]).update(role=Role.MANAGER)
    r = login(users["manager"]).post("/f/farm-a/knowledge/new/", {"statement": "Core attempt", "to_core": "1"})
    assert r.status_code == 403
    login(users["curator"]).post("/f/farm-b/knowledge/new/", {"statement": "Curated claim", "to_core": "1"})
    core = Claim.objects.get(statement="Curated claim")
    assert core.farm_id is None
    assert "Curated claim" in login(users["viewer"]).get("/f/farm-a/knowledge/").content.decode()
    assert login(users["manager"]).post(f"/f/farm-a/knowledge/{core.pk}/save/", {"statement": "x"}).status_code == 403
    assert login(users["curator"]).post(f"/f/farm-b/knowledge/{core.pk}/save/",
                                        {"statement": "Curated v2", "confidence": "plausible"}).status_code == 302
    core.refresh_from_db()
    assert core.statement == "Curated v2" and core.version == 2


def test_copy_core_claim_to_farm(keyed, item, users, login):
    core = Claim.objects.create(farm=None, statement="Core claim", confidence="established")
    ClaimSource.objects.create(claim=core, item=item, quote="q")
    login(users["manager"]).post(f"/f/farm-a/knowledge/{core.pk}/copy/")
    mine = Claim.objects.get(farm=keyed)
    assert mine.copied_from == core and mine.sources.count() == 1 and mine.confidence == "established"


def test_helper_cannot_edit_and_links(keyed, users, login):
    a = Claim.objects.create(farm=keyed, statement="Claim A")
    b = Claim.objects.create(farm=keyed, statement="Claim B")
    assert login(users["helper"]).post(f"/f/farm-a/knowledge/{a.pk}/save/", {"statement": "no"}).status_code == 403
    login(users["manager"]).post(f"/f/farm-a/knowledge/{a.pk}/link/", {"to": b.pk, "relation": "causes"})
    assert ClaimLink.objects.get().relation == "causes"
    assert login(users["viewer"]).get(f"/f/farm-a/knowledge/?claim={a.pk}").status_code == 200


# ----------------------------------------------------------------------------- the chat uses claims
def test_chat_context_includes_accepted_claims_only(keyed, farm_b, users):
    Claim.objects.create(farm=None, statement="Calcium moves only in the xylem", mechanism="Transpiration pull",
                         confidence="established")
    Claim.objects.create(farm=None, statement="Calcium draft idea", status="draft")
    Claim.objects.create(farm=farm_b, statement="Calcium secret of farm B")
    labels = [s.label for s in context.chat_sources(keyed, users["owner"], "why is calcium low in my fruit?")]
    assert any("xylem" in label for label in labels)
    assert not any("draft idea" in label or "farm B" in label for label in labels)
    text = next(s for s in context.chat_sources(keyed, users["owner"], "calcium xylem") if "xylem" in s.label).text
    assert "Mechanism: Transpiration pull" in text and "Established" in text


def test_pages_render_with_sources_links_and_item_section(fake, keyed, item, users, login):
    fake.replies.append(reply())
    c = login(users["manager"])
    extract(c, users["manager"], item.pk)
    page = c.get(f"/f/farm-a/library/?item={item.pk}").content.decode()
    assert "Claims from this item" in page and "Accept all 1 draft" in page
    c.post(f"/f/farm-a/knowledge/accept-all/{item.pk}/")
    claim = Claim.objects.get()
    other = Claim.objects.create(farm=keyed, statement="Boron helps calcium enter the cell wall.")
    c.post(f"/f/farm-a/knowledge/{claim.pk}/link/", {"to": other.pk, "relation": "requires"})
    c.post(f"/f/farm-a/knowledge/{claim.pk}/source/", {"item": item.pk, "quote": "Boron is needed for calcium"})
    body = c.get(f"/f/farm-a/knowledge/?claim={claim.pk}&edit=1").content.decode()
    assert "quote found" in body and "Boron helps calcium" in body and "Claude suggests" in body
    assert "Calcium transport" in body
    assert c.get("/f/farm-a/knowledge/?q=calcium").status_code == 200
    assert c.get("/help/knowledge/").status_code == 200
