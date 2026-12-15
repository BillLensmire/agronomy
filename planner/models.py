"""Tasks = reminders = Kanban cards = calendar entries. One table, many views."""
from datetime import date, datetime, timedelta

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core.models import CoreOrFarm, FarmScoped

from .recurrence import REPEAT_CHOICES, label as repeat_label


class Area(models.TextChoices):
    SOIL = "soil", "Soil"
    CROPS = "crops", "Crops"
    PEST = "pest", "Pest & Weed"
    GENERAL = "general", "General"
    PERSONAL = "personal", "Personal"


AREA_COLORS = {"soil": "#8d5a2b", "crops": "#2f8f4f", "pest": "#c0392b", "general": "#5b6b78",
               "personal": "#7b5bc4", "water": "#1f78b4"}


class Board(FarmScoped):
    """A Kanban board per area (Phase 2 views); farms can add more (e.g. Water)."""
    name = models.CharField(max_length=60)
    area = models.CharField(max_length=10)
    color = models.CharField(max_length=9, default="#5b6b78")
    sort = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort", "name"]
        unique_together = [("farm", "area")]

    def __str__(self):
        return self.name


DEFAULT_BOARDS = [("Soil", "soil"), ("Crops", "crops"), ("Pest & Weed", "pest"), ("General", "general")]


def ensure_defaults(farm):
    for i, (name, area) in enumerate(DEFAULT_BOARDS):
        Board.objects.get_or_create(farm=farm, area=area,
                                    defaults={"name": name, "sort": i, "color": AREA_COLORS[area]})


PERSONAL = ("personal", "Personal", AREA_COLORS["personal"])


def areas_for(farm, personal=True) -> list[tuple[str, str, str]]:
    """[(area, label, color)] — the farm's boards (Soil, Crops, … and any it added), then Personal."""
    out = [(b.area, b.name, b.color) for b in Board.objects.for_farm(farm)]
    if personal and not any(a == "personal" for a, _, _ in out):
        out.append(PERSONAL)
    return out


def area_choices(farm):
    return [(a, label) for a, label, _ in areas_for(farm)]


def decorate(tasks, farm):
    """Give each task its board's label and colour (custom boards included) without a query per task."""
    info = {a: (label, color) for a, label, color in areas_for(farm)}
    tasks = list(tasks)
    for t in tasks:
        t._area_info = info.get(t.area)
    return tasks


class TaskQuerySet(models.QuerySet):
    def visible_to(self, farm, user):
        """Farm tasks plus the user's own private ones. Private tasks are never shown to others."""
        return self.filter(farm=farm).filter(Q(visibility=Task.Visibility.FARM) | Q(owner=user))


class Task(FarmScoped):
    class Visibility(models.TextChoices):
        FARM = "farm", "Everyone on the farm"
        PRIVATE = "private", "Just me"

    class Status(models.TextChoices):  # Kanban columns
        IDEAS = "ideas", "Ideas"
        PLANNED = "planned", "Planned"
        THIS_WEEK = "this_week", "This Week"
        DOING = "doing", "Doing"
        DONE = "done", "Done"

    class Priority(models.IntegerChoices):
        NONE = 0, "None"
        HIGH = 1, "High"
        MEDIUM = 2, "Medium"
        LOW = 3, "Low"

    title = models.CharField(max_length=200)
    notes = models.TextField(blank=True, help_text="Markdown")
    area = models.CharField(max_length=10, default=Area.GENERAL)
    secondary_areas = models.CharField(max_length=60, blank=True, help_text="Comma separated, e.g. pest")
    visibility = models.CharField(max_length=8, choices=Visibility.choices, default=Visibility.FARM)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="tasks_owned")
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="tasks_assigned")
    due_date = models.DateField(null=True, blank=True)
    due_time = models.TimeField(null=True, blank=True)
    priority = models.PositiveSmallIntegerField(choices=Priority.choices, default=Priority.NONE)
    repeat = models.CharField(max_length=32, choices=REPEAT_CHOICES, default="none")
    repeat_until = models.DateField(null=True, blank=True, help_text="Stop repeating after this date (blank = forever)")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PLANNED)
    completed = models.BooleanField(default=False)
    completed_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="+")
    sort = models.IntegerField(default=0)
    notify_2h = models.BooleanField("Notify 2 hours before", default=False)
    notify_1h = models.BooleanField("Notify 1 hour before", default=False)
    notify_15m = models.BooleanField("Notify 15 minutes before", default=False)
    location_url = models.URLField(blank=True)
    bed = models.ForeignKey("garden.Bed", null=True, blank=True, on_delete=models.SET_NULL, related_name="tasks")
    block = models.ForeignKey("garden.Block", null=True, blank=True, on_delete=models.SET_NULL, related_name="tasks",
                              help_text="A whole block, instead of one bed")
    # Where an automatic task came from (a planting date, a batch becoming ready, …)
    source_type = models.ForeignKey(ContentType, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    source_id = models.PositiveBigIntegerField(null=True, blank=True)
    source = GenericForeignKey("source_type", "source_id")
    source_key = models.CharField(max_length=40, blank=True, help_text="e.g. 'transplant' for a planting")
    ics_uid = models.CharField(max_length=255, blank=True, db_index=True)

    objects = TaskQuerySet.as_manager()

    class Meta:
        ordering = ["due_date", "due_time", "sort", "priority", "-created"]
        indexes = [models.Index(fields=["farm", "completed", "due_date"])]

    def __str__(self):
        return self.title

    @property
    def area_label(self):
        info = getattr(self, "_area_info", None)
        return info[0] if info else dict(Area.choices).get(self.area, self.area.title())

    @property
    def area_color(self):
        info = getattr(self, "_area_info", None)
        return info[1] if info else AREA_COLORS.get(self.area, "#5b6b78")

    @property
    def repeat_label(self):
        return repeat_label(self.repeat) if self.repeat != "none" else ""

    @property
    def has_notifications(self):
        return self.notify_2h or self.notify_1h or self.notify_15m

    def due_datetime(self):
        if not self.due_date:
            return None
        tz = timezone.get_current_timezone()
        return timezone.make_aware(datetime.combine(self.due_date, self.due_time or datetime.min.time()), tz)

    def is_overdue(self, today=None):
        today = today or timezone.localdate()
        return bool(self.due_date and not self.completed and self.due_date < today)

    def source_url(self):
        obj = self.source
        if obj is None:
            return ""
        from garden.models import Crop, Planting
        from inputs.models import RecipeBatch
        base = self.farm.base_url
        if isinstance(obj, Planting):
            return f"{base}garden/beds/{obj.bed_id}/"
        if isinstance(obj, RecipeBatch):
            return f"{base}inputs/batches/{obj.pk}/"
        if isinstance(obj, Crop):
            return f"{base}garden/crops/calendar/"
        if isinstance(obj, FarmTemplate):
            return f"{base}planner/templates/"
        if isinstance(obj, ReminderSequence):
            return f"{base}planner/sequences/{obj.pk}/use/"
        if obj.__class__.__name__ == "SprayEvent":
            return f"{base}inputs/sprays/{obj.pk}/"
        if obj.__class__.__name__ == "InventoryItem":
            return f"{base}inputs/inventory/{obj.pk}/edit/"
        if obj.__class__.__name__ == "Trial":
            return f"{base}trials/t/{obj.pk}/"
        if obj.__class__.__name__ == "WeatherDaily":
            return f"{base}weather/"
        return ""


class TaskNotification(models.Model):
    """One scheduled alert for a task (2 h / 1 h / 15 min before). Ported from U-Pick's ReminderNotification."""
    class Status(models.TextChoices):
        PENDING = "pending"
        SENT = "sent"
        FAILED = "failed"
        CANCELLED = "cancelled"

    class Kind(models.TextChoices):
        H2 = "2h", "2 hours before"
        H1 = "1h", "1 hour before"
        M15 = "15m", "15 minutes before"

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="notifications")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    kind = models.CharField(max_length=4, choices=Kind.choices)
    scheduled_for = models.DateTimeField(db_index=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    sent_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["scheduled_for"]
        unique_together = [("task", "kind")]

    OFFSETS = {"2h": timedelta(hours=2), "1h": timedelta(hours=1), "15m": timedelta(minutes=15)}


class Anchor(models.TextChoices):
    FIXED = "fixed", "A fixed date"
    LAST_FROST = "last_frost", "Average last spring frost"
    FIRST_FROST = "first_frost", "Average first fall frost"


def anchor_date(farm, year, anchor, month=None, day=None, offset_days=0):
    """A date in `year`: a fixed month/day, or the farm's average frost date ± offset. None if unknown."""
    if anchor == Anchor.FIXED:
        if not month or not day:
            return None
        try:
            base = date(year, month, day)
        except ValueError:  # Feb 29 in a common year
            base = date(year, month, 28)
    else:
        lf, ff = farm.frost_dates_for(year)
        base = lf if anchor == Anchor.LAST_FROST else ff
        if base is None:
            return None
    return base + timedelta(days=offset_days or 0)


class TaskTemplate(CoreOrFarm):
    """A recurring regenerative task ("Fall soil test", "Weekly Brix walk"), dated by a fixed day or by the
    farm's frost dates. Core templates are seeded; a farm subscribes to the ones it wants (FarmTemplate)
    and gets a reminder each year, landing on the template's board."""
    title = models.CharField(max_length=200)
    notes = models.TextField(blank=True, help_text="Markdown: why and how")
    area = models.CharField(max_length=10, default=Area.GENERAL)
    anchor = models.CharField(max_length=12, choices=Anchor.choices, default=Anchor.FIXED)
    month = models.PositiveSmallIntegerField(null=True, blank=True, help_text="For a fixed date")
    day = models.PositiveSmallIntegerField(null=True, blank=True, help_text="For a fixed date")
    offset_days = models.SmallIntegerField(default=0, help_text="Days after the anchor (negative = before)")
    repeat = models.CharField(max_length=32, choices=REPEAT_CHOICES, default="none",
                              help_text="Repeats within the season, e.g. weekly Brix checks")
    end_anchor = models.CharField(max_length=12, choices=Anchor.choices, blank=True,
                                  help_text="When the in-season repeats stop (blank = one season, no end)")
    end_month = models.PositiveSmallIntegerField(null=True, blank=True)
    end_day = models.PositiveSmallIntegerField(null=True, blank=True)
    end_offset_days = models.SmallIntegerField(default=0)
    sort = models.PositiveSmallIntegerField(default=0)
    copied_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="copies")

    class Meta:
        ordering = ["sort", "title"]

    def __str__(self):
        return self.title

    def due_for(self, farm, year):
        return anchor_date(farm, year, self.anchor, self.month, self.day, self.offset_days)

    def until_for(self, farm, year):
        if not self.end_anchor:
            return None
        return anchor_date(farm, year, self.end_anchor, self.end_month, self.end_day, self.end_offset_days)

    def when_label(self):
        def one(anchor, month, day, off):
            if anchor == Anchor.FIXED:
                return date(2001, month, day).strftime("%b %-d") if month and day else "?"
            name = "last frost" if anchor == Anchor.LAST_FROST else "first frost"
            if not off:
                return name
            wk, rem = divmod(abs(off), 7)
            amount = f"{wk} wk" if not rem else f"{abs(off)} d"
            return f"{amount} {'before' if off < 0 else 'after'} {name}"
        s = one(self.anchor, self.month, self.day, self.offset_days)
        if self.repeat != "none":
            s += f", {repeat_label(self.repeat).lower()}"
            if self.end_anchor:
                s += f" until {one(self.end_anchor, self.end_month, self.end_day, self.end_offset_days)}"
        return s


class FarmTemplate(FarmScoped):
    """A farm's subscription to a template: each year's reminder is created ahead of time by the worker."""
    template = models.ForeignKey(TaskTemplate, on_delete=models.CASCADE, related_name="subscriptions")
    active = models.BooleanField(default=True)
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="+")

    class Meta:
        unique_together = [("farm", "template")]
        ordering = ["template__sort", "template__title"]

    def __str__(self):
        return f"{self.template} @ {self.farm}"


class DigestLog(models.Model):
    """One row per (farm, user, local date) a daily digest was considered, so it is never sent twice."""
    farm = models.ForeignKey("accounts.Farm", on_delete=models.CASCADE, related_name="+")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    date = models.DateField()
    sent = models.BooleanField(default=False)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("farm", "user", "date")]


class ReminderSequence(FarmScoped):
    """A reusable chain of reminders: one lead plus followers offset forward by hours, days or weeks.
    Using it on a start date creates one Task per step (see planner/sequences.py)."""
    name = models.CharField(max_length=120)
    area = models.CharField(max_length=10, default=Area.GENERAL)
    notes = models.TextField(blank=True, help_text="Markdown, copied onto every reminder it creates")
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="+")
    lead_title = models.CharField(max_length=200)
    bed = models.ForeignKey("garden.Bed", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                            help_text="Every reminder in the sequence goes on this bed")
    block = models.ForeignKey("garden.Block", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                              help_text="Or on this whole block")
    lead_time = models.TimeField(null=True, blank=True)
    lead_sunrise = models.BooleanField(default=False, help_text="Half an hour before sunrise on the day it is used")
    notify_2h = models.BooleanField("Notify 2 hours before", default=False)
    notify_1h = models.BooleanField("Notify 1 hour before", default=False)
    notify_15m = models.BooleanField("Notify 15 minutes before", default=False)

    class Meta:
        ordering = ["name"]
        unique_together = [("farm", "name")]

    def __str__(self):
        return self.name


class SequenceStep(models.Model):
    """A follower. Reach these only through their sequence (`seq.followers`), which is farm-scoped."""
    class Unit(models.TextChoices):
        HOURS = "HOURS", "Hours"
        DAYS = "DAYS", "Days"
        WEEKS = "WEEKS", "Weeks"

    sequence = models.ForeignKey(ReminderSequence, on_delete=models.CASCADE, related_name="followers")
    position = models.PositiveSmallIntegerField(default=0)
    title = models.CharField(max_length=200)
    delta_value = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    delta_unit = models.CharField(max_length=5, choices=Unit.choices, default=Unit.DAYS)
    start_time = models.TimeField(null=True, blank=True, help_text="Required for days/weeks; hours are worked out from the lead")
    sunrise = models.BooleanField(default=False, help_text="Half an hour before sunrise on that day, instead of a fixed time")
    notify_2h = models.BooleanField("Notify 2 hours before", default=False)
    notify_1h = models.BooleanField("Notify 1 hour before", default=False)
    notify_15m = models.BooleanField("Notify 15 minutes before", default=False)

    class Meta:
        ordering = ["position", "pk"]

    def __str__(self):
        return f"{self.title} (+{self.delta_value} {self.delta_unit.lower()})"

    def clean(self):
        if self.delta_unit == self.Unit.HOURS:
            self.start_time, self.sunrise = None, False
        elif self.sunrise:
            self.start_time = None
        elif not self.start_time:
            raise ValidationError({"start_time": "A time is needed for days and weeks."})
