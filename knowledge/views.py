"""Claims: three panes (topics · list · claim), like the library. Shows Core + this farm's claims."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import can_edit_shared, farm_role, require_edit_shared
from agronomist.models import RunStatus
from garden.models import Crop
from library.models import Item

from . import services
from .models import Claim, ClaimLink, ClaimSource, Confidence, Topic

PAGE = 120


def visible_claims(request):
    return Claim.objects.visible_to(request.farm)


def readable(request, qs=None):
    """Accepted claims for everyone; drafts only for people who may edit them."""
    qs = visible_claims(request) if qs is None else qs
    can_see = Q(pk__in=[])
    if request.user.can_curate():
        can_see |= Q(farm__isnull=True)
    if request.membership and request.membership.can_edit:
        can_see |= Q(farm=request.farm)
    draft_ok = Q(status=Claim.Status.DRAFT) & can_see
    return qs.filter(Q(status=Claim.Status.ACCEPTED) | draft_ok)


def _get(request, pk, editable=False):
    claim = readable(request).filter(pk=pk).select_related("crop").first()
    if claim is None:
        raise Http404
    if editable:
        require_edit_shared(request, claim)
    return claim


def _back(request, claim=None):
    keep = request.POST.get("keep", "")
    url = f"{request.farm.base_url}knowledge/?{keep}"
    if claim is not None and "claim=" not in keep:
        url += ("&" if keep else "") + f"claim={claim.pk}"
    return redirect(url)


@farm_role(Role.VIEWER)
def main(request, farm):
    qs = readable(request)
    g = request.GET
    scope, topic, conf, view = g.get("scope", ""), g.get("topic", ""), g.get("confidence", ""), g.get("view", "")
    if view == "draft":
        qs = qs.filter(status=Claim.Status.DRAFT)
    else:
        qs = qs.filter(status=Claim.Status.ACCEPTED)
    if scope == "core":
        qs = qs.filter(farm__isnull=True)
    elif scope == "farm":
        qs = qs.filter(farm=request.farm)
    if topic:
        qs = qs.filter(topic=topic)
    if conf:
        qs = qs.filter(confidence=conf)
    q = g.get("q", "").strip()
    mode = g.get("mode", "both")
    if q:
        from .search import search_claims
        ids = search_claims(qs, q, mode)
        objs = Claim.objects.in_bulk(ids[:PAGE])
        claims = [objs[i] for i in ids if i in objs]
    else:
        claims = list(qs.select_related("crop").prefetch_related("sources")[:PAGE])
    base = readable(request).filter(status=Claim.Status.ACCEPTED)
    topic_counts = dict(base.values_list("topic").annotate(n=Count("id")))
    drafts = readable(request).filter(status=Claim.Status.DRAFT).count()
    claim = None
    if g.get("claim"):
        claim = readable(request).filter(pk=g["claim"]).select_related("crop", "copied_from").first()
    ctx = {
        "claims": claims, "q": q, "mode": mode, "view": view, "drafts": drafts,
        "f": {"scope": scope, "topic": topic, "confidence": conf, "view": view},
        "topics": [{"key": k, "label": label, "n": topic_counts.get(k, 0)} for k, label in Topic.choices],
        "topic_choices": Topic.choices, "confidence_choices": Confidence.choices, "claim": claim,
        "counts": {"all": base.count(), "core": base.filter(farm__isnull=True).count(),
                   "farm": base.filter(farm=request.farm).count()},
        "qs_keep": g.urlencode(),
        "back_qs": "&".join(f"{k}={v}" for k, v in g.items() if k not in ("claim", "edit")),
    }
    if claim:
        ctx.update(_detail_ctx(request, claim))
    return render(request, "knowledge/main.html", ctx)


def _evidence(request, claim):
    """What this farm's own trials say about the claim (private to the farm, even for Core claims)."""
    from trials.models import Hypothesis, Trial
    done = dict(Trial.objects.for_farm(request.farm).filter(hypothesis__claims=claim).exclude(outcome="")
                .values_list("outcome").annotate(n=Count("id")))
    return {"evidence": done, "evidence_total": sum(done.values()),
            "claim_hypotheses": Hypothesis.objects.for_farm(request.farm).filter(claims=claim)[:5]}


def _detail_ctx(request, claim):
    others = readable(request).filter(status=Claim.Status.ACCEPTED).exclude(pk=claim.pk)
    return {
        **_evidence(request, claim),
        "editable": can_edit_shared(request, claim),
        "sources": claim.sources.select_related("item"),
        "links_out": claim.links_out.select_related("to_claim"),
        "links_in": claim.links_in.select_related("from_claim"),
        "link_targets": others.order_by("topic", "statement")[:300],
        "relations": ClaimLink.Relation.choices,
        "crops": Crop.objects.visible_to(request.farm).order_by("name"),
        "copies_here": Claim.objects.filter(copied_from=claim, farm=request.farm) if claim.farm_id is None else [],
        "source_items": Item.objects.visible_to(request.farm).order_by("-updated")[:200],
    }


@require_POST
@farm_role(Role.MANAGER)
def new(request, farm):
    text = request.POST.get("statement", "").strip()
    if not text:
        messages.error(request, "Write the claim first.")
        return redirect(f"{request.farm.base_url}knowledge/")
    to_core = request.POST.get("to_core") == "1"
    if to_core and not request.user.can_curate():
        raise PermissionDenied
    claim = Claim.objects.create(farm=None if to_core else request.farm, statement=text, created_by=request.user,
                                 topic=request.POST.get("topic") if request.POST.get("topic") in Topic.values
                                 else Topic.OTHER)
    services.queue_embed(claim)
    return redirect(f"{request.farm.base_url}knowledge/?claim={claim.pk}&edit=1")


@require_POST
@farm_role(Role.MANAGER)
def save(request, farm, pk):
    claim = _get(request, pk, editable=True)
    p = request.POST
    if p.get("statement", "").strip():
        claim.statement = p["statement"].strip()
    claim.mechanism = p.get("mechanism", claim.mechanism).strip()
    if p.get("topic") in Topic.values:
        claim.topic = p["topic"]
    if p.get("confidence") in Confidence.values:
        claim.confidence = p["confidence"]
    if "crop" in p:
        claim.crop = Crop.objects.visible_to(request.farm).filter(pk=p["crop"]).first() if p["crop"] else None
    if claim.farm_id is None:
        claim.version += 1
    claim.save()
    services.queue_embed(claim)
    messages.success(request, "Saved.")
    return _back(request, claim)


@require_POST
@farm_role(Role.MANAGER)
def accept(request, farm, pk):
    """Accept a draft; `reject` deletes it."""
    claim = _get(request, pk, editable=True)
    if request.POST.get("action") == "reject":
        claim.delete()
        messages.info(request, "Draft discarded.")
        return redirect(f"{request.farm.base_url}knowledge/?view=draft")
    claim.status = Claim.Status.ACCEPTED
    if claim.confidence == Confidence.UNRATED and request.POST.get("use_ai") and claim.ai_confidence:
        claim.confidence = claim.ai_confidence
    claim.save()
    services.queue_embed(claim)
    messages.success(request, "Claim accepted.")
    nxt = request.POST.get("next")
    if nxt == "drafts" and readable(request).filter(status=Claim.Status.DRAFT).exists():
        return redirect(f"{request.farm.base_url}knowledge/?view=draft")
    return redirect(f"{request.farm.base_url}knowledge/?claim={claim.pk}")


@require_POST
@farm_role(Role.MANAGER)
def accept_ai(request, farm, pk):
    claim = _get(request, pk, editable=True)
    if claim.ai_confidence:
        claim.confidence = claim.ai_confidence
        claim.save(update_fields=["confidence", "updated"])
    return _back(request, claim)


@require_POST
@farm_role(Role.MANAGER)
def delete(request, farm, pk):
    claim = _get(request, pk, editable=True)
    claim.delete()
    messages.success(request, "Claim deleted.")
    return redirect(f"{request.farm.base_url}knowledge/")


@require_POST
@farm_role(Role.MANAGER)
def copy(request, farm, pk):
    claim = get_object_or_404(Claim, pk=pk, farm__isnull=True, status=Claim.Status.ACCEPTED)
    new_claim = services.copy_claim_to_farm(claim, request.farm, request.user)
    messages.success(request, "Copied to your farm. Edit it freely; the Core original is unchanged.")
    return redirect(f"{request.farm.base_url}knowledge/?claim={new_claim.pk}")


@require_POST
@farm_role(Role.MANAGER)
def add_source(request, farm, pk):
    claim = _get(request, pk, editable=True)
    item = Item.objects.visible_to(request.farm).filter(pk=request.POST.get("item") or 0).first()
    if item is None:
        messages.error(request, "Pick a library item.")
        return _back(request, claim)
    quote = request.POST.get("quote", "").strip()
    ClaimSource.objects.get_or_create(
        claim=claim, item=item, quote=quote,
        defaults={"locator": request.POST.get("locator", "").strip()[:100],
                  "quote_verified": services.quote_in_text(quote, _text(item))})
    return _back(request, claim)


def _text(item):
    from library.embeddings import item_text
    return item_text(item)


@require_POST
@farm_role(Role.MANAGER)
def remove_source(request, farm, pk, sid):
    claim = _get(request, pk, editable=True)
    claim.sources.filter(pk=sid).delete()
    return _back(request, claim)


@require_POST
@farm_role(Role.MANAGER)
def add_link(request, farm, pk):
    claim = _get(request, pk, editable=True)
    other = readable(request).filter(pk=request.POST.get("to") or 0, status=Claim.Status.ACCEPTED).first()
    rel = request.POST.get("relation")
    if other is None or other.pk == claim.pk or rel not in ClaimLink.Relation.values:
        messages.error(request, "Pick another claim and how they relate.")
    else:
        ClaimLink.objects.get_or_create(from_claim=claim, to_claim=other, relation=rel)
    return _back(request, claim)


@require_POST
@farm_role(Role.MANAGER)
def remove_link(request, farm, pk, lid):
    claim = _get(request, pk, editable=True)
    ClaimLink.objects.filter(Q(from_claim=claim) | Q(to_claim=claim), pk=lid).delete()
    return _back(request, claim)


@require_POST
@farm_role(Role.MANAGER)
def extract(request, farm, item_pk):
    item = get_object_or_404(Item.objects.visible_to(request.farm), pk=item_pk)
    if (item.farm_id is None and not request.user.can_curate()) or \
            (item.farm_id is not None and item.farm_id != request.farm.pk):
        raise PermissionDenied("Only Core Curators can extract claims from Core items. Copy it to your farm first.")
    if item.extractions.filter(status__in=[RunStatus.PENDING, RunStatus.RUNNING]).exists():
        messages.info(request, "Claude is already reading this item.")
    else:
        services.start_extraction(item, request.farm, request.user)
        messages.success(request, "Claude is reading the item. Draft claims will appear here for you to review.")
    return redirect(f"{request.farm.base_url}library/?item={item.pk}")


@require_POST
@farm_role(Role.MANAGER)
def accept_all(request, farm, item_pk):
    item = get_object_or_404(Item.objects.visible_to(request.farm), pk=item_pk)
    drafts = [c for c in readable(request).filter(status=Claim.Status.DRAFT, sources__item=item).distinct()
              if can_edit_shared(request, c)]
    for c in drafts:
        c.status = Claim.Status.ACCEPTED
        c.save()
        services.queue_embed(c)
    messages.success(request, f"Accepted {len(drafts)} claim{'s' if len(drafts) != 1 else ''}. Set a confidence "
                              "on each when you've checked it.")
    return redirect(f"{request.farm.base_url}library/?item={item.pk}")


@farm_role(Role.VIEWER)
def search_all(request, farm):
    """One box that searches everything this farm has written down."""
    from .unified import search_everything
    q = request.GET.get("q", "").strip()
    mode = request.GET.get("mode", "both")
    sections = search_everything(request, q, mode) if q else []
    return render(request, "knowledge/search.html", {"q": q, "mode": mode, "sections": sections,
                                                     "total": sum(len(s["rows"]) for s in sections)})
