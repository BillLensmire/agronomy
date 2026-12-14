"""One-time copy of open reminders and to-dos from U-Pick Manager (read-only SQLite) into a farm's reminder list.

  manage.py import_upick_reminders --farm my-farm --user me@example.com --dry-run
  manage.py import_upick_reminders --farm my-farm --user me@example.com --private --area personal

Rows are tagged with import_batch "upick-reminders" (delete them with `manage.py delete_batch upick-reminders`)
and remember their U-Pick id, so running it again does not create duplicates.
"""
import sqlite3
from datetime import date, time
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import Farm, User
from planner.models import Area, Task
from planner.recurrence import REPEAT_CHOICES
from planner.services import save_task

TODO_PRIORITY = {"HIGH": 1, "MEDIUM": 2, "LOW": 3}
REPEATS = {k for k, _ in REPEAT_CHOICES}


def _date(v):
    return date.fromisoformat(v[:10]) if v else None


def _time(v):
    return time.fromisoformat(v[:8]) if v else None


class Command(BaseCommand):
    help = "Import reminders and to-dos from U-Pick Manager."

    def add_arguments(self, p):
        p.add_argument("--db", required=True, help="Path to the U-Pick Manager SQLite database (opened read-only)")
        p.add_argument("--farm", required=True)
        p.add_argument("--user", required=True, help="Email of the RegenAgro user who will own the reminders")
        p.add_argument("--upick-owner", type=int, help="Only this U-Pick user id's reminders")
        p.add_argument("--area", default=Area.GENERAL, choices=[a for a, _ in Area.choices])
        p.add_argument("--private", action="store_true", help="Make them 'just me' reminders")
        p.add_argument("--include-completed", action="store_true")
        p.add_argument("--no-todos", action="store_true", help="Skip U-Pick to-do tasks")
        p.add_argument("--batch", default="upick-reminders")
        p.add_argument("--dry-run", action="store_true")

    def handle(self, *a, **o):
        path = Path(o["db"])
        if not path.exists():
            raise CommandError(f"No U-Pick database at {path}")
        farm = Farm.objects.filter(slug=o["farm"]).first() or self.fail(f"No farm '{o['farm']}'")
        user = User.objects.filter(email__iexact=o["user"]).first() or self.fail(f"No user '{o['user']}'")
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        rows = list(self.reminders(db, o)) + ([] if o["no_todos"] else list(self.todos(db, o)))
        made = skipped = 0
        with transaction.atomic():
            for uid, fields in rows:
                if Task.objects.filter(farm=farm, ics_uid=uid).exists():
                    skipped += 1
                    continue
                if o["dry_run"]:
                    self.stdout.write(f"  {str(fields['due_date'] or '—'):<10} {fields['title'][:70]}")
                    made += 1
                    continue
                t = Task(farm=farm, owner=user, ics_uid=uid, area=o["area"], import_batch=o["batch"],
                         visibility=Task.Visibility.PRIVATE if o["private"] else Task.Visibility.FARM, **fields)
                if t.completed:
                    t.status = Task.Status.DONE
                save_task(t)
                made += 1
        verb = "would import" if o["dry_run"] else "imported"
        self.stdout.write(self.style.SUCCESS(f"{verb} {made}, skipped {skipped} already imported."))

    def fail(self, msg):
        raise CommandError(msg)

    def reminders(self, db, o):
        sql, args = "select * from reminders_reminder where 1=1", []
        if not o["include_completed"]:
            sql += " and completed=0"
        if o["upick_owner"]:
            sql += " and owner_id=?"
            args.append(o["upick_owner"])
        for r in db.execute(sql + " order by due_date, id", args):
            notes = "\n\n".join(x for x in (r["notes"], r["description"]) if x)
            yield f"upick-reminder-{r['id']}", dict(
                title=r["title"][:200], notes=notes, due_date=_date(r["due_date"]), due_time=_time(r["due_time"]),
                completed=bool(r["completed"]), priority=r["priority"] or 0,
                repeat=r["repeat"] if r["repeat"] in REPEATS else "none",
                notify_2h=bool(r["notify_2_hours_before"]), notify_1h=bool(r["notify_1_hour_before"]),
                notify_15m=bool(r["notify_15_minutes_before"]), location_url=r["location_url"] or "")

    def todos(self, db, o):
        sql = ("select t.*, l.title as list_title from schedule_todotask t "
               "left join schedule_todolist l on l.id=t.tasklist_id where 1=1")
        if not o["include_completed"]:
            sql += " and t.status != 'COMPLETED'"
        for r in db.execute(sql + " order by t.due_date, t.id"):
            notes = r["description"] or ""
            if r["list_title"]:
                notes = (f"_U-Pick list: {r['list_title']}_\n\n" + notes).strip()
            yield f"upick-todo-{r['id']}", dict(
                title=r["title"][:200], notes=notes, due_date=_date(r["due_date"]),
                completed=r["status"] == "COMPLETED", priority=TODO_PRIORITY.get(r["priority"], 0))
