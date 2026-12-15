"""Reminders — the U-Pick Manager list (Past Due / Today / Tomorrow / Upcoming) over the unified Task table."""
import copy
from collections import OrderedDict
from datetime import date, timedelta

from django import forms
from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import farm_role
from core.crud import FarmModelForm

from . import ics
from .models import Area, Task, area_choices, areas_for, decorate
from .recurrence import occurrences
from .services import save_task, set_completed


class TaskForm(FarmModelForm):
    class Meta:
        model = Task
        fields = ["title", "due_date", "due_time", "area", "secondary_areas", "visibility", "assignee", "priority",
                  "repeat", "repeat_until", "bed", "block", "notify_2h", "notify_1h", "notify_15m", "status", "location_url", "notes"]
        widgets = {"area": forms.Select(choices=Area.choices), "notes": forms.Textarea(attrs={"rows": 4})}
        labels = {"status": "Board column"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.farm:
            self.fields["area"].widget = forms.Select(choices=area_choices(self.farm))

    def clean(self):
        data = super().clean()
        if data.get("bed") and data.get("block"):
            self.add_error("block", "Pick a bed or a block, not both.")
        return data


def _tasks(request):
    return Task.objects.visible_to(request.farm, request.user)


def _get(request, pk) -> Task:
    t = _tasks(request).filter(pk=pk).first()
    if t is None:
        raise Http404
    return t


def _group(tasks, farm=None):
    out = OrderedDict()
    for t in decorate(tasks, farm) if farm else tasks:
        out.setdefault(t.due_date, []).append(t)
    return list(out.items())


def _projected(open_qs, today):
    """Later occurrences of repeating reminders that have an end date, so the list shows every one until then.
    They are read-only copies: ticking the real reminder creates the next one, as always."""
    out = []
    for t in open_qs.exclude(repeat="none").filter(repeat_until__isnull=False, due_date__isnull=False):
        for d in occurrences(t.due_date, t.repeat, t.repeat_until, today):
            c = copy.copy(t)
            c.due_date, c.projected = d, True
            out.append(c)
    return out


BLANK_DAYS = 21  # today plus the next 20 days always have a slot to type a quick reminder into


def _with_blank_days(groups, today):
    """Upcoming groups plus an empty day for each of the 21 days from today that has nothing on it."""
    by_day = dict(groups)
    for i in range(2, BLANK_DAYS):  # today and tomorrow have their own sections
        by_day.setdefault(today + timedelta(days=i), [])
    return sorted(by_day.items())


@farm_role(Role.VIEWER)
def reminder_list(request, farm):
    today = timezone.localdate()
    tomorrow = today + timedelta(days=1)
    qs = _tasks(request).select_related("bed", "block", "assignee")
    area = request.GET.get("area", "")
    if area:
        qs = qs.filter(area=area)
    who = request.GET.get("who", "")
    if who == "mine":
        qs = qs.filter(assignee=request.user) | qs.filter(assignee__isnull=True, owner=request.user)
    show_done = request.GET.get("done") == "1"
    open_qs = qs.filter(completed=False)
    order = ("due_date", "due_time", "priority", "sort", "created")
    ahead = _projected(open_qs, today)

    def merged(real, lo, hi=None):
        """The real reminders in the range plus the projected ones, in the usual order."""
        extra = [c for c in ahead if c.due_date >= lo and (hi is None or c.due_date <= hi)]
        key = lambda t: (t.due_date, t.due_time is None, t.due_time or timezone.now().time(), t.priority, t.sort)
        return sorted(list(real) + extra, key=key) if extra else real
    sections = [
        ("pastdue", "Past Due", _group(open_qs.filter(due_date__lt=today).order_by(*order), request.farm)),
        ("today", "Today", _group(merged(open_qs.filter(due_date=today).order_by(*order), today, today), request.farm) or [(today, [])]),
        ("tomorrow", "Tomorrow", _group(merged(open_qs.filter(due_date=tomorrow).order_by(*order), tomorrow, tomorrow), request.farm) or [(tomorrow, [])]),
        ("upcoming", "Upcoming", _with_blank_days(
            _group(merged(open_qs.filter(due_date__gt=tomorrow).order_by(*order), tomorrow + timedelta(days=1)), request.farm), today)),
        ("nodate", "No date", [(None, decorate(open_qs.filter(due_date__isnull=True).order_by("priority", "created"), request.farm))]),
    ]
    if show_done:
        recent = qs.filter(completed=True, completed_at__gte=timezone.now() - timedelta(days=30)).order_by("-completed_at")
        sections.append(("completed", "Completed (last 30 days)", [(None, decorate(recent, request.farm))]))
    sections = [(k, label, groups) for k, label, groups in sections
                if k in ("today", "tomorrow", "upcoming") or any(ts for _, ts in groups)]
    return render(request, "planner/reminders.html", {
        "sections": sections, "today": today, "area": area, "who": who, "show_done": show_done,
        "areas": areas_for(request.farm),
        "add_area": area or Area.PERSONAL, "qs": request.GET.urlencode()})


@require_POST
@farm_role(Role.HELPER)
def quick_add(request, farm):
    title = request.POST.get("title", "").strip()
    if not title:
        return redirect(request.POST.get("next") or f"{request.farm.base_url}reminders/")
    due = request.POST.get("due_date") or None
    area = request.POST.get("area") or Area.PERSONAL
    t = Task(farm=request.farm, title=title[:200], due_date=date.fromisoformat(due) if due else None, area=area,
             owner=request.user, visibility=Task.Visibility.PRIVATE if area == Area.PERSONAL else Task.Visibility.FARM)
    save_task(t)
    return redirect(request.POST.get("next") or f"{request.farm.base_url}reminders/?{request.POST.get('qs', '')}")


@require_POST
@farm_role(Role.HELPER)
def toggle(request, farm, pk):
    t = _get(request, pk)
    done = request.POST.get("completed", "1") == "1"
    nxt = set_completed(t, done, request.user)
    return JsonResponse({"ok": True, "completed": t.completed,
                         "next": nxt.due_date.strftime("%a %b %-d") if nxt and nxt.due_date else None})


@require_POST
@farm_role(Role.HELPER)
def move(request, farm, pk):
    t = _get(request, pk)
    val = request.POST.get("due_date", "")
    days = request.POST.get("days", "")
    if days:
        base = max(t.due_date or timezone.localdate(), timezone.localdate()) if days != "0" else timezone.localdate()
        t.due_date = base + timedelta(days=int(days))
    elif val in ("", "none"):
        t.due_date = None
    else:
        try:
            t.due_date = date.fromisoformat(val)
        except ValueError:
            return JsonResponse({"ok": False, "error": "Bad date"}, status=400)
    save_task(t)
    if request.headers.get("Sec-Fetch-Mode") == "navigate":
        return redirect(request.POST.get("next") or f"{request.farm.base_url}reminders/")
    return JsonResponse({"ok": True, "due_date": t.due_date.isoformat() if t.due_date else None})


@farm_role(Role.HELPER)
def edit(request, farm, pk=None):
    t = _get(request, pk) if pk else None
    initial = None
    if t is None:
        initial = {"due_date": request.GET.get("date") or timezone.localdate(), "area": request.GET.get("area") or Area.PERSONAL}
        if initial["area"] == Area.PERSONAL:
            initial["visibility"] = Task.Visibility.PRIVATE
        if request.GET.get("bed"):
            initial["bed"] = request.GET["bed"]
            initial["area"] = request.GET.get("area") or "crops"
    form = TaskForm(request.POST or None, instance=t, farm=request.farm, initial=initial)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        if obj.pk is None:
            obj.farm = request.farm
            obj.owner = request.user
        if obj.area == Area.PERSONAL:
            obj.visibility = Task.Visibility.PRIVATE
        save_task(obj)
        # the board column and the done switch are the same thing
        if obj.status == Task.Status.DONE and not obj.completed:
            set_completed(obj, True, request.user)
        elif obj.completed and obj.status != Task.Status.DONE:
            status = obj.status
            set_completed(obj, False)
            obj.status = status
            obj.save(update_fields=["status"])
        messages.success(request, "Reminder saved.")
        nxt = request.POST.get("next", "")
        return redirect(nxt if nxt.startswith("/") else f"{request.farm.base_url}reminders/")
    return render(request, "planner/task_form.html", {"form": form, "t": t, "next": request.GET.get("next", "")})


@farm_role(Role.HELPER)
def delete(request, farm, pk):
    t = _get(request, pk)
    if request.method == "POST":
        t.delete()
        messages.success(request, "Reminder deleted.")
        nxt = request.POST.get("next", "")
        return redirect(nxt if nxt.startswith("/") else f"{request.farm.base_url}reminders/")
    return render(request, "core/confirm_delete.html", {"obj": t, "what": "Reminder",
                                                        "cancel": f"{request.farm.base_url}reminders/"})


@require_POST
@farm_role(Role.HELPER)
def import_ics(request, farm):
    up = request.FILES.get("file")
    if not up:
        return JsonResponse({"ok": False, "message": "No file"}, status=400)
    try:
        events = ics.parse(up.read().decode("utf-8", errors="replace"))
    except Exception as exc:  # noqa: BLE001
        return JsonResponse({"ok": False, "message": f"Could not read the calendar file: {exc}"}, status=400)
    made = skipped = 0
    area = request.POST.get("area") or Area.GENERAL
    for e in events:
        if e["uid"] and Task.objects.filter(farm=request.farm, ics_uid=e["uid"], owner=request.user).exists():
            skipped += 1
            continue
        t = Task(farm=request.farm, owner=request.user, title=e["title"], due_date=e["due_date"], due_time=e["due_time"],
                 notes=e["notes"], priority=e["priority"], completed=e["completed"], location_url=e["location_url"],
                 ics_uid=e["uid"], repeat=e["repeat"], area=area,
                 visibility=Task.Visibility.PRIVATE if area == Area.PERSONAL else Task.Visibility.FARM)
        if t.completed:
            t.status = Task.Status.DONE
            t.completed_at = timezone.now()
        save_task(t)
        made += 1
    msg = f"Imported {made} reminder{'s' if made != 1 else ''}" + (f"; skipped {skipped} already imported" if skipped else "")
    return JsonResponse({"ok": True, "message": msg + "."})
