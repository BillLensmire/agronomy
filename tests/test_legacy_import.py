"""Legacy garden-log export (tools/) and import (manage.py import_legacy_logs)."""
import importlib.util
import sqlite3
import zipfile
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from core.models import StoredFile
from garden.models import Bed, Observation

spec = importlib.util.spec_from_file_location("exp", Path(__file__).resolve().parent.parent / "tools/export_legacy_logs.py")
exp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exp)

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 20


@pytest.fixture
def legacy(tmp_path):
    db, media = tmp_path / "old.sqlite3", tmp_path / "media"
    (media / "g").mkdir(parents=True)
    (media / "g/a____one.png").write_bytes(PNG)
    c = sqlite3.connect(db)
    c.executescript("""
    create table log_logentryparent(id integer primary key, title text);
    create table log_logentry(id integer primary key, log_date text, notes text, log_entry_parent_id int);
    create table log_logentryphoto(id integer primary key, log_entry_id int, photo text, caption text);
    create table log_logentryfile(id integer primary key);
    insert into log_logentryparent values (1,'Garden Notes 2025'),(2,'Eberts');
    insert into log_logentry values (1,'2025-04-01','Planted peas',1),(2,'2025-04-01','Planted peas',1),
        (3,'2025-04-02','Visit',2);
    insert into log_logentryphoto values (1,1,'g/a____one.png','pea row'),(2,2,'g/a____one.png',''),
        (3,3,'g/gone.png','');
    """)
    c.commit()
    out = tmp_path / "out.zip"
    return exp.export(db, media, out), out


def test_export_collapses_duplicates_and_reports_missing(legacy):
    stats, out = legacy
    assert (stats["rows"], stats["entries"], stats["duplicates_collapsed"]) == (3, 2, 1)
    assert stats["photos_found"] == 1 and stats["photos_missing"] == ["g/gone.png"]
    assert sum(n.startswith("photos/") for n in zipfile.ZipFile(out).namelist()) == 1


def test_dry_run_writes_nothing_then_commit_then_idempotent(legacy, farm_a, farm_b, users):
    _, out = legacy
    call_command("import_legacy_logs", str(out), "--farm", farm_a.pk)
    assert not Bed.objects.exists() and not Observation.objects.exists()
    call_command("import_legacy_logs", str(out), "--farm", farm_a.pk, "--commit")
    call_command("import_legacy_logs", str(out), "--farm", farm_a.pk, "--commit")
    bed = Bed.objects.get(name="Legacy")
    assert bed.farm == farm_a and not bed.active and bed.import_batch == "legacy-logs"
    obs = {o.date.isoformat(): o for o in Observation.objects.filter(bed=bed)}
    assert len(obs) == 2
    assert obs["2025-04-01"].notes == "Planted peas\n\nPhoto: pea row"  # generic title dropped
    assert obs["2025-04-02"].notes == "Eberts\n\nVisit"  # meaningful title kept
    assert [f.farm for f in obs["2025-04-01"].photos.all()] == [farm_a]
    assert StoredFile.objects.count() == 1
    assert not Bed.objects.filter(farm=farm_b).exists()  # tenancy: other farm untouched


def test_rejects_bad_zip_and_unknown_farm(tmp_path, legacy, farm_a):
    _, out = legacy
    with pytest.raises(CommandError):
        call_command("import_legacy_logs", str(out), "--farm", 99999)
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr("logs.json", '{"version":1,"entries":[{"date":"2025-01-01","notes":"x","title":"",'
                                '"photos":[{"sha256":"a","path":"photos/../../etc/passwd","caption":""}]}]}')
    with pytest.raises(CommandError):
        call_command("import_legacy_logs", str(evil), "--farm", farm_a.pk, "--commit")
    assert not Observation.objects.exists()


def test_delete_batch_undoes_the_import(legacy, farm_a):
    _, out = legacy
    call_command("import_legacy_logs", str(out), "--farm", farm_a.pk, "--commit")
    call_command("delete_batch", "legacy-logs", "--yes")
    assert not Bed.objects.exists() and not Observation.objects.exists()


def test_observation_edit_page_shows_attached_photos(legacy, farm_a, users, login):
    _, out = legacy
    call_command("import_legacy_logs", str(out), "--farm", farm_a.pk, "--commit")
    obs = Observation.objects.get(date="2025-04-01")
    page = login(users["manager"]).get(f"/f/farm-a/garden/observations/{obs.pk}/edit/").content.decode()
    assert obs.photos.first().url() in page
