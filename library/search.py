"""Search: PostgreSQL full-text (weighted, ranked) + local semantic search (pgvector), merged with
reciprocal rank fusion — the same approach as HealthResearch, moved from SQLite FTS5 to Postgres."""
import logging

from django.conf import settings
from django.contrib.postgres.search import SearchHeadline, SearchQuery, SearchRank, SearchVector
from django.db.models import F, Value
from django.db.models.functions import Coalesce

from .models import Chunk, Item

log = logging.getLogger("library.search")
RRF_K = 60
MODES = ("both", "keyword", "semantic")


def vector_expr():
    return (SearchVector("title", weight="A", config="english")
            + SearchVector("notes", weight="B", config="english")
            + SearchVector("content_text", weight="C", config="english")
            + SearchVector("authors", weight="D", config="english")
            + SearchVector("site_name", weight="D", config="english"))


def index_item(item: Item) -> None:
    Item.objects.filter(pk=item.pk).update(search_vector=vector_expr())


def rebuild() -> int:
    return Item.objects.update(search_vector=vector_expr())


def keyword(qs, q: str, limit: int = 300) -> list[tuple[int, str]]:
    query = SearchQuery(q, config="english", search_type="websearch")
    rows = (qs.filter(search_vector=query)
            .annotate(rank=SearchRank(F("search_vector"), query),
                      snip=SearchHeadline(Coalesce("content_text", Value("")), query, config="english",
                                          start_sel="<mark>", stop_sel="</mark>", max_words=30, min_words=12))
            .order_by("-rank").values_list("pk", "snip")[:limit])
    return list(rows)


def semantic(qs, q: str, limit: int = 100, max_distance: float = 0.42) -> list[int]:
    if not settings.SEMANTIC_SEARCH or not q.strip():
        return []
    try:
        from pgvector.django import CosineDistance

        from .embeddings import embed_query
        vec = embed_query(q)
        rows = (Chunk.objects.filter(item__in=qs)
                .annotate(d=CosineDistance("embedding", vec)).filter(d__lt=max_distance)
                .order_by("d").values_list("item_id", flat=True)[:limit * 3])
        seen, out = set(), []
        for i in rows:
            if i not in seen:
                seen.add(i)
                out.append(i)
        return out[:limit]
    except Exception as exc:  # noqa: BLE001 — search must never break the page
        log.warning("semantic search unavailable: %s", exc)
        return []


def search(qs, q: str, mode: str = "both"):
    """Return (ordered item ids, {id: snippet_html}, info) within queryset `qs`."""
    mode = mode if mode in MODES else "both"
    kw = keyword(qs, q) if mode in ("both", "keyword") else []
    sem = semantic(qs, q) if mode in ("both", "semantic") else []
    scores: dict[int, float] = {}
    for rank, (pk, _) in enumerate(kw):
        scores[pk] = scores.get(pk, 0) + 1 / (RRF_K + rank + 1)
    for rank, pk in enumerate(sem):
        scores[pk] = scores.get(pk, 0) + 1 / (RRF_K + rank + 1)
    ordered = sorted(scores, key=scores.get, reverse=True)
    snippets = {pk: s for pk, s in kw if s and "<mark>" in s}
    return ordered, snippets, {"keyword": len(kw), "semantic": len(sem),
                               "semantic_only": set(sem) - {pk for pk, _ in kw}}
