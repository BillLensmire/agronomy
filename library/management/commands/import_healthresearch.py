"""Copy selected items from a HealthResearch library (read-only SQLite) into RegenAgro.

Examples
  manage.py import_healthresearch --list
  manage.py import_healthresearch advancing-eco-agriculture --to core --shelf crops --dry-run
  manage.py import_healthresearch foliar-spray --farm my-farm --ids 3,4,5 --shelf crops
  manage.py import_healthresearch soil-health --to core --query "brix" --kinds pdf,webpage

Every imported row gets import_batch "hr-<library>" (or --batch), so `manage.py delete_batch hr-<library>`
removes the whole import again. The HealthResearch database and files are only read, never changed.
"""
import os
import sqlite3
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import Farm
from core import files
from library.capture import apply_tags
from library.models import Attachment, Item, Shelf
from library.processors import queue, queue_embed
from library.search import index_item

KIND_MAP = {"note": "note", "text": "text", "url": "url", "webpage": "webpage", "pdf": "pdf", "image": "image"}


def research_home() -> Path:
    return Path(os.environ.get("RESEARCH_HOME", "~/Research")).expanduser()


class Command(BaseCommand):
    help = "Import items from a HealthResearch library (read-only)."

    def add_arguments(self, p):
        p.add_argument("library", nargs="?", help="HealthResearch library slug")
        p.add_argument("--list", action="store_true", help="List libraries and item counts")
        dest = p.add_mutually_exclusive_group()
        dest.add_argument("--to", choices=["core"], help="Import into the Core Library")
        dest.add_argument("--farm", help="Import into this farm's library (slug)")
        p.add_argument("--shelf", default="general", choices=[c for c, _ in Shelf.choices])
        p.add_argument("--ids", help="Comma-separated item ids (default: all that match)")
        p.add_argument("--query", help="Only items whose title or notes contain this text")
        p.add_argument("--kinds", help="Only these kinds, e.g. pdf,webpage,text")
        p.add_argument("--max-file-mb", type=float, default=50,
                       help="Skip attachments larger than this (item still imported, with a note)")
        p.add_argument("--limit", type=int)
        p.add_argument("--batch", help="Import batch name (default hr-<library>)")
        p.add_argument("--tag", action="append", default=[], help="Extra tag(s) to add")
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--home", default=str(research_home()), help="RESEARCH_HOME (default ~/Research)")

    def handle(self, *a, **o):
        libs = Path(o["home"]) / "libraries"
        if o["list"] or not o["library"]:
            for d in sorted(libs.glob("*/db.sqlite3")):
                n = self.connect(d).execute("select count(*) from library_item").fetchone()[0]
                self.stdout.write(f"{d.parent.name:32} {n:>7} items")
            return
        if not (o["to"] or o["farm"]):
            raise CommandError("Choose a destination: --to core or --farm <slug>")
        lib_dir = libs / o["library"]
        if not (lib_dir / "db.sqlite3").exists():
            raise CommandError(f"No HealthResearch library at {lib_dir}")
        farm = None
        if o["farm"]:
            farm = Farm.objects.filter(slug=o["farm"]).first()
            if farm is None:
                raise CommandError(f"No farm '{o['farm']}'")
        db = self.connect(lib_dir / "db.sqlite3")
        rows = self.select(db, o)
        batch = o["batch"] or f"hr-{o['library']}"[:60]
        max_bytes = int(o["max_file_mb"] * 1e6)
        self.stdout.write(f"{len(rows)} item(s) from {o['library']} → {'Core' if farm is None else farm.name} "
                          f"(shelf {o['shelf']}, batch {batch})")
        made = skipped = 0
        for r in rows:
            if Item.objects.filter(farm=farm, source_ref=self.ref(o["library"], r["id"])).exists():
                skipped += 1
                continue
            atts = db.execute("select * from library_attachment where item_id=? order by id", (r["id"],)).fetchall()
            if o["dry_run"]:
                mb = sum(x["size"] for x in atts) / 1e6
                self.stdout.write(f"  [{r['id']}] {r['kind']:8} {(r['title'] or '')[:70]}  ({len(atts)} file, {mb:.1f} MB)")
                made += 1
                continue
            self.import_item(db, lib_dir, r, atts, farm, o, batch, max_bytes)
            made += 1
        verb = "would import" if o["dry_run"] else "imported"
        self.stdout.write(self.style.SUCCESS(f"{verb} {made}, skipped {skipped} already imported."))

    @staticmethod
    def ref(library, pk):
        return f"hr:{library}:{pk}"[:120]

    @staticmethod
    def connect(path):
        c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        c.row_factory = sqlite3.Row
        return c

    def select(self, db, o):
        sql, args = "select * from library_item where 1=1", []
        if o["ids"]:
            ids = [int(x) for x in o["ids"].split(",") if x.strip()]
            sql += f" and id in ({','.join('?' * len(ids))})"
            args += ids
        if o["query"]:
            sql += " and (title like ? or notes like ?)"
            args += [f"%{o['query']}%"] * 2
        if o["kinds"]:
            kinds = [k.strip() for k in o["kinds"].split(",")]
            sql += f" and kind in ({','.join('?' * len(kinds))})"
            args += kinds
        sql += " order by id"
        if o["limit"]:
            sql += f" limit {int(o['limit'])}"
        return db.execute(sql, args).fetchall()

    @transaction.atomic
    def import_item(self, db, lib_dir, r, atts, farm, o, batch, max_bytes):
        keys = r.keys()
        meta = []
        for k, label in (("journal", "Journal"), ("doi", "DOI"), ("pmid", "PMID")):
            if k in keys and r[k]:
                meta.append(f"{label}: {r[k]}")
        abstract = r["abstract"] if "abstract" in keys else ""
        notes = (r["notes"] or "").strip()
        if abstract:
            notes = (notes + "\n\n**Abstract.** " + abstract).strip()
        if meta:
            notes = (notes + "\n\n" + " · ".join(meta)).strip()
        item = Item.objects.create(
            farm=farm, shelf=o["shelf"], kind=KIND_MAP.get(r["kind"], "file"), title=(r["title"] or "")[:500],
            title_locked=bool(r["title"]), notes=notes, content_text=r["content_text"] or "",
            source_url=(r["source_url"] or "")[:2000], site_name=(r["site_name"] or "")[:200] if "site_name" in keys else "",
            authors=r["authors"] if "authors" in keys else "", year=(r["year"] or "")[:10] if "year" in keys else "",
            pinned=bool(r["pinned"]), import_batch=batch, source_ref=self.ref(o["library"], r["id"]))
        tags = [t[0] for t in db.execute(
            "select t.name from library_tag t join library_item_tags it on it.tag_id=t.id where it.item_id=?",
            (r["id"],))]
        apply_tags(item, tags + o["tag"])
        texts, missing = [], []
        for a in atts:
            path = Path(a["path"]) if a["linked"] else lib_dir / a["path"]
            if a["size"] > max_bytes:
                missing.append(f"{a['original_name']} ({a['size'] / 1e6:.0f} MB, over the size limit)")
                continue
            if not path.exists():
                missing.append(f"{a['original_name']} (file not found)")
                continue
            f = files.save_path(path, farm)
            role = Attachment.Role.ARCHIVE if a["role"] in ("archive", "firefox") else Attachment.Role.ORIGINAL
            text = a["ocr_text"] or ""
            Attachment.objects.create(item=item, file=f, role=role, extracted_text=text)
            texts.append(text)
        if not item.content_text and any(texts):
            item.content_text = "\n\n".join(t for t in texts if t)
        if missing:
            item.notes = (item.notes + "\n\n_Not copied from HealthResearch:_ " + "; ".join(missing)).strip()
        item.save()
        index_item(item)
        if not item.content_text and item.attachments.filter(file__mime="application/pdf").exists():
            queue("process_pdf", item)  # extract text in the worker
        else:
            queue_embed(item)
        return item
