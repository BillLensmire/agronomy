"""Import the old project's Garden Logs (made by tools/export_legacy_logs.py) as Observations on a "Legacy" bed.

    manage.py import_legacy_logs data/legacy-logs.zip --farm 1 [--user bill] [--commit]

Without --commit nothing is written; it reports what would happen. Safe to repeat: an entry whose date and text already
exist on the Legacy bed is skipped. Undo with `manage.py delete_batch legacy-logs`.
"""
import json
import zipfile
from datetime import date

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import Farm
from core import files
from core.models import StoredFile
from garden.models import Bed, Observation

BATCH = "legacy-logs"
BED_NAME = "Legacy"
VERSION = 1


def compose_notes(entry) -> str:
    parts = [entry["title"]] if entry.get("title") else []
    parts.append(entry["notes"])
    caps = [p["caption"] for p in entry.get("photos", []) if p.get("caption")]
    if caps:
        parts.append("\n".join(f"Photo: {c}" for c in caps))
    return "\n\n".join(p for p in parts if p)


def load(zf: zipfile.ZipFile) -> list[dict]:
    try:
        data = json.loads(zf.read("logs.json"))
    except (KeyError, ValueError) as e:
        raise CommandError(f"Not a legacy-logs export: {e}")
    if data.get("version") != VERSION:
        raise CommandError(f"Unsupported export version {data.get('version')}")
    names = set(zf.namelist())
    for e in data["entries"]:
        date.fromisoformat(e["date"])
        for p in e.get("photos", []):
            path = p["path"]
            if not path.startswith("photos/") or ".." in path.split("/") or path not in names:
                raise CommandError(f"Bad photo path in export: {path!r}")
    return data["entries"]


def run(zip_path, farm, user=None, commit=False, log=print) -> dict:
    result = {"created": 0, "skipped": 0, "photos": 0, "bed_created": False}
    with zipfile.ZipFile(zip_path) as zf:
        entries = load(zf)
        with transaction.atomic():
            bed = Bed.objects.for_farm(farm).filter(name=BED_NAME).first()
            if bed is None:
                result["bed_created"] = True
                if commit:
                    bed = Bed.objects.create(farm=farm, name=BED_NAME, active=False, import_batch=BATCH,
                                             notes="Notes imported from the old garden log (no bed was recorded).")
            existing = set()
            if bed is not None:
                existing = set(Observation.objects.for_farm(farm).filter(bed=bed).values_list("date", "notes"))
            for e in entries:
                d, notes = date.fromisoformat(e["date"]), compose_notes(e)
                if (d, notes) in existing:
                    result["skipped"] += 1
                    continue
                existing.add((d, notes))
                result["created"] += 1
                result["photos"] += len(e.get("photos", []))
                if not commit:
                    continue
                obs = Observation.objects.create(farm=farm, bed=bed, date=d, notes=notes, observer=user,
                                                 import_batch=BATCH)
                for p in e.get("photos", []):
                    f = StoredFile.objects.filter(farm=farm, sha256=p["sha256"]).first() or files.save_bytes(
                        zf.read(p["path"]), p["path"].split("/", 1)[1].split("_", 1)[-1], farm, user=user)
                    obs.photos.add(f)
    return result


class Command(BaseCommand):
    help = "Import legacy garden logs from a zip made by tools/export_legacy_logs.py (dry run unless --commit)."

    def add_arguments(self, parser):
        parser.add_argument("zip")
        parser.add_argument("--farm", type=int, required=True, help="Farm id that receives the logs")
        parser.add_argument("--user", help="Username (email) recorded as the observer")
        parser.add_argument("--commit", action="store_true")

    def handle(self, *args, zip, farm, user, commit, **opts):
        try:
            farm = Farm.objects.get(pk=farm)
        except Farm.DoesNotExist:
            raise CommandError(f"No farm with id {farm}")
        if user:
            U = get_user_model()
            try:
                user = U.objects.get(**{U.USERNAME_FIELD: user})
            except U.DoesNotExist:
                raise CommandError(f"No user {user!r}")
        r = run(zip, farm, user or None, commit)
        verb = "Created" if commit else "Would create"
        self.stdout.write(f"Farm: {farm}. {verb} {r['created']} observations ({r['photos']} photo links), "
                          f"skipped {r['skipped']} already imported."
                          + (" Legacy bed " + ("created." if commit else "would be created.") if r["bed_created"] else ""))
        if not commit:
            self.stdout.write("Dry run: nothing written. Add --commit to import.")
