"""Turn whatever is pasted, dropped, uploaded or captured into library Items (fast; heavy work is queued)."""
import re

from django.db import transaction

from core import files

from .models import Attachment, Item, Shelf, Tag
from .processors import queue, queue_embed
from .search import index_item

URL_RE = re.compile(r"^(https?://\S+|www\.\S+\.\S+)$", re.I)


def parse_tags(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        value = re.split(r"[,\n]", value)
    out = []
    for v in value:
        n = Tag.normalize(v)
        if n and n not in out:
            out.append(n)
    return out


def apply_tags(item: Item, names) -> None:
    names = parse_tags(names)
    if names:
        item.tags.add(*[Tag.objects.get_or_create(name=n)[0] for n in names])


def detect_text(text: str) -> dict:
    t = text.strip()
    if "\n" not in t and URL_RE.match(t):
        return {"kind": "url", "url": t if t.lower().startswith("http") else "https://" + t}
    first, _, rest = t.partition("\n")
    if URL_RE.match(first.strip()):
        url = first.strip()
        return {"kind": "url", "url": url if url.lower().startswith("http") else "https://" + url,
                "selection": rest.strip()}
    return {"kind": "text"}


@transaction.atomic
def create_from_text(text: str, farm, user=None, shelf=Shelf.GENERAL, tags=None, archive=False,
                     title="", notes="") -> Item:
    info = detect_text(text)
    common = dict(farm=farm, shelf=shelf or Shelf.GENERAL, title=title[:500], title_locked=bool(title),
                  created_by=user)
    if info["kind"] == "url":
        if info.get("selection"):
            notes = (notes + "\n\n" if notes else "") + "> " + info["selection"].replace("\n", "\n> ")
        item = Item.objects.create(kind=Item.Kind.URL, source_url=info["url"][:2000], notes=notes, **common)
        queue("fetch_url", item, archive=archive)
    else:
        item = Item.objects.create(kind=Item.Kind.TEXT, content_text=text.strip(), notes=notes, **common)
        queue_embed(item)
    apply_tags(item, tags)
    index_item(item)
    return item


@transaction.atomic
def create_note(farm, user=None, shelf=Shelf.GENERAL, title="", notes="", tags=None) -> Item:
    item = Item.objects.create(farm=farm, kind=Item.Kind.NOTE, shelf=shelf, title=title[:500],
                               title_locked=bool(title), notes=notes, created_by=user)
    apply_tags(item, tags)
    index_item(item)
    queue_embed(item)
    return item


def create_from_upload(upload, farm, user=None, shelf=Shelf.GENERAL, tags=None, title="") -> Item:
    stored = files.save_upload(upload, farm, user)  # file copy first, outside the transaction
    with transaction.atomic():
        kind = (Item.Kind.PDF if stored.is_pdf else Item.Kind.IMAGE if stored.is_image else Item.Kind.FILE)
        item = Item.objects.create(farm=farm, kind=kind, shelf=shelf, created_by=user,
                                   title=(title or stored.original_name.rsplit(".", 1)[0].replace("_", " "))[:500],
                                   title_locked=bool(title))
        Attachment.objects.create(item=item, file=stored)
        apply_tags(item, tags)
        index_item(item)
        queue("process_pdf" if kind == Item.Kind.PDF else "process_file", item)
    return item


def add_file(item: Item, upload, user=None) -> Attachment:
    stored = files.save_upload(upload, item.farm, user)
    att = Attachment.objects.create(item=item, file=stored)
    queue("process_pdf" if stored.is_pdf else "process_file", item)
    return att


@transaction.atomic
def create_from_page_html(farm, user, url: str, title: str, html: str, selection: str = "",
                          shelf=Shelf.GENERAL, tags=None, notes="") -> Item:
    """Bookmarklet capture: the page exactly as the browser rendered it."""
    if html and "<base " not in html[:3000].lower() and url:
        html = re.sub(r"(<head[^>]*>)", rf'\1<base href="{url}">', html, count=1, flags=re.I)
    if selection:
        notes = (notes + "\n\n" if notes else "") + "> " + selection.strip().replace("\n", "\n> ")
    item = Item.objects.create(farm=farm, kind=Item.Kind.WEBPAGE if html else Item.Kind.URL, shelf=shelf,
                               source_url=url[:2000], title=title[:500], notes=notes, created_by=user)
    if html:
        f = files.save_bytes(html.encode("utf-8"), "page.html", farm, "text/html", user)
        Attachment.objects.create(item=item, file=f, role=Attachment.Role.ARCHIVE)
        queue("process_webpage", item)
    else:
        queue("fetch_url", item, archive=False)
    apply_tags(item, tags)
    index_item(item)
    return item


@transaction.atomic
def copy_item_to_farm(item: Item, farm, user=None) -> Item:
    """Copy a Core item into a farm library (to annotate or adapt). Files are copied too."""
    tags = list(item.tags.all())
    atts = list(item.attachments.select_related("file"))
    src_pk = item.pk
    new = Item.objects.get(pk=src_pk)
    new.pk = None
    new.id = None
    new.farm = farm
    new.copied_from_id = src_pk
    new.copied_version = item.version
    new.version = 1
    new.import_batch = ""
    new.pinned = False
    new.created_by = user
    new.save()
    new.tags.set(tags)
    for a in atts:
        Attachment.objects.create(item=new, file=files.copy_to_farm(a.file, farm), role=a.role,
                                  extracted_text=a.extracted_text)
    index_item(new)
    queue_embed(new)
    return new
