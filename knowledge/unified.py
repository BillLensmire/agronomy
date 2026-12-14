"""One search over everything a farm has written down: library, claims, observations, bed and lab notes,
harvest notes, tasks and the agronomist's earlier answers. Each section is limited to this farm (plus Core)."""
from django.contrib.postgres.search import SearchQuery, SearchRank, SearchVector
from django.db.models import F, Q
from django.utils.html import escape
from django.utils.safestring import mark_safe

from agronomist.models import ChatMessage, ChatSession
from garden.models import Bed, FieldTest, Harvest, LabTest, Observation
from library.models import Item
from library.search import search as library_search
from planner.models import Task

from .models import Claim
from .search import search_claims

LIMIT = 8


def _snippet(html: str):
    """A search headline: everything escaped except the <mark> highlights."""
    return mark_safe(escape(html).replace("&lt;mark&gt;", "<mark>").replace("&lt;/mark&gt;", "</mark>"))


def _fts(qs, fields, q):
    query = SearchQuery(q, config="english", search_type="websearch")
    vec = SearchVector(*fields, config="english")
    return qs.annotate(sv=vec).filter(sv=query).annotate(rank=SearchRank(F("sv"), query)).order_by("-rank")[:LIMIT]


def search_everything(request, q: str, mode: str = "both") -> list[dict]:
    """[{key, title, icon, rows: [{title, text, url, meta}]}] — empty sections are left out."""
    farm, fb = request.farm, request.farm.base_url
    sections = []

    def add(key, title, icon, rows):
        rows = list(rows)
        if rows:
            sections.append({"key": key, "title": title, "icon": icon, "rows": rows})

    items = Item.objects.visible_to(farm)
    ids, snippets, _ = library_search(items, q, mode)
    found = Item.objects.in_bulk(ids[:LIMIT])
    add("library", "Library", "📚", ({"title": found[i].display_title, "text": _snippet(snippets.get(i, "")), "safe": i in snippets,
                                      "url": f"{fb}library/?item={i}",
                                      "meta": "Core" if found[i].farm_id is None else "My farm"} for i in ids[:LIMIT] if i in found))

    claims_qs = Claim.objects.visible_to(farm).filter(status=Claim.Status.ACCEPTED)
    cids = search_claims(claims_qs, q, mode)[:LIMIT]
    cfound = Claim.objects.in_bulk(cids)
    add("claims", "Claims", "🧠", ({"title": cfound[i].statement, "text": cfound[i].mechanism, "url": f"{fb}knowledge/?claim={i}",
                                    "meta": cfound[i].get_confidence_display()} for i in cids if i in cfound))

    if mode == "semantic":  # meaning-only mode covers library and claims; the rest are word searches
        return sections

    obs = Observation.objects.for_farm(farm).select_related("bed")
    add("observations", "Observations", "👀", ({"title": f"{o.bed.name} · {o.date}", "text": o.notes or o.pests_seen or o.diseases_seen,
                                                "url": f"{fb}garden/beds/{o.bed_id}/", "meta": "observation"}
                                               for o in _fts(obs, ["notes", "pests_seen", "diseases_seen"], q)))
    beds = Bed.objects.for_farm(farm).filter(Q(name__icontains=q) | Q(notes__icontains=q))[:LIMIT]
    add("beds", "Beds", "🛏️", ({"title": b.name, "text": b.notes, "url": f"{fb}garden/beds/{b.pk}/", "meta": "bed"} for b in beds))
    labs = LabTest.objects.for_farm(farm)
    add("labs", "Lab tests", "🔬", ({"title": f"{t.get_type_display()} · {t.sample_date}", "text": t.interpretation,
                                     "url": f"{fb}garden/lab-tests/{t.pk}/edit/", "meta": t.lab} for t in _fts(labs, ["interpretation", "lab"], q)))
    ft = FieldTest.objects.for_farm(farm).select_related("bed")
    add("fieldtests", "Field tests", "🌡️", ({"title": f"{t.bed.name} · {t.date}", "text": t.notes,
                                              "url": f"{fb}garden/beds/{t.bed_id}/", "meta": "field test"}
                                             for t in _fts(ft, ["notes", "smell"], q)))
    hv = Harvest.objects.for_farm(farm).select_related("bed")
    add("harvests", "Harvests", "🧺", ({"title": f"{h.bed.name} · {h.date} · {h.quantity:g} {h.unit}", "text": h.notes,
                                        "url": f"{fb}garden/beds/{h.bed_id}/", "meta": "harvest"} for h in _fts(hv, ["notes"], q)))
    tasks = Task.objects.visible_to(farm, request.user)  # never another person's private reminders
    add("tasks", "Tasks", "✅", ({"title": t.title, "text": t.notes, "url": f"{fb}reminders/", "meta": "task"}
                                for t in _fts(tasks, ["title", "notes"], q)))
    mine = ChatSession.visible_to(farm, request.user)
    chats = ChatMessage.objects.filter(session__in=mine, role=ChatMessage.Role.ASSISTANT, status="done")
    add("chats", "Agronomist answers", "🧑‍🌾", ({"title": m.session.title or "Chat", "text": m.content,
                                                  "url": m.session.url(), "meta": "chat"}
                                                 for m in _fts(chats.select_related("session"), ["content"], q)))
    return sections
