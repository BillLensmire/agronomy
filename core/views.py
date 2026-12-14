import re

import markdown as md
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404, HttpResponse
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_POST
from django.shortcuts import render
from django.utils import timezone

from accounts.models import Membership

from . import files
from .models import StoredFile

DOCS_DIR = settings.BASE_DIR / "docs"


def _may_read(user, f: StoredFile) -> bool:
    if f.farm_id is None:
        return True  # Core files: any signed-in user
    return user.is_superuser or Membership.objects.filter(user=user, farm_id=f.farm_id).exists()


@login_required
@xframe_options_sameorigin  # the Library shows PDFs and saved pages in same-origin iframes
def serve_file(request, pk, name=""):
    f = StoredFile.objects.filter(pk=pk).first()
    if f is None or not _may_read(request.user, f):
        raise Http404
    p = files.file_path(f)
    if not p.exists():
        raise Http404
    resp = FileResponse(open(p, "rb"), content_type=f.mime or "application/octet-stream")
    inline = f.mime.startswith(("image/", "text/plain", "application/pdf", "audio/", "video/"))
    resp["Content-Disposition"] = f'{"inline" if inline else "attachment"}; filename="{f.original_name}"'
    if f.mime == "text/html":
        # archived web pages: shown in a sandboxed iframe; never run their scripts on our origin
        resp["Content-Security-Policy"] = "sandbox; default-src * data: blob: 'unsafe-inline'; script-src 'none'"
        resp["Content-Disposition"] = f'inline; filename="{f.original_name}"'
    resp["X-Content-Type-Options"] = "nosniff"
    return resp


@login_required
def serve_thumb(request, pk):
    f = StoredFile.objects.filter(pk=pk).first()
    if f is None or not f.thumb_path or not _may_read(request.user, f):
        raise Http404
    p = files.abs_path(f.thumb_path)
    if not p.exists():
        raise Http404
    return FileResponse(open(p, "rb"), content_type="image/png" if p.suffix == ".png" else "image/jpeg")


def farm_home(request, farm):
    """Today screen: due reminders, quick log, recent records."""
    from garden.models import Bed, BrixReading, Observation
    from inputs.models import Application, RecipeBatch
    from library.models import Item, Suggestion
    from environment.models import WeatherDaily
    from planner.models import Task, decorate
    f = request.farm
    today = timezone.localdate()
    tasks = decorate(Task.objects.visible_to(f, request.user).filter(completed=False, due_date__lte=today)
                     .select_related("bed", "assignee").order_by("due_date", "due_time")[:12], f)
    from datetime import timedelta
    week = list(WeatherDaily.objects.for_farm(f).filter(date__gte=today, date__lte=today + timedelta(days=6)))
    ctx = {
        "tasks": tasks, "today": today, "week": week, "frosts": [w for w in week if w.frost_alert],
        "bed_count": Bed.objects.for_farm(f).filter(active=True).count(),
        "recent_obs": Observation.objects.for_farm(f).select_related("bed")[:5],
        "recent_brix": BrixReading.objects.for_farm(f).select_related("bed")[:5],
        "recent_apps": Application.objects.for_farm(f).prefetch_related("beds")[:5],
        "batches": RecipeBatch.objects.for_farm(f).filter(remaining_ml__gt=0).select_related("recipe")[:6],
        "recent_items": Item.objects.filter(farm=f).order_by("-created")[:6],
        "pending_suggestions": Suggestion.objects.filter(status="pending").count() if request.user.can_curate() else 0,
    }
    return render(request, "core/farm_home.html", ctx)


def _docs():
    out = []
    for p in sorted(DOCS_DIR.glob("*.md"), key=lambda p: (p.stem != "index", p.stem)):
        first = p.read_text(encoding="utf-8").splitlines()[0] if p.stat().st_size else p.stem
        out.append({"slug": p.stem, "title": first.lstrip("# ").strip()})
    return out


@login_required
def help_page(request, page="index"):
    p = (DOCS_DIR / f"{page}.md")
    if not re.fullmatch(r"[\w-]+", page) or not p.exists():
        raise Http404
    html = md.markdown(p.read_text(encoding="utf-8"), extensions=["tables", "fenced_code", "toc"])
    return render(request, "core/help.html", {"html": html, "docs": _docs(), "page": page})



# ----------------------------------------------------------------------------------- installable app (PWA)
def manifest(request):
    from django.http import JsonResponse
    from django.templatetags.static import static
    data = {
        "name": "RegenAgro",
        "short_name": "RegenAgro",
        "description": "Regenerative garden records, reminders and agronomy for your farm.",
        "start_url": "/?source=pwa",
        "scope": "/",
        "display": "standalone",
        "background_color": "#f6f6f3",
        "theme_color": "#2f6f4f",
        "icons": [
            {"src": static("app/icons/icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": static("app/icons/icon-512.png"), "sizes": "512x512", "type": "image/png"},
            {"src": static("app/icons/maskable-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
        "shortcuts": [
            {"name": "Quick Log", "url": "/?go=log", "icons": [{"src": static("app/icons/icon-192.png"), "sizes": "192x192"}]},
            {"name": "Reminders", "url": "/?go=reminders", "icons": [{"src": static("app/icons/icon-192.png"), "sizes": "192x192"}]},
        ],
    }
    resp = JsonResponse(data)
    resp["Content-Type"] = "application/manifest+json"
    return resp


def service_worker(request):
    from django.templatetags.static import static

    from .context import ASSET_VERSION
    v = f"?v={ASSET_VERSION}"
    resp = render(request, "pwa/sw.js", {
        "version": ASSET_VERSION, "css": static("app/app.css") + v, "js": static("app/app.js") + v,
        "htmx": static("vendor/htmx.min.js"), "icon": static("app/icons/icon-192.png"),
        "icon192": static("app/icons/icon-192.png"), "badge": static("app/icons/badge-96.png")},
        content_type="application/javascript")
    resp["Service-Worker-Allowed"] = "/"
    resp["Cache-Control"] = "no-cache"
    return resp


def offline(request):
    return render(request, "pwa/offline.html")


@login_required
@require_POST
def md_preview(request):
    """Formatted view of Markdown text typed into a form (raw HTML is escaped)."""
    from agronomist.templatetags.ai import _render
    return HttpResponse(_render(request.POST.get("text", "")[:100_000]))
