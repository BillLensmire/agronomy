"""Task behaviour shared by every view: completing (with repeats), and automatic tasks created from
garden plantings and recipe batches."""
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.utils import timezone

from .models import Area, Task
from .notifications import sync_for_task
from .recurrence import next_date


@transaction.atomic
def set_completed(task: Task, done: bool, user=None) -> Task | None:
    """Tick/untick. Completing a repeating task creates the next occurrence (returned)."""
    nxt = None
    task.completed = done
    task.completed_at = timezone.now() if done else None
    task.completed_by = user if done else None
    task.status = Task.Status.DONE if done else (Task.Status.PLANNED if task.status == Task.Status.DONE else task.status)
    if done and task.repeat != "none" and task.due_date:
        new_date = next_date(task.due_date, task.repeat)
        if new_date and task.repeat_until and new_date > task.repeat_until:
            new_date = None  # the season is over: the series ends here
        if new_date:
            nxt = Task.objects.get(pk=task.pk)
            nxt.pk = nxt.id = None
            nxt.due_date = new_date
            nxt.completed = False
            nxt.completed_at = None
            nxt.completed_by = None
            nxt.status = Task.Status.PLANNED
            nxt.ics_uid = ""
            nxt.save()
            sync_for_task(nxt)
        task.repeat = "none"  # the series continues on the new task; unticking this one won't fork it
    task.save()
    sync_for_task(task)
    _notify_source(task, "on_task_completed", done, user)
    return nxt


def save_task(task: Task) -> Task:
    task.save()
    sync_for_task(task)
    _notify_source(task, "on_task_moved")
    return task


def _notify_source(task: Task, hook: str, *args) -> None:
    """Let the record behind an automatic task react (a spray event records its application when ticked,
    and follows when dragged to another day). Sources without the hook are left alone."""
    if not task.source_type_id or not task.source_id:
        return
    src = task.source_type.model_class()._default_manager.filter(pk=task.source_id).first()  # fresh, not cached
    fn = getattr(src, hook, None)
    if src is not None and callable(fn) and getattr(src, "farm_id", None) == task.farm_id:
        fn(task, *args)


def _upsert_auto(obj, key: str, farm, title: str, due, area: str, bed=None, notes="", due_time=None, done=False,
                 **extra):
    """Create or update the automatic task (obj, key) on `farm`. due=None removes an open one.
    Farm-scoped, because Core rows (crops, templates) are sources for many farms."""
    ct = ContentType.objects.get_for_model(obj)
    existing = Task.objects.filter(farm=farm, source_type=ct, source_id=obj.pk, source_key=key).first()
    if due is None:
        if existing and not existing.completed:
            existing.delete()
        return None
    if existing:
        if existing.completed:
            return existing
        changed = existing.due_date != due or existing.title != title
        existing.due_date, existing.title, existing.due_time = due, title, due_time or existing.due_time
        if done:
            existing.completed = True
            existing.status = Task.Status.DONE
        if changed or done:
            existing.save()
        return existing
    t = Task.objects.create(farm=farm, title=title[:200], due_date=due, due_time=due_time, area=area, bed=bed,
                            notes=notes, source_type=ct, source_id=obj.pk, source_key=key,
                            completed=done, status=Task.Status.DONE if done else Task.Status.PLANNED, **extra)
    if extra:
        sync_for_task(t)
    return t


PLANTING_DATES = [("start_indoors_date", "Seed indoors"), ("sow_date", "Direct sow"),
                  ("transplant_date", "Transplant"), ("first_harvest_date", "First harvest")]


def sync_planting(planting) -> None:
    """Planting dates appear on the reminder list (and calendar)."""
    for field, verb in PLANTING_DATES:
        due = getattr(planting, field) if planting.make_reminders else None
        name = planting.crop.name + (f" '{planting.variety.name}'" if planting.variety_id else "")
        _upsert_auto(planting, field, planting.farm, f"{verb}: {name} → bed {planting.bed.name}", due,
                     Area.CROPS, bed=planting.bed)
    sync_perennial_harvests(planting)


HARVEST_HORIZON_DAYS = 60


def sync_perennial_harvests(planting, today=None) -> int:
    """A perennial planting gets a 'harvest window opens' reminder each season, ~2 months ahead, for every
    harvest window (the variety's, else the crop's) from its first harvest year until its expected last year.
    Finished/failed plantings, or ones with reminders off, have their open harvest reminders removed."""
    from garden.models import Planting
    today = today or timezone.localdate()
    ct = ContentType.objects.get_for_model(planting)
    wanted = set()
    live = planting.make_reminders and planting.status not in (Planting.Status.DONE, Planting.Status.FAILED)
    if live and planting.is_perennial:
        name = planting.crop.name + (f" '{planting.variety.name}'" if planting.variety_id else "")
        for year in (today.year, today.year + 1):
            for i, (start, end) in enumerate(planting.harvest_dates(year), 1):
                if end < today or (start - today).days > HARVEST_HORIZON_DAYS:
                    continue
                if i == 1 and planting.first_harvest_date and planting.first_harvest_date.year == year:
                    continue  # the planting's own 'First harvest' reminder covers it
                key = f"harvest-{year}-{i}"
                wanted.add(key)
                label = "Harvest window opens" if i == 1 else "Second harvest opens"
                _upsert_auto(planting, key, planting.farm, f"{label}: {name} → bed {planting.bed.name}", start,
                             Area.CROPS, bed=planting.bed,
                             notes=f"Expected harvest {start:%b %-d} – {end:%b %-d}. Line up pickers, "
                                   f"U-pick signage and containers.")
    stale = (Task.objects.filter(farm=planting.farm, source_type=ct, source_id=planting.pk, completed=False,
                                 source_key__startswith="harvest-", due_date__gte=today)
             .exclude(source_key__in=wanted))
    stale.delete()
    return len(wanted)


def sync_batch(batch) -> None:
    """A batch that needs time (24 h chelate stabilization, ferment) gets a 'ready' reminder."""
    if batch.ready_at and batch.ready_at > batch.made_on:
        local = timezone.localtime(batch.ready_at)
        _upsert_auto(batch, "ready", batch.farm, f"Ready to use: {batch.recipe.name}"
                     + (f" ({batch.label})" if batch.label else ""), local.date(),
                     batch.recipe.default_area or Area.CROPS, due_time=local.time().replace(second=0, microsecond=0))
    if batch.expires_on:
        _upsert_auto(batch, "expires", batch.farm, f"Use up or discard: {batch.recipe.name}", batch.expires_on,
                     batch.recipe.default_area or Area.CROPS)


# ---------------------------------------------------------------- crop planting windows → reminders
WINDOW_VERBS = {"start_indoors": "Seed indoors", "transplant": "Transplant", "direct_sow": "Direct sow",
                "last_sow": "Last sowing"}


def add_crop_windows(farm, crop, year, user=None) -> int:
    """Put a crop's frost-relative windows for `year` on the reminder list (Crops board). Re-running updates
    the dates (e.g. after the frost dates change) without duplicating."""
    n = 0
    for key, due in crop.windows(farm, year).items():
        _upsert_auto(crop, f"{year}-{key}", farm, f"{WINDOW_VERBS[key]} window: {crop.name}", due, Area.CROPS,
                     notes="From the planting calendar (average frost dates). Check soil temperature and the "
                           "forecast before you act.", owner=user)
        n += 1
    return n


# ---------------------------------------------------------------- recurring regen templates
def generate_for_subscription(sub, today=None, horizon_days=None) -> list:
    """Create this season's task for a subscription if it has not been created yet. With horizon_days, only
    occurrences due within that many days are created (the worker); otherwise the next occurrence is."""
    from .models import FarmTemplate  # noqa: F401
    today = today or timezone.localdate()
    tpl, farm = sub.template, sub.farm
    made = []
    for year in (today.year, today.year + 1):
        due = tpl.due_for(farm, year)
        if due is None:
            continue
        until = tpl.until_for(farm, year)
        last_day = until or due
        if last_day < today:
            continue  # this year's season has passed
        if horizon_days is not None and (due - today).days > horizon_days:
            break
        key = str(year)
        if Task.objects.filter(farm=farm, source_type=ContentType.objects.get_for_model(sub), source_id=sub.pk,
                               source_key=key).exists():
            if horizon_days is None:
                break
            continue
        start = max(due, today) if until else due
        t = _upsert_auto(sub, key, farm, tpl.title, start, tpl.area, notes=tpl.notes, repeat=tpl.repeat,
                         repeat_until=until, assignee=sub.assignee)
        made.append(t)
        if horizon_days is None:
            break
    return made


def subscribe(farm, template, user=None):
    from .models import FarmTemplate
    sub, _ = FarmTemplate.objects.get_or_create(farm=farm, template=template, defaults={"assignee": None})
    if not sub.active:
        sub.active = True
        sub.save(update_fields=["active"])
    return sub, generate_for_subscription(sub)


def unsubscribe(sub):
    """Stop future reminders. Open ones already made are removed; finished ones stay as history."""
    ct = ContentType.objects.get_for_model(sub)
    Task.objects.filter(farm=sub.farm, source_type=ct, source_id=sub.pk, completed=False).delete()
    sub.delete()
