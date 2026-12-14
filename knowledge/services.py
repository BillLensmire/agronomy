"""Claim extraction (Claude, in the background worker), embeddings, copying and quote checking."""
import logging
import re

from django.db import transaction

from agronomist import claude
from agronomist.models import Feature, RunStatus
from core.jobs import PermanentError, enqueue, handler
from library.embeddings import get_model, item_text

from . import prompts
from .models import Claim, ClaimSource, ExtractionRun

log = logging.getLogger("knowledge")
MAX_CHARS = 90_000  # about 22k tokens sent to Claude per item
MAX_DRAFTS = 15


def _norm(s: str) -> str:
    return re.sub(r"\W+", " ", (s or "").lower()).strip()


def quote_in_text(quote: str, text: str) -> bool:
    """True when the quote appears in the text, ignoring case, punctuation and whitespace differences."""
    q = _norm(quote)
    return len(q) >= 15 and q in _norm(text)


def queue_embed(claim: Claim) -> None:
    enqueue("knowledge.embed", pk=claim.pk)


def embed_claim(claim: Claim) -> None:
    text = f"{claim.statement}\n{claim.mechanism}".strip()
    vec = list(map(float, next(iter(get_model().passage_embed([text])))))
    Claim.objects.filter(pk=claim.pk).update(embedding=vec)


@handler("knowledge.embed")
def _embed_job(job):
    claim = Claim.objects.filter(pk=job.payload["pk"]).first()
    if claim is not None:
        embed_claim(claim)


def start_extraction(item, farm, user) -> ExtractionRun:
    """Queue an extraction. `farm` pays (its Anthropic key); for a Core item it is the curator's current farm."""
    run = ExtractionRun.objects.create(farm=farm, item=item, requested_by=user, status=RunStatus.PENDING)
    enqueue("knowledge.extract", pk=run.pk)
    return run


def run_extraction(run: ExtractionRun) -> None:
    item = run.item
    text = item_text(item)
    if len(text.strip()) < 200:
        raise claude.ClaudeError("This item has too little text to read yet. Wait for processing to finish, or "
                                 "add notes or text first.")
    truncated = len(text) > MAX_CHARS
    sent = text[:MAX_CHARS]
    out = claude.call(run.farm, run.requested_by, Feature.CLAIMS, system=prompts.EXTRACT, output=prompts.ExtractionOut,
                      effort="medium", max_tokens=12000,
                      messages=[{"role": "user", "content": f"Title: {item.display_title}\n"
                                                            f"Authors: {item.authors or 'unknown'}\n\n{sent}"}])
    existing = {_norm(c.statement) for c in Claim.objects.filter(sources__item=item, farm=item.farm)}
    from garden.models import Crop
    crops = {c.name.lower(): c for c in Crop.objects.visible_to(run.farm)}
    made = 0
    with transaction.atomic():
        for c in out.claims[:MAX_DRAFTS]:
            if not c.statement.strip() or _norm(c.statement) in existing:
                continue
            claim = Claim.objects.create(
                farm=item.farm, statement=c.statement.strip(), mechanism=c.mechanism.strip(), topic=c.topic,
                crop=crops.get(c.crop.strip().lower()) if c.crop.strip() else None,
                ai_confidence=c.confidence, ai_confidence_note=c.confidence_note.strip()[:300],
                status=Claim.Status.DRAFT, created_by=run.requested_by)
            ClaimSource.objects.create(claim=claim, item=item, quote=c.quote.strip(),
                                       quote_verified=quote_in_text(c.quote, text))
            existing.add(_norm(c.statement))
            made += 1
    run.claims_found = made
    run.truncated = truncated
    run.status = RunStatus.DONE
    run.error = ""
    run.save()


@handler("knowledge.extract")
def _extract_job(job):
    run = ExtractionRun.objects.filter(pk=job.payload["pk"]).select_related("item", "farm").first()
    if run is None:
        raise PermanentError("extraction no longer exists")
    ExtractionRun.objects.filter(pk=run.pk).update(status=RunStatus.RUNNING)
    try:
        run_extraction(run)
    except claude.ClaudeError as exc:
        ExtractionRun.objects.filter(pk=run.pk).update(status=RunStatus.FAILED, error=str(exc))
        raise PermanentError(str(exc)) from exc
    except Exception as exc:
        log.exception("claim extraction %s failed", run.pk)
        ExtractionRun.objects.filter(pk=run.pk).update(
            status=RunStatus.FAILED, error="Something went wrong on our side. Try again; if it keeps failing, "
                                           "tell the site admin.")
        raise PermanentError(str(exc)) from exc


def copy_claim_to_farm(claim: Claim, farm, user) -> Claim:
    new = Claim.objects.create(
        farm=farm, statement=claim.statement, mechanism=claim.mechanism, topic=claim.topic, crop=claim.crop,
        confidence=claim.confidence, ai_confidence=claim.ai_confidence, ai_confidence_note=claim.ai_confidence_note,
        status=Claim.Status.ACCEPTED, copied_from=claim, copied_version=claim.version, created_by=user,
        embedding=claim.embedding)
    for s in claim.sources.select_related("item"):
        # farm copies keep pointing at Core library items (every farm can read them)
        ClaimSource.objects.create(claim=new, item=s.item, quote=s.quote, locator=s.locator,
                                   quote_verified=s.quote_verified)
    return new
