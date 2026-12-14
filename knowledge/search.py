"""Claim search: Postgres full-text + semantic (pgvector), merged with reciprocal rank fusion — the same
approach as library/search.py. Only accepted claims are searchable."""
import logging

from django.conf import settings
from django.contrib.postgres.search import SearchQuery, SearchRank, SearchVector
from django.db.models import F

from library.search import MODES, RRF_K

log = logging.getLogger("knowledge.search")


def keyword(qs, q: str, limit: int = 200) -> list[int]:
    query = SearchQuery(q, config="english", search_type="websearch")
    vec = (SearchVector("statement", weight="A", config="english")
           + SearchVector("mechanism", weight="B", config="english"))
    return list(qs.annotate(sv=vec).filter(sv=query).annotate(rank=SearchRank(F("sv"), query))
                .order_by("-rank").values_list("pk", flat=True)[:limit])


def semantic(qs, q: str, limit: int = 100, max_distance: float = 0.45) -> list[int]:
    if not settings.SEMANTIC_SEARCH or not q.strip():
        return []
    try:
        from pgvector.django import CosineDistance

        from library.embeddings import embed_query
        vec = embed_query(q)
        return list(qs.exclude(embedding=None).annotate(d=CosineDistance("embedding", vec))
                    .filter(d__lt=max_distance).order_by("d").values_list("pk", flat=True)[:limit])
    except Exception as exc:  # noqa: BLE001 — search must never break the page
        log.warning("semantic claim search unavailable: %s", exc)
        return []


def search_claims(qs, q: str, mode: str = "both") -> list[int]:
    """Ordered claim ids from `qs` (already limited to accepted, visible claims)."""
    mode = mode if mode in MODES else "both"
    kw = keyword(qs, q) if mode in ("both", "keyword") else []
    sem = semantic(qs, q) if mode in ("both", "semantic") else []
    scores: dict[int, float] = {}
    for ranked in (kw, sem):
        for rank, pk in enumerate(ranked):
            scores[pk] = scores.get(pk, 0) + 1 / (RRF_K + rank + 1)
    return sorted(scores, key=scores.get, reverse=True)
