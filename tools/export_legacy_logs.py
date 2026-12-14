#!/usr/bin/env python3
"""Export the old project's Garden Logs into one transfer zip for `manage.py import_legacy_logs`.

    python tools/export_legacy_logs.py --db .../production.sqlite3 --media .../media [--out data/legacy-logs.zip]

Standalone (stdlib only). The old database is opened read-only. Entries with the same date and notes are collapsed into
one (the old project held copies per group); photos from every copy are merged. The parent is dropped except for titles
that say something ("Tilled and prepped"); generic "Garden Notes ..." / "Garden Log ..." titles are not kept.
Safe to re-run, e.g. after downloading the rest of the media folder.
"""
import argparse
import hashlib
import json
import re
import sqlite3
import sys
import zipfile
from pathlib import Path

VERSION = 1
GENERIC_TITLE = re.compile(r"^garden (notes|log)\b", re.I)


def title_prefix(title):
    title = (title or "").strip()
    return "" if not title or GENERIC_TITLE.match(title) else title


def export(db: Path, media: Path, out: Path) -> dict:
    con = sqlite3.connect(f"file:{Path(db).resolve()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT e.id, e.log_date, e.notes, p.title FROM log_logentry e "
        "LEFT JOIN log_logentryparent p ON p.id = e.log_entry_parent_id ORDER BY e.log_date, e.id").fetchall()
    photos = {}
    for r in con.execute("SELECT log_entry_id, photo, caption FROM log_logentryphoto ORDER BY id"):
        photos.setdefault(r["log_entry_id"], []).append((r["photo"], r["caption"] or ""))
    files = con.execute("SELECT COUNT(*) FROM log_logentryfile").fetchone()[0]
    con.close()

    entries, index = [], {}
    stats = {"rows": len(rows), "entries": 0, "duplicates_collapsed": 0, "photos_found": 0, "photos_missing": [],
             "entry_files_ignored": files}
    seen_photo = {}  # sha256 -> archive path
    media = Path(media).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for r in rows:
            notes = (r["notes"] or "").strip()
            key = (r["log_date"], notes)
            entry = index.get(key)
            if entry is None:
                entry = index[key] = {"date": r["log_date"], "notes": notes, "title": title_prefix(r["title"]),
                                      "photos": [], "source_ids": []}
                entries.append(entry)
            else:
                stats["duplicates_collapsed"] += 1
                entry["title"] = entry["title"] or title_prefix(r["title"])
            entry["source_ids"].append(r["id"])
            for rel, caption in photos.get(r["id"], []):
                src = (media / rel).resolve()
                if media not in src.parents or not src.is_file():
                    if rel not in stats["photos_missing"]:
                        stats["photos_missing"].append(rel)
                    continue
                data = src.read_bytes()
                sha = hashlib.sha256(data).hexdigest()
                if sha not in seen_photo:
                    seen_photo[sha] = f"photos/{sha[:16]}_{Path(rel).name.split('____')[-1]}"
                    z.writestr(seen_photo[sha], data)
                    stats["photos_found"] += 1
                if not any(p["sha256"] == sha for p in entry["photos"]):
                    entry["photos"].append({"sha256": sha, "path": seen_photo[sha], "caption": caption.strip()})
        stats["entries"] = len(entries)
        z.writestr("logs.json", json.dumps({"version": VERSION, "entries": entries, "report": stats}, indent=1))
    return stats


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", required=True, type=Path)
    ap.add_argument("--media", required=True, type=Path, help="the old project's MEDIA_ROOT")
    ap.add_argument("--out", type=Path, default=Path("data/legacy-logs.zip"))
    a = ap.parse_args(argv)
    s = export(a.db, a.media, a.out)
    print(f"Wrote {a.out}: {s['rows']} rows -> {s['entries']} entries ({s['duplicates_collapsed']} duplicates collapsed)")
    print(f"Photos: {s['photos_found']} bundled, {len(s['photos_missing'])} missing from the media folder")
    for m in s["photos_missing"]:
        print("  missing:", m)
    if s["entry_files_ignored"]:
        print(f"Note: {s['entry_files_ignored']} log_logentryfile rows were NOT exported (not supported).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
