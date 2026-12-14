"""Spray programs (plan a season of foliars / drenches), the mix sheet for one spray, recording it, and the
spray-needs page that turns the season's plan into orders."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import farm_role

from . import spraying
from .forms import RecordSprayForm, SprayProgramForm
from .models import Purchase, SprayEvent, SprayProgram, TankMix


def _program(request, pk) -> SprayProgram:
    p = SprayProgram.objects.for_farm(request.farm).filter(pk=pk).select_related("tank_mix", "applicator").first()
    if p is None:
        raise Http404
    return p


def _event(request, pk) -> SprayEvent:
    e = (SprayEvent.objects.for_farm(request.farm).filter(pk=pk)
         .select_related("program__tank_mix", "program__applicator", "application").first())
    if e is None:
        raise Http404
    return e


def _date(v, default):
    try:
        return date.fromisoformat(v)
    except (TypeError, ValueError):
        return default


# ------------------------------------------------------------------------------------------------ programs
@farm_role(Role.VIEWER)
def program_list(request, farm):
    f = request.farm
    today = timezone.localdate()
    progs = (SprayProgram.objects.for_farm(f).select_related("tank_mix", "applicator")
             .annotate(n_done=Count("events", filter=Q(events__status="done")),
                       n_open=Count("events", filter=Q(events__status="planned")),
                       cost=Sum("events__application__cost")))
    nxt = {}
    for ev in SprayEvent.objects.for_farm(f).filter(status="planned").order_by("date"):
        nxt.setdefault(ev.program_id, ev)
    upcoming = (SprayEvent.objects.for_farm(f).filter(status="planned", program__active=True,
                                                      date__lte=today + timedelta(days=14))
                .select_related("program__tank_mix").order_by("date")[:20])
    return render(request, "inputs/spray_program_list.html", {
        "programs": [(p, nxt.get(p.pk)) for p in progs], "upcoming": upcoming, "today": today})


@farm_role(Role.MANAGER)
def program_edit(request, farm, pk=None):
    prog = _program(request, pk) if pk else None
    initial = None
    if prog is None:
        initial = {"start_date": timezone.localdate(), "repeat": "weekly", "until_first_frost": bool(farm_ff(request))}
        tm = TankMix.objects.visible_to(request.farm).filter(pk=request.GET.get("tank_mix") or 0).first()
        if tm:
            initial.update(tank_mix=tm, name=tm.name, method=tm.method if tm.method in dict(
                SprayProgram._meta.get_field("method").choices) else "foliar")
    form = SprayProgramForm(request.POST or None, instance=prog, farm=request.farm, initial=initial)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            created = prog is None
            obj = form.save(commit=False)
            obj.farm = request.farm
            obj.save()
            form.save_m2m()
            rebuild = created or bool(SprayProgramForm.SCHEDULE_FIELDS & set(form.changed_data))
            events = spraying.materialize(obj, rebuild_dates=rebuild)
        n_open = sum(1 for e in events if e.is_open)
        messages.success(request, f"Spray program saved — {n_open} planned spray{'s' if n_open != 1 else ''} "
                                  "on the reminder list and calendar.")
        return redirect(f"{request.farm.base_url}inputs/spray-programs/{obj.pk}/")
    return render(request, "inputs/spray_program_form.html", {"form": form, "prog": prog})


def farm_ff(request):
    return request.farm.first_frost


@farm_role(Role.VIEWER)
def program_detail(request, farm, pk):
    prog = _program(request, pk)
    today = timezone.localdate()
    events = list(prog.events.select_related("application"))
    nxt = next((e for e in events if e.is_open and e.date >= today), None) or \
        next((e for e in events if e.is_open), None)
    p = spraying.plan(prog, nxt.date if nxt else today)
    done = [e for e in events if e.status == "done"]
    totals = {
        "done": len(done), "open": sum(1 for e in events if e.is_open),
        "skipped": sum(1 for e in events if e.status == "skipped"),
        "gallons": sum((e.application.spray_volume_gal or 0 for e in done if e.application), Decimal(0)),
        "cost": sum((e.application.cost for e in done if e.application), Decimal(0)),
        "planned_cost": p.cost * sum(1 for e in events if e.is_open),
    }
    return render(request, "inputs/spray_program_detail.html", {
        "prog": prog, "events": events, "plan": p, "next": nxt, "totals": totals, "today": today})


@require_POST
@farm_role(Role.MANAGER)
def program_delete(request, farm, pk):
    prog = _program(request, pk)
    with transaction.atomic():
        prog.delete()  # planned sprays and their reminders go; recorded applications stay in the log
    messages.success(request, "Spray program deleted. Recorded applications are kept.")
    return redirect(f"{request.farm.base_url}inputs/spray-programs/")


# ------------------------------------------------------------------------------------------------ one spray
@farm_role(Role.VIEWER)
def event_detail(request, farm, pk):
    ev = _event(request, pk)
    p = spraying.plan(ev.program, ev.date)
    return render(request, "inputs/spray_event.html", {
        "ev": ev, "plan": p, "prog": ev.program, "weather": spraying._weather(request.farm, timezone.localdate()),
        "task": spraying.event_task(ev), "today": timezone.localdate()})


@farm_role(Role.HELPER)
def event_record(request, farm, pk):
    ev = _event(request, pk)
    if ev.status == SprayEvent.Status.DONE:
        messages.info(request, "This spray is already recorded.")
        return redirect(f"{request.farm.base_url}inputs/sprays/{ev.pk}/")
    p = spraying.plan(ev.program, ev.date)
    today = timezone.localdate()
    form = RecordSprayForm(request.POST or None, plan=p, farm=request.farm, initial={
        "date": today, "gallons": round(p.gallons, 2), "weather": spraying._weather(request.farm, today)})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        if ev.status == SprayEvent.Status.SKIPPED:
            spraying.reopen(ev)
        app = spraying.record(ev, request.user, actuals=form.actuals(), gallons=d["gallons"], on=d["date"],
                              batches=form.batches(), notes=d["notes"], weather=d["weather"])
        missing = app.lines.filter(recipe__isnull=False, batch__isnull=True).count()
        messages.success(request, f"Recorded — ${app.cost} of inputs; stock updated."
                         + (f" {missing} stock line(s) had no ready batch with enough left, so no batch was drawn."
                            if missing else ""))
        return redirect(f"{request.farm.base_url}inputs/sprays/{ev.pk}/")
    return render(request, "inputs/spray_record.html", {"ev": ev, "plan": p, "form": form})


@require_POST
@farm_role(Role.HELPER)
def event_skip(request, farm, pk):
    ev = _event(request, pk)
    spraying.skip(ev, request.user, request.POST.get("note", "")[:200])
    messages.success(request, "Spray skipped.")
    return redirect(request.POST.get("next") or f"{request.farm.base_url}inputs/spray-programs/{ev.program_id}/")


@require_POST
@farm_role(Role.HELPER)
def event_reopen(request, farm, pk):
    ev = _event(request, pk)
    spraying.reopen(ev)
    messages.success(request, "Spray planned again" + (" — its application was removed and the stock put back."
                                                         if ev.application_id else "."))
    return redirect(f"{request.farm.base_url}inputs/sprays/{ev.pk}/")


@require_POST
@farm_role(Role.HELPER)
def event_move(request, farm, pk):
    ev = _event(request, pk)
    new = _date(request.POST.get("date"), None)
    if new and ev.is_open:
        ev.date = new
        ev.save(update_fields=["date", "updated"])
        spraying.sync_task(ev)
        messages.success(request, f"Moved to {new:%a %b %-d}.")
    return redirect(f"{request.farm.base_url}inputs/sprays/{ev.pk}/")


# ------------------------------------------------------------------------------------------------ needs
@farm_role(Role.VIEWER)
def needs(request, farm):
    f = request.farm
    today = timezone.localdate()
    start = _date(request.GET.get("start"), today)
    _, ff = f.frost_dates_for(today.year)
    season_end = ff if ff and ff > today else date(today.year, 12, 31)
    end = _date(request.GET.get("end"), today + timedelta(days=30))
    grouped, stocks, n = spraying.needs(f, start, end)
    if request.method == "POST":
        if not request.membership.can_edit:
            from django.core.exceptions import PermissionDenied
            raise PermissionDenied("Managers and owners place orders.")
        orders = spraying.create_orders(f, grouped, request.user,
                                        expected_on=_date(request.POST.get("expected_on"), None))
        if orders:
            messages.success(request, f"{len(orders)} order{'s' if len(orders) != 1 else ''} created as "
                                      "“Ordered”. Adjust them to package sizes; mark each received when it arrives.")
        else:
            messages.info(request, "Nothing is short — no orders needed.")
        return redirect(f"{f.base_url}inputs/purchases/")
    short_total = sum((r.est_cost or 0 for _, rows in grouped for r in rows if r.short > 0), Decimal(0))
    return render(request, "inputs/spray_needs.html", {
        "grouped": grouped, "stocks": stocks, "n": n, "start": start, "end": end, "season_end": season_end,
        "today": today, "short_total": short_total,
        "any_short": any(r.short > 0 for _, rows in grouped for r in rows)})


# ------------------------------------------------------------------------------------------------ orders
@require_POST
@farm_role(Role.MANAGER)
def purchase_receive(request, farm, pk):
    p = Purchase.objects.for_farm(request.farm).filter(pk=pk).first()
    if p is None:
        raise Http404
    if p.status != Purchase.Status.RECEIVED:
        with transaction.atomic():
            p.status = Purchase.Status.RECEIVED
            p.date = _date(request.POST.get("date"), timezone.localdate())
            p.save()
        messages.success(request, "Marked received — inventory updated.")
    return redirect(f"{request.farm.base_url}inputs/purchases/")
