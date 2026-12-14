"""Library: three panes (shelves · list · item), like HealthResearch. Shows Core + this farm's items."""
import tempfile
import uuid
from pathlib import Path
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.html import escape
from django.utils.safestring import mark_safe
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from accounts.models import Farm, Membership, Role
from accounts.permissions import farm_role
from core.markdown import render as render_markdown

from . import capture
from .models import SHELF_ICONS, Item, Shelf, Suggestion, Tag
from .search import index_item, search

PAGE = 60


def visible_items(request):
    return Item.objects.filter(Q(farm__isnull=True) | Q(farm=request.farm))


def can_edit_item(request, item) -> bool:
    if item.farm_id is None:
        return request.user.can_curate()
    return item.farm_id == request.farm.pk and request.membership.can_edit


def _md(text):
    return render_markdown(text)


def _filtered(request):
    qs = visible_items(request)
    scope = request.GET.get("scope", "")
    if scope == "core":
        qs = qs.filter(farm__isnull=True)
    elif scope == "farm":
        qs = qs.filter(farm=request.farm)
    shelf = request.GET.get("shelf", "")
    if shelf:
        qs = qs.filter(shelf=shelf)
    tag = request.GET.get("tag", "")
    if tag:
        qs = qs.filter(tags__name=tag)
    kind = request.GET.get("kind", "")
    if kind:
        qs = qs.filter(kind=kind)
    if request.GET.get("pinned"):
        qs = qs.filter(pinned=True)
    return qs.distinct(), {"scope": scope, "shelf": shelf, "tag": tag, "kind": kind}


@farm_role(Role.VIEWER)
def main(request, farm):
    qs, f = _filtered(request)
    q = request.GET.get("q", "").strip()
    mode = request.GET.get("mode", "both")
    snippets, info = {}, {}
    if q:
        ids, snippets, info = search(qs, q, mode)
        # The headline is a slice of captured page text: escape it, keeping only the <mark> highlights (C.4).
        snippets = {k: mark_safe(escape(v).replace("&lt;mark&gt;", "<mark>").replace("&lt;/mark&gt;", "</mark>"))
                    for k, v in snippets.items()}
        objs = Item.objects.in_bulk(ids[:PAGE * 3])
        items = [objs[i] for i in ids if i in objs][:PAGE * 3]
    else:
        items = list(qs.order_by("-pinned", "-updated")[:PAGE * 3])
    base_qs = visible_items(request)
    shelf_counts = dict(base_qs.values_list("shelf").annotate(n=Count("id")))
    shelves = [{"key": k, "label": label, "icon": SHELF_ICONS.get(k, ""), "n": shelf_counts.get(k, 0)}
               for k, label in Shelf.choices]
    tags = Tag.objects.filter(items__in=base_qs).annotate(n=Count("items")).order_by("-n", "name")[:40]
    item = None
    item_id = request.GET.get("item")
    if item_id:
        item = visible_items(request).filter(pk=item_id).first()
    ctx = {
        "items": items, "q": q, "mode": mode, "snippets": snippets, "info": info, "f": f,
        "shelves": shelves, "tags": tags, "item": item, "kinds": Item.Kind.choices,
        "counts": {"all": base_qs.count(), "core": base_qs.filter(farm__isnull=True).count(),
                   "farm": base_qs.filter(farm=request.farm).count()},
        "shelf_choices": Shelf.choices,
        "processing": any(i.processing == "pending" for i in items) or (item and item.processing == "pending")
                      or bool(item and item.extractions.filter(status__in=["pending", "running"]).exists()),
        "qs_keep": request.GET.urlencode(),
        "back_qs": urlencode({k: v for k, v in request.GET.items() if k not in ("item", "edit")}),
    }
    if item:
        ctx.update(_detail_ctx(request, item))
    return render(request, "library/main.html", ctx)


def _detail_ctx(request, item):
    atts = list(item.attachments.select_related("file"))
    return {
        "notes_html": _md(item.notes),
        "attachments": atts,
        "archive": next((a for a in atts if a.role == "archive"), None),
        "pdf": next((a for a in atts if a.file.is_pdf), None),
        "images": [a for a in atts if a.file.is_image],
        "editable": can_edit_item(request, item),
        "copies_here": Item.objects.filter(copied_from=item, farm=request.farm) if item.farm_id is None else [],
        "my_suggestions": Suggestion.objects.filter(item=item).order_by("-created")[:3],
        "item_tags": ", ".join(t.name for t in item.tags.all()),
        **_claims_ctx(request, item),
    }


def _claims_ctx(request, item):
    from knowledge.models import Claim
    from knowledge.views import readable
    claims = list(readable(request, Claim.objects.visible_to(request.farm)).filter(sources__item=item)
                  .distinct().order_by("status", "topic"))
    run = item.extractions.first()
    return {"item_claims": claims, "drafts_here": sum(c.status == "draft" for c in claims),
            "extraction": run, "extracting": bool(run and run.status in ("pending", "running")),
            "can_extract": (can_edit_item(request, item) and request.membership.can_edit)}


def _back(request, item=None):
    keep = request.POST.get("keep", "")
    url = f"{request.farm.base_url}library/?{keep}"
    if item is not None and "item=" not in keep:
        url += ("&" if keep else "") + f"item={item.pk}"
    return redirect(url)


@require_POST
@farm_role(Role.MANAGER)
def add(request, farm):
    """Quick add: paste text / a link / drop files; or create a note."""
    target_farm = request.farm
    if request.POST.get("to_core") == "1":
        if not request.user.can_curate():
            raise PermissionDenied
        target_farm = None
    shelf = request.POST.get("shelf") or Shelf.GENERAL
    tags = request.POST.get("tags", "")
    text = request.POST.get("text", "").strip()
    uploads = request.FILES.getlist("files")
    item = None
    for up in uploads:
        item = capture.create_from_upload(up, target_farm, request.user, shelf, tags)
    if text:
        if request.POST.get("as_note"):
            title, _, body = text.partition("\n")
            item = capture.create_note(target_farm, request.user, shelf, title.strip("# ").strip(), body.strip(), tags)
        else:
            item = capture.create_from_text(text, target_farm, request.user, shelf, tags,
                                            archive=bool(request.POST.get("archive")))
    if not item:
        messages.error(request, "Paste some text or a link, or choose files.")
        return redirect(f"{request.farm.base_url}library/")
    n = len(uploads) + (1 if text else 0)
    messages.success(request, f"Saved {n} item{'s' if n > 1 else ''}" + (" to the Core Library." if target_farm is None else "."))
    return redirect(f"{request.farm.base_url}library/?item={item.pk}")


@require_POST
@farm_role(Role.MANAGER)
def new_note(request, farm):
    to_core = request.POST.get("to_core") == "1" and request.user.can_curate()
    item = capture.create_note(None if to_core else request.farm, request.user,
                               request.POST.get("shelf") or Shelf.GENERAL, "New note", "")
    return redirect(f"{request.farm.base_url}library/?item={item.pk}&edit=1")


def _get_editable(request, pk):
    item = visible_items(request).filter(pk=pk).first()
    if item is None:
        raise Http404
    if not can_edit_item(request, item):
        raise PermissionDenied("Only Core Curators can change Core items. Copy it to your farm to adapt it.")
    return item


@require_POST
def save(request, farm, pk):
    item = _get_editable(request, pk)
    if "title" in request.POST:
        item.title = request.POST["title"].strip()[:500]
        item.title_locked = bool(item.title)
    for f in ("notes", "source_url", "authors", "year", "site_name"):
        if f in request.POST:
            setattr(item, f, request.POST[f].strip())
    if request.POST.get("shelf") in Shelf.values:
        item.shelf = request.POST["shelf"]
    if "content_text" in request.POST and item.kind in (Item.Kind.TEXT, Item.Kind.NOTE):
        item.content_text = request.POST["content_text"]
    if item.farm_id is None:
        item.version += 1
    item.save()
    if "tags" in request.POST:
        item.tags.clear()
        capture.apply_tags(item, request.POST["tags"])
    for up in request.FILES.getlist("files"):
        capture.add_file(item, up, request.user)
    index_item(item)
    from .processors import queue_embed
    queue_embed(item)
    messages.success(request, "Saved.")
    return _back(request, item)


@require_POST
def pin(request, farm, pk):
    item = _get_editable(request, pk)
    item.pinned = not item.pinned
    item.save(update_fields=["pinned"])
    return _back(request, item)


@require_POST
def delete(request, farm, pk):
    item = _get_editable(request, pk)
    title = item.display_title
    item.delete()
    messages.success(request, f"Deleted “{title[:60]}”.")
    keep = "&".join(p for p in request.POST.get("keep", "").split("&") if not p.startswith("item="))
    return redirect(f"{request.farm.base_url}library/?{keep}")


@require_POST
def reprocess(request, farm, pk):
    item = _get_editable(request, pk)
    from .processors import queue
    if item.source_url and item.kind in (Item.Kind.URL, Item.Kind.WEBPAGE) and not item.attachments.exists():
        queue("fetch_url", item, archive=item.kind == Item.Kind.WEBPAGE)
    elif item.attachments.filter(file__mime="application/pdf").exists():
        queue("process_pdf", item)
    elif item.attachments.filter(role="archive").exists():
        queue("process_webpage", item)
    else:
        queue("process_file", item)
    return _back(request, item)


@require_POST
@farm_role(Role.MANAGER)
def copy_to_farm(request, farm, pk):
    item = get_object_or_404(Item, pk=pk, farm__isnull=True)
    new = capture.copy_item_to_farm(item, request.farm, request.user)
    messages.success(request, "Copied to your farm library — edit it freely; the Core original is unchanged.")
    return redirect(f"{request.farm.base_url}library/?item={new.pk}")


@require_POST
@farm_role(Role.MANAGER)
def suggest(request, farm, pk):
    """Propose this farm item to the Core Library (as new, or as a change to the Core item it was copied from)."""
    item = get_object_or_404(Item, pk=pk, farm=request.farm)
    target = item.copied_from if (item.copied_from_id and request.POST.get("as") == "change") else None
    Suggestion.objects.create(farm=request.farm, proposed_by=request.user, item=item, target=target,
                              message=request.POST.get("message", "").strip())
    messages.success(request, "Suggestion sent to the Core Curators. Thank you!")
    return redirect(f"{request.farm.base_url}library/?item={item.pk}")


# ----------------------------------------------------------------------------- curation (no farm in URL)
@login_required
def suggestions(request):
    if not request.user.can_curate():
        raise PermissionDenied
    status = request.GET.get("status", "pending")
    qs = (Suggestion.objects.select_related("farm", "item", "target", "proposed_by", "recipe__copied_from",
                                            "tank_mix__copied_from").filter(status=status))
    return render(request, "library/suggestions.html", {"suggestions": qs, "status": status,
                                                        "statuses": Suggestion.Status.choices})


@login_required
@require_POST
def review(request, pk):
    if not request.user.can_curate():
        raise PermissionDenied
    s = get_object_or_404(Suggestion, pk=pk, status=Suggestion.Status.PENDING)
    action = request.POST.get("action")
    with transaction.atomic():
        if action == "approve":
            if s.item_id:
                core = _approve_item(s, request.user)
                messages.success(request, f"Approved: “{core.display_title[:60]}” is in the Core Library.")
            else:
                from inputs.publishing import Published, publish
                done = Published()
                try:
                    core = publish(s.subject, "update" if s.as_change else "new", done)
                except ValueError as exc:
                    messages.error(request, f"Couldn't approve: {exc}")
                    return redirect("/core/suggestions/")
                extra = [str(x) for x in done if x is not core]
                messages.success(request, f"Approved: {s.kind_label.lower()} “{core}” is in Core"
                                 + (f" (version {core.version})" if s.as_change else "")
                                 + (f". Also published: {', '.join(extra)}" if extra else "") + ".")
            s.status = Suggestion.Status.APPROVED
        else:
            s.status = Suggestion.Status.REJECTED
            messages.info(request, "Suggestion rejected.")
        s.reviewed_by = request.user
        s.reviewed = timezone.now()
        s.review_note = request.POST.get("note", "")
        s.save()
    return redirect("/core/suggestions/")


def _approve_item(s, user):
    src = s.item
    if s.target_id:
        t = s.target
        t.title, t.notes, t.content_text, t.shelf = src.title, src.notes, src.content_text, src.shelf
        t.source_url = src.source_url or t.source_url
        t.version += 1
        t.save()
        index_item(t)
        return t
    core = capture.copy_item_to_farm(src, None, user)  # farm=None → Core copy
    core.copied_from = None
    core.copied_version = None
    core.save()
    return core


# ----------------------------------------------------------------------------- bookmarklet capture
CAPTURE_DIR = Path(tempfile.gettempdir()) / "regenagro-capture"


def _capture_farms(user):
    if user.is_superuser:
        return list(Farm.objects.all())
    return [m.farm for m in Membership.objects.filter(user=user, role__in=[Role.OWNER, Role.MANAGER])
            .select_related("farm")]


@login_required
def bookmarklet(request):
    host = request.build_absolute_uri("/").rstrip("/")
    js = ("javascript:(()=>{const f=document.createElement('form');f.method='POST';"
          f"f.action='{host}/capture/';f.target='regenagro';f.acceptCharset='utf-8';f.style.display='none';"
          "const a=(n,v)=>{const t=document.createElement('textarea');t.name=n;t.value=v;f.appendChild(t);};"
          "a('url',location.href);a('title',document.title);a('sel',String(getSelection()));"
          "a('html',document.documentElement.outerHTML);document.body.appendChild(f);"
          "window.open('about:blank','regenagro','width=540,height=720');f.submit();f.remove();})();")
    js_light = ("javascript:(()=>{window.open("
                f"'{host}/capture/?url='+encodeURIComponent(location.href)"
                "+'&title='+encodeURIComponent(document.title)+'&sel='+encodeURIComponent(String(getSelection())),"
                "'regenagro','width=540,height=720');})();")
    return render(request, "library/bookmarklet.html", {"js": js, "js_light": js_light})


@csrf_exempt  # a cross-site form POST from the bookmarklet; it only stages HTML (nothing is saved until confirm)
@xframe_options_exempt
def capture_popup(request):
    if not request.user.is_authenticated:
        return HttpResponse("<p style='font:16px system-ui;padding:20px'>Please <a href='/accounts/login/' "
                            "target='_blank'>sign in to RegenAgro</a> first, then click the bookmarklet again.</p>")
    data = request.POST if request.method == "POST" else request.GET
    token = data.get("token", "")
    html = data.get("html", "")
    if html and not token:
        CAPTURE_DIR.mkdir(exist_ok=True)
        token = uuid.uuid4().hex
        (CAPTURE_DIR / f"{token}.html").write_text(html, encoding="utf-8")
    farms = _capture_farms(request.user)
    if not farms:
        return HttpResponse("You need the Manager or Owner role on a farm to save pages.", status=403)
    slug = data.get("farm") or (request.user.last_farm.slug if request.user.last_farm else farms[0].slug)
    farm = next((f for f in farms if f.slug == slug), farms[0])
    return render(request, "library/capture.html", {
        "farms": farms, "cur": farm, "url": data.get("url", ""), "title": data.get("title", ""),
        "sel": data.get("sel", ""), "token": token, "shelves": Shelf.choices,
        "can_core": request.user.can_curate()})


@login_required
@require_POST
def capture_save(request):
    farms = _capture_farms(request.user)
    farm = next((f for f in farms if f.slug == request.POST.get("farm")), None)
    if farm is None:
        raise PermissionDenied
    target = None if (request.POST.get("to_core") == "1" and request.user.can_curate()) else farm
    token = request.POST.get("token", "")
    html = ""
    if token and token.isalnum():
        p = CAPTURE_DIR / f"{token}.html"
        if p.exists():
            html = p.read_text(encoding="utf-8")
            p.unlink()
    url = request.POST.get("url", "")
    if not html and request.POST.get("archive"):
        item = capture.create_from_text(url, target, request.user, request.POST.get("shelf"),
                                        request.POST.get("tags"), archive=True, title=request.POST.get("title", ""),
                                        notes=request.POST.get("notes", ""))
    else:
        item = capture.create_from_page_html(target, request.user, url, request.POST.get("title", ""), html,
                                             request.POST.get("sel", ""), request.POST.get("shelf") or Shelf.GENERAL,
                                             request.POST.get("tags"), request.POST.get("notes", ""))
    return render(request, "library/capture_done.html", {"item": item, "farm": farm})
