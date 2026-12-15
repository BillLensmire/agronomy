"""Phase 2 planner views over the same Task table: area Kanban boards, the All board, My tasks, the combined
calendar (month / week / agenda), recurring regen templates and crop-window reminders."""
import calendar as pycal
import copy
import re
from datetime import date, timedelta

from django import forms
from django.contrib import messages
from django.db.models import Q
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Membership, Role
from accounts.permissions import farm_role
from core.crud import Crud, FarmModelForm

from . import services
from .recurrence import occurrences
from .models import AREA_COLORS, Anchor, Board, FarmTemplate, Task, TaskTemplate, areas_for, decorate

DONE_DAYS = 14  # the Done column shows the last two weeks


def _tasks(request):
    return Task.objects.visible_to(request.farm, request.user)


def _board_tasks(request):
    cutoff = timezone.now() - timedelta(days=DONE_DAYS)
    return (_tasks(request).filter(Q(completed=False) | Q(completed_at__gte=cutoff))
            .select_related("bed", "block", "assignee").order_by("due_date", "due_time", "priority", "sort", "created"))


def _columns(tasks):
    cols = {s: [] for s, _ in Task.Status.choices}
    for t in tasks:
        cols[Task.Status.DONE if t.completed else t.status].append(t)
    return [(s, label, cols[s]) for s, label in Task.Status.choices]


@farm_role(Role.VIEWER)
def board(request, farm, area):
    areas = areas_for(request.farm)
    info = next((a for a in areas if a[0] == area), None)
    if info is None:
        raise Http404
    qs = _board_tasks(request)
    if area == "personal":
        # Personal: everything private to this user, whatever its area (visible_to already hides others' cards)
        qs = qs.filter(Q(area="personal") | Q(visibility=Task.Visibility.PRIVATE), owner=request.user)
        info = (area, "Personal", info[2])
    else:
        qs = qs.filter(area=area)
    tasks = decorate(qs, request.farm)
    return render(request, "planner/board.html", {
        "area": area, "board_name": info[1], "board_color": info[2], "columns": _columns(tasks), "areas": areas,
        "statuses": Task.Status.choices})


@farm_role(Role.VIEWER)
def all_board(request, farm):
    """One row per area (swimlanes), every column."""
    areas = areas_for(request.farm)
    tasks = decorate(_board_tasks(request), request.farm)
    known = {a for a, _, _ in areas}
    rows = []
    for a, label, color in areas:
        mine = [t for t in tasks if t.area == a]
        if a == "personal" and not mine:
            continue
        rows.append({"area": a, "label": label, "color": color, "columns": _columns(mine), "count": len(mine)})
    other = [t for t in tasks if t.area not in known]
    if other:  # e.g. the board was deleted: its cards are still here
        rows.append({"area": "", "label": "Other", "color": "#8a8f8c", "columns": _columns(other), "count": len(other)})
    return render(request, "planner/all_board.html", {"rows": rows, "areas": areas,
                                                      "statuses": Task.Status.choices})


@farm_role(Role.VIEWER)
def my_tasks(request, farm):
    today = timezone.localdate()
    qs = (_tasks(request).filter(Q(assignee=request.user) | Q(assignee__isnull=True, owner=request.user))
          .select_related("bed", "block", "assignee"))
    show_done = request.GET.get("done") == "1"
    if not show_done:
        qs = qs.filter(completed=False)
    tasks = decorate(qs.order_by("completed", "due_date", "due_time", "priority"), request.farm)
    groups = {}
    for t in tasks:
        groups.setdefault(t.area, []).append(t)
    areas = areas_for(request.farm)
    by_area = [(a, label, color, groups.pop(a)) for a, label, color in areas if a in groups]
    by_area += [(a, a.title(), "#8a8f8c", ts) for a, ts in groups.items()]
    m = request.membership
    return render(request, "planner/my_tasks.html", {
        "by_area": by_area, "today": today, "show_done": show_done, "total": len(tasks),
        "digest": bool(m and m.pk and m.daily_digest), "can_digest": bool(m and m.pk)})


@require_POST
@farm_role(Role.VIEWER)
def digest_pref(request, farm):
    m = request.membership
    if not m or not m.pk:
        raise Http404
    Membership.objects.filter(pk=m.pk).update(daily_digest=request.POST.get("on") == "1")
    messages.success(request, "Morning digest " + ("on." if request.POST.get("on") == "1" else "off."))
    return redirect(f"{request.farm.base_url}planner/mine/")


@require_POST
@farm_role(Role.HELPER)
def move_card(request, farm, pk):
    """Drag a card to another column (status) and/or another board (area)."""
    t = _tasks(request).filter(pk=pk).first()
    if t is None:
        raise Http404
    status = request.POST.get("status", "")
    area = request.POST.get("area", "")
    if area:
        if area not in {a for a, _, _ in areas_for(request.farm)}:
            return JsonResponse({"ok": False, "error": "Unknown board"}, status=400)
        t.area = area
        if area == "personal":
            t.visibility = Task.Visibility.PRIVATE
            t.owner = t.owner or request.user
    nxt = None
    if status:
        if status not in Task.Status.values:
            return JsonResponse({"ok": False, "error": "Unknown column"}, status=400)
        if status == Task.Status.DONE and not t.completed:
            t.save()
            nxt = services.set_completed(t, True, request.user)
        elif status != Task.Status.DONE and t.completed:
            t.save()
            services.set_completed(t, False)
            t.status = status
            t.save(update_fields=["status"])
        else:
            t.status = status
            services.save_task(t)
    else:
        services.save_task(t)
    if request.headers.get("Sec-Fetch-Mode") == "navigate" or request.POST.get("next"):
        nxt_url = request.POST.get("next", "")
        return redirect(nxt_url if nxt_url.startswith("/") else f"{request.farm.base_url}planner/")
    return JsonResponse({"ok": True, "area": t.area, "status": t.status,
                         "next": nxt.due_date.strftime("%a %b %-d") if nxt and nxt.due_date else None})


@require_POST
@farm_role(Role.HELPER)
def board_add(request, farm):
    """One-line add on a board column."""
    title = request.POST.get("title", "").strip()
    area = request.POST.get("area") or "general"
    status = request.POST.get("status") or Task.Status.PLANNED
    if title and area in {a for a, _, _ in areas_for(request.farm)} and status in Task.Status.values \
            and status != Task.Status.DONE:
        due = request.POST.get("due_date") or None
        if status == Task.Status.THIS_WEEK and not due:
            due = timezone.localdate().isoformat()
        services.save_task(Task(farm=request.farm, title=title[:200], area=area, status=status, owner=request.user,
                                due_date=date.fromisoformat(due) if due else None,
                                visibility=Task.Visibility.PRIVATE if area == "personal" else Task.Visibility.FARM))
    nxt = request.POST.get("next", "")
    return redirect(nxt if nxt.startswith("/") else f"{request.farm.base_url}planner/")


# ---------------------------------------------------------------- calendar
def _parse_day(value, default):
    try:
        return date.fromisoformat(value) if value else default
    except ValueError:
        return default


def calendar_entries(farm, user, start, end, hidden=(), windows=False):
    """{date: [entry]} for the calendar. Entries are tasks (coloured by area) plus, optionally, crop windows."""
    from garden.models import Crop, Planting
    qs = (Task.objects.visible_to(farm, user).filter(due_date__gte=start, due_date__lte=end)
          .exclude(area__in=list(hidden)).select_related("bed", "block").order_by("due_time", "priority", "created"))
    days = {}
    for t in decorate(qs, farm):
        days.setdefault(t.due_date, []).append({"kind": "task", "task": t})
    # later occurrences of open repeating tasks that have an end date (read-only previews, never saved)
    repeating = (Task.objects.visible_to(farm, user).exclude(repeat="none").filter(completed=False, repeat_until__isnull=False,
                                                           due_date__isnull=False, due_date__lt=end)
                 .exclude(area__in=list(hidden)).select_related("bed", "block"))
    for t in decorate(repeating, farm):
        for d in occurrences(t.due_date, t.repeat, min(t.repeat_until, end), start):
            c = copy.copy(t)
            c.due_date, c.projected = d, True
            days.setdefault(d, []).append({"kind": "task", "task": c})
    if windows and "crops" not in hidden:
        crops = Crop.objects.visible_to(farm)
        planted = set(Planting.objects.for_farm(farm).filter(year__in={start.year, end.year})
                      .values_list("crop_id", flat=True))
        if planted:
            crops = crops.filter(pk__in=planted)
        for year in sorted({start.year, end.year}):
            for c in crops:
                for key, d in c.windows(farm, year).items():
                    if start <= d <= end:
                        days.setdefault(d, []).append({"kind": "window", "label": f"{services.WINDOW_VERBS[key]}: {c.name}"})
    return days


@farm_role(Role.VIEWER)
def calendar_view(request, farm):
    from environment.models import WeatherDaily
    f = request.farm
    today = timezone.localdate()
    view = request.GET.get("view", "month")
    if view not in ("month", "week", "agenda"):
        view = "month"
    anchor = _parse_day(request.GET.get("date"), today)
    hidden = [a for a in request.GET.get("hide", "").split(",") if a]
    windows = request.GET.get("windows") == "1"
    if view == "month":
        first = anchor.replace(day=1)
        start = first - timedelta(days=(first.weekday() + 1) % 7)  # weeks start on Sunday
        last = first.replace(day=pycal.monthrange(first.year, first.month)[1])
        end = last + timedelta(days=(5 - last.weekday()) % 7)
        prev_d, next_d = (first - timedelta(days=1)).replace(day=1), last + timedelta(days=1)
        title = first.strftime("%B %Y")
    elif view == "week":
        start = anchor - timedelta(days=(anchor.weekday() + 1) % 7)
        end = start + timedelta(days=6)
        prev_d, next_d = start - timedelta(days=7), start + timedelta(days=7)
        title = f"{start:%b %-d} – {end:%b %-d, %Y}"
    else:
        start, end = anchor, anchor + timedelta(days=59)
        prev_d, next_d = anchor - timedelta(days=60), anchor + timedelta(days=60)
        title = f"{start:%b %-d} – {end:%b %-d, %Y}"
    entries = calendar_entries(f, request.user, start, end, hidden, windows)
    weather = {w.date: w for w in WeatherDaily.objects.for_farm(f).filter(date__gte=start, date__lte=end)}
    marks = {}
    for year in sorted({start.year, end.year}):
        lf, ff = f.frost_dates_for(year)
        if lf:
            marks[lf] = "Avg last frost"
        if ff:
            marks[ff] = "Avg first frost"
    days = []
    d = start
    while d <= end:
        if view != "agenda" or entries.get(d) or d in marks or (d in weather and weather[d].frost_alert):
            days.append({"date": d, "entries": entries.get(d, []), "weather": weather.get(d), "mark": marks.get(d),
                         "other": view == "month" and d.month != anchor.month, "today": d == today})
        d += timedelta(days=1)
    weeks = [days[i:i + 7] for i in range(0, len(days), 7)] if view != "agenda" else []
    areas = areas_for(f)
    toggles = []
    for a, label, color in areas:
        on = a not in hidden
        new_hidden = [h for h in hidden if h != a] if not on else hidden + [a]
        toggles.append({"area": a, "label": label, "color": color, "on": on, "hide": ",".join(new_hidden)})
    return render(request, "planner/calendar.html", {
        "view": view, "weeks": weeks, "days": days, "title": title, "anchor": anchor, "today": today,
        "prev": prev_d, "next": next_d, "toggles": toggles, "hide": ",".join(hidden), "windows": windows,
        "dows": ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"],
        "view_choices": [("month", "Month"), ("week", "Week"), ("agenda", "Agenda")]})


# ---------------------------------------------------------------- recurring regen templates
@farm_role(Role.VIEWER)
def templates(request, farm):
    f = request.farm
    subs = {s.template_id: s for s in FarmTemplate.objects.for_farm(f).select_related("assignee")}
    tpls = list(TaskTemplate.objects.visible_to(f))
    area = request.GET.get("area", "")
    if area:
        tpls = [t for t in tpls if t.area == area]
    year = timezone.localdate().year
    info = {a: (label, color) for a, label, color in areas_for(f)}
    rows = []
    for t in tpls:
        due = t.due_for(f, year)
        if due and due < timezone.localdate():
            due = t.due_for(f, year + 1)
        rows.append({"t": t, "sub": subs.get(t.pk), "next": due, "area": info.get(t.area, (t.area.title(), "#8a8f8c"))})
    return render(request, "planner/templates.html", {
        "rows": rows, "areas": areas_for(f, personal=False), "area": area,
        "missing_frost": not (f.last_frost and f.first_frost)})


@require_POST
@farm_role(Role.MANAGER)
def template_subscribe(request, farm, pk):
    t = TaskTemplate.objects.visible_to(request.farm).filter(pk=pk).first()
    if t is None:
        raise Http404
    if request.POST.get("off"):
        sub = FarmTemplate.objects.for_farm(request.farm).filter(template=t).first()
        if sub:
            services.unsubscribe(sub)
        messages.success(request, f"“{t.title}” removed from your reminders.")
    else:
        sub, made = services.subscribe(request.farm, t, request.user)
        if made:
            messages.success(request, f"“{t.title}” added: first reminder {made[0].due_date:%b %-d, %Y}.")
        else:
            messages.warning(request, f"“{t.title}” added, but no date yet: set the farm's frost dates in Farm settings.")
    return redirect(request.POST.get("next") or f"{request.farm.base_url}planner/templates/")


class TemplateForm(FarmModelForm):
    class Meta:
        model = TaskTemplate
        fields = ["title", "area", "anchor", "month", "day", "offset_days", "repeat", "end_anchor", "end_month",
                  "end_day", "end_offset_days", "sort", "notes"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.farm:
            self.fields["area"].widget = forms.Select(choices=[(a, label) for a, label, _ in
                                                               areas_for(self.farm, personal=False)])

    def clean(self):
        data = super().clean()
        if data.get("anchor") == Anchor.FIXED and not (data.get("month") and data.get("day")):
            self.add_error("month", "A fixed date needs a month and a day.")
        if data.get("end_anchor") == Anchor.FIXED and not (data.get("end_month") and data.get("end_day")):
            self.add_error("end_month", "A fixed end date needs a month and a day.")
        for m, d in (("month", "day"), ("end_month", "end_day")):
            try:
                if data.get(m) and data.get(d):
                    date(2000, data[m], data[d])
            except ValueError:
                self.add_error(d, "Not a real date.")
        return data


TEMPLATES = Crud(TaskTemplate, "template-library", "Task templates", TemplateForm.Meta.fields,
                 [("Template", "title"), ("Board", "area"), ("When", "when_label")],
                 singular="Task template", icon="🔁", app="planner", form_class=TemplateForm,
                 search_fields=("title", "notes"),
                 detail_url=lambda o, f: f"{f.base_url}planner/template-library/{o.pk}/edit/",
                 intro="Recurring regenerative jobs, dated by a fixed day or by your frost dates. Turn them on for "
                       "your farm on the <a href='../templates/'>Templates</a> page.")


class BoardForm(FarmModelForm):
    class Meta:
        model = Board
        fields = ["name", "area", "color", "sort"]
        widgets = {"color": forms.TextInput(attrs={"type": "color"})}
        help_texts = {"area": "Short code stored on each task, e.g. <code>water</code> (lowercase, max 10)."}

    def clean_area(self):
        a = self.cleaned_data["area"].strip().lower()
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,9}", a):
            raise forms.ValidationError("Use 1–10 lowercase letters, digits or _.")
        if a == "personal":
            raise forms.ValidationError("“personal” is reserved for private reminders.")
        qs = Board.objects.for_farm(self.farm).filter(area=a)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("This farm already has a board with that code.")
        return a


BOARDS = Crud(Board, "boards-setup", "Boards", BoardForm.Meta.fields,
              [("Board", "name"), ("Code", "area"), ("Colour", "color"), ("Order", "sort"),
               ("Open tasks", lambda b: Task.objects.filter(farm_id=b.farm_id, area=b.area, completed=False).count())],
              singular="Board", icon="🗂️", app="planner", form_class=BoardForm,
              detail_url=lambda o, f: f"{f.base_url}planner/boards-setup/{o.pk}/edit/",
              extra_rows=lambda r: [(["Personal 🔒", "personal", AREA_COLORS["personal"], "built in",
                                      Task.objects.visible_to(r.farm, r.user).filter(
                                          Q(area="personal") | Q(visibility=Task.Visibility.PRIVATE),
                                          owner=r.user, completed=False).count()],
                                     f"{r.farm.base_url}planner/b/personal/")],
              intro="Every task lives on one board (its area). Add a board for anything you track separately, "
                    "e.g. Water or U-Pick. Deleting a board keeps its tasks: they show under “Other” on the All board.")


# ---------------------------------------------------------------- crop windows → reminders
@require_POST
@farm_role(Role.MANAGER)
def crop_windows(request, farm):
    from garden.models import Crop
    year = int(request.POST.get("year") or timezone.localdate().year)
    ids = request.POST.getlist("crop")
    crops = Crop.objects.visible_to(request.farm).filter(pk__in=ids)
    if not (request.farm.last_frost and request.farm.first_frost):
        messages.error(request, "Set the farm's average frost dates first.")
    else:
        n = sum(services.add_crop_windows(request.farm, c, year, request.user) for c in crops)
        messages.success(request, f"{n} planting-window reminder{'s' if n != 1 else ''} on the Crops board.")
    return redirect(f"{request.farm.base_url}garden/crops/calendar/?year={year}")
