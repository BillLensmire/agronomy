"""Background processing of library items (ported from HealthResearch library/processors/*)."""
import logging
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import httpx
from django.conf import settings

from core import files
from core.jobs import PermanentError, enqueue, handler

from .models import Attachment, Item
from .search import index_item

log = logging.getLogger("library.processors")


def queue(kind: str, item: Item, **payload):
    Item.objects.filter(pk=item.pk).update(processing=Item.Processing.PENDING, processing_error="")
    return enqueue(kind, item_id=item.pk, **payload)


def queue_embed(item: Item):
    if settings.SEMANTIC_SEARCH:
        enqueue("embed", item_id=item.pk)


def http_client(timeout=30.0) -> httpx.Client:
    return httpx.Client(follow_redirects=True, timeout=timeout,
                        headers={"User-Agent": settings.HTTP_USER_AGENT, "Accept-Language": "en-US,en;q=0.8"})


def set_title(item: Item, title):
    title = " ".join((title or "").split())
    if title and not item.title_locked:
        item.title = title[:500]


def finish(item: Item):
    item.processing = Item.Processing.DONE
    item.processing_error = ""
    item.save()
    index_item(item)
    queue_embed(item)


def _item(job) -> Item:
    item = Item.objects.filter(pk=job.payload.get("item_id")).first()
    if item is None:
        raise PermanentError("Item was deleted")
    return item


def _fail(item, msg):
    Item.objects.filter(pk=item.pk).update(processing=Item.Processing.ERROR, processing_error=msg[:2000])


def extract_html(item: Item, html: str, url: str = ""):
    import trafilatura
    meta = trafilatura.extract_metadata(html, default_url=url or None)
    text = trafilatura.extract(html, url=url or None, include_comments=False, include_tables=True,
                               favor_recall=True) or ""
    if meta is not None:
        set_title(item, meta.title)
        if meta.sitename and not item.site_name:
            item.site_name = meta.sitename[:200]
        if meta.date and not item.year:
            item.year = str(meta.date)[:4]
        if meta.author and not item.authors:
            item.authors = "\n".join(a.strip() for a in meta.author.split(";") if a.strip())
    if not item.title:
        m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
        if m:
            set_title(item, m.group(1))
    item.content_text = text.strip()


def archive_page(item: Item, url: str, html: str):
    """Keep a copy of the page: single-file archive via monolith if installed, else the raw HTML."""
    data = None
    if shutil.which(settings.MONOLITH_BIN):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "page.html"
            proc = subprocess.run([settings.MONOLITH_BIN, url, "-o", str(out), "-s", "-t", "60",
                                   "-u", settings.HTTP_USER_AGENT], capture_output=True, timeout=180)
            if proc.returncode == 0 and out.exists() and out.stat().st_size:
                data = out.read_bytes()
    if data is None:
        data = html.encode("utf-8")
    f = files.save_bytes(data, "page.html", item.farm, "text/html")
    Attachment.objects.create(item=item, file=f, role=Attachment.Role.ARCHIVE)


@handler("fetch_url")
def fetch_url(job):
    item = _item(job)
    try:
        with http_client() as client:
            resp = client.get(item.source_url)
    except httpx.HTTPError as exc:
        _fail(item, f"Could not download the page: {exc}")
        raise
    if resp.status_code in (401, 402, 403, 429, 451):
        _fail(item, f"The site refused the download (HTTP {resp.status_code}). The link is saved; "
                    "use the bookmarklet on the open page, or paste the text you need.")
        raise PermanentError("refused")
    resp.raise_for_status()
    ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
    item.source_url = str(resp.url)[:2000]
    if not item.site_name:
        item.site_name = urlparse(str(resp.url)).netloc.removeprefix("www.")[:200]
    name = urlparse(str(resp.url)).path.rsplit("/", 1)[-1] or "download"
    if ctype == "application/pdf" or str(resp.url).lower().endswith(".pdf"):
        f = files.save_bytes(resp.content, name if name.endswith(".pdf") else name + ".pdf", item.farm,
                             "application/pdf")
        Attachment.objects.create(item=item, file=f)
        item.kind = Item.Kind.PDF
        item.save()
        _pdf_text(item)
        return
    if ctype.startswith("image/"):
        f = files.save_bytes(resp.content, name, item.farm, ctype)
        Attachment.objects.create(item=item, file=f)
        item.kind = Item.Kind.IMAGE
        finish(item)
        return
    extract_html(item, resp.text, str(resp.url))
    if job.payload.get("archive"):
        archive_page(item, str(resp.url), resp.text)
        item.kind = Item.Kind.WEBPAGE
    finish(item)


@handler("process_webpage")
def process_webpage(job):
    """A page captured with the bookmarklet: the HTML as the browser showed it."""
    item = _item(job)
    att = item.attachments.filter(role=Attachment.Role.ARCHIVE).first()
    if att:
        html = files.file_path(att.file).read_text(encoding="utf-8", errors="replace")
        extract_html(item, html, item.source_url)
    finish(item)


def _pdf_text(item: Item):
    import pymupdf
    for att in item.attachments.filter(file__mime="application/pdf"):
        with pymupdf.open(files.file_path(att.file)) as doc:
            text = "\n".join(page.get_text() for page in doc)
            if not item.title and doc.metadata and doc.metadata.get("title"):
                set_title(item, doc.metadata["title"])
            if not att.file.thumb_path and len(doc):
                try:
                    pix = doc[0].get_pixmap(dpi=60)
                    rel = str(Path(att.file.path).with_name(Path(att.file.path).stem + ".thumb.png"))
                    pix.save(str(files.abs_path(rel)))
                    att.file.thumb_path = rel
                    att.file.save(update_fields=["thumb_path"])
                except Exception:  # noqa: BLE001
                    pass
        att.extracted_text = text.strip()
        att.save(update_fields=["extracted_text"])
        if not item.content_text:
            item.content_text = text.strip()[:500000]
    finish(item)


@handler("process_pdf")
def process_pdf(job):
    _pdf_text(_item(job))


@handler("process_file")
def process_file(job):
    item = _item(job)
    for att in item.attachments.all():
        if att.file.mime.startswith("text/") and att.file.size < 5_000_000:
            att.extracted_text = files.file_path(att.file).read_text(encoding="utf-8", errors="replace")
            att.save(update_fields=["extracted_text"])
    finish(item)


@handler("embed")
def embed(job):
    item = Item.objects.filter(pk=job.payload.get("item_id")).first()
    if item is None:
        return
    from .embeddings import embed_item
    embed_item(item)
