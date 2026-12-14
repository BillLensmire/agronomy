"""Hypotheses, trials, recommendations and season comparison, under /f/<farm>/trials/."""
from datetime import date

from django.contrib import messages
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Role
from core.charts import column_chart, line_chart
from accounts.permissions import farm_role
from garden.models import Bed, Crop, Planting
from knowledge.models import Claim

from . import measure, services
from .models import Direction, Hypothesis, Metric, Recommendation, Trial


def _base(request):
    return f"{request.farm.base_url}trials/"


def _claims(request):
    return Claim.objects.visible_to(request.farm).filter(status=Claim.Status.ACCEPTED)


def _date(s, default=None):
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        return default


def _beds(request, key):
    ids = [i for i in request.POST.getlist(key) if i.isdigit()]
    return list(Bed.objects.for_farm(request.farm).filter(pk__in=ids))


def _claim_ids(request):
    ids = [i for i in request.POST.getlist("claims") if i.isdigit()]
    return list(_claims(request).filter(pk__in=ids))


# ----------------------------------------------------------------------------- hypotheses
@farm_role(Role.VIEWER)
def home(request, farm):
    f = request.farm
    status = request.GET.get("status", "")
    qs = Hypothesis.objects.for_farm(f).annotate(n_trials=Count("trials"))
    if status:
        qs = qs.filter(status=status)
    outcomes = {}
    for h, o in Trial.objects.for_farm(f).exclude(outcome="").values_list("hypothesis_id", "outcome"):
        outcomes.setdefault(h, []).append(o)
    rows = [{"h": h, "outcomes": outcomes.get(h.pk, [])} for h in qs.prefetch_related("claims")]
    return render(request, "trials/home.html", {
        "rows": rows, "status": status, "statuses": Hypothesis.Status.choices,
        "open_recs": Recommendation.objects.for_farm(f).filter(status=Recommendation.Status.OPEN).count(),
        "running": Trial.objects.for_farm(f).filter(outcome="").select_related("hypothesis")[:6]})


@farm_role(Role.MANAGER)
def hypothesis_new(request, farm):
    f = request.farm
    if request.method == "POST":
        text = request.POST.get("statement", "").strip()
        if not text:
            messages.error(request, "Say what you expect to happen: “If I …, then … will go up/down”.")
        else:
            h = Hypothesis.objects.create(
                farm=f, statement=text[:300], practice=request.POST.get("practice", "").strip(),
                metric=request.POST.get("metric") if request.POST.get("metric") in Metric.values else Metric.BRIX,
                direction=request.POST.get("direction") if request.POST.get("direction") in Direction.values else Direction.UP,
                created_by=request.user)
            h.claims.set(_claim_ids(request))
            messages.success(request, "Hypothesis saved. Add a trial when you're ready to test it.")
            return redirect(h.url())
    pre = _claims(request).filter(pk=request.GET.get("claim") or 0).first()
    return render(request, "trials/hypothesis_new.html", {
        "metrics": Metric.choices, "directions": Direction.choices, "pre": pre,
        "claims": _claims(request).order_by("topic", "statement")[:400],
        "statement": (f"If I apply this on my beds, then … — testing: {pre.statement}" if pre else "")})


def _h(request, pk):
    return get_object_or_404(Hypothesis.objects.for_farm(request.farm), pk=pk)


@farm_role(Role.VIEWER)
def hypothesis_detail(request, farm, pk):
    h = _h(request, pk)
    return render(request, "trials/hypothesis.html", {
        "h": h, "trials": h.trials.all(), "claims_in": h.claims.all(), "metrics": Metric.choices,
        "directions": Direction.choices, "statuses": Hypothesis.Status.choices,
        "claims": _claims(request).order_by("topic", "statement")[:400],
        "recs": h.recommendations.all(), "beds": Bed.objects.for_farm(request.farm).filter(active=True)})


@require_POST
@farm_role(Role.MANAGER)
def hypothesis_save(request, farm, pk):
    h = _h(request, pk)
    p = request.POST
    h.statement = p.get("statement", h.statement).strip()[:300] or h.statement
    h.practice = p.get("practice", h.practice).strip()
    if p.get("metric") in Metric.values:
        h.metric = p["metric"]
    if p.get("direction") in Direction.values:
        h.direction = p["direction"]
    if p.get("status") in Hypothesis.Status.values:
        h.status = p["status"]
    h.save()
    if "claims_present" in p:
        h.claims.set(_claim_ids(request))
    messages.success(request, "Saved.")
    return redirect(h.url())


@require_POST
@farm_role(Role.MANAGER)
def hypothesis_delete(request, farm, pk):
    _h(request, pk).delete()
    messages.success(request, "Hypothesis and its trials deleted.")
    return redirect(_base(request))


# ----------------------------------------------------------------------------- trials
@require_POST
@farm_role(Role.MANAGER)
def trial_new(request, farm, pk):
    h = _h(request, pk)
    name = request.POST.get("name", "").strip() or f"{h.statement[:60]} — {timezone.localdate().year}"
    t = Trial.objects.create(farm=request.farm, hypothesis=h, name=name[:120],
                             start_date=_date(request.POST.get("start_date"), timezone.localdate()))
    t.treatment_beds.set(_beds(request, "treatment"))
    t.control_beds.set([b for b in _beds(request, "control") if b not in t.treatment_beds.all()])
    if h.status == Hypothesis.Status.IDEA:
        h.status = Hypothesis.Status.RUNNING
        h.save(update_fields=["status", "updated"])
    return redirect(t.url())


def _t(request, pk):
    return get_object_or_404(Trial.objects.for_farm(request.farm).select_related("hypothesis"), pk=pk)


@farm_role(Role.VIEWER)
def trial_detail(request, farm, pk):
    t = _t(request, pk)
    return render(request, "trials/trial.html", {
        "t": t, "h": t.hypothesis, "r": measure.trial_results(t),
        "chart": line_chart(measure.trial_series(t), label=f"{t.hypothesis.get_metric_display()}: treatment and control beds",
                            y_label=measure.UNITS[t.hypothesis.metric].strip() or t.hypothesis.get_metric_display()), "outcomes": Trial.Outcome.choices[1:],
        "beds": Bed.objects.for_farm(request.farm).filter(active=True),
        "treat_ids": set(t.treatment_beds.values_list("pk", flat=True)),
        "ctrl_ids": set(t.control_beds.values_list("pk", flat=True))})


@require_POST
@farm_role(Role.MANAGER)
def trial_save(request, farm, pk):
    t = _t(request, pk)
    t.name = request.POST.get("name", t.name).strip()[:120] or t.name
    t.start_date = _date(request.POST.get("start_date"), t.start_date)
    t.end_date = _date(request.POST.get("end_date"), None)
    t.notes = request.POST.get("notes", t.notes)
    t.save()
    services.sync_trial(t)
    treat = _beds(request, "treatment")
    t.treatment_beds.set(treat)
    t.control_beds.set([b for b in _beds(request, "control") if b not in treat])
    messages.success(request, "Saved.")
    return redirect(t.url())


@require_POST
@farm_role(Role.MANAGER)
def trial_conclude(request, farm, pk):
    t = _t(request, pk)
    if request.POST.get("reopen"):
        t.outcome, t.concluded = "", None
    elif request.POST.get("outcome") in Trial.Outcome.values:
        t.outcome = request.POST["outcome"]
        t.outcome_note = request.POST.get("outcome_note", "").strip()
        t.concluded = timezone.localdate()
        t.end_date = t.end_date or t.concluded
    t.save()
    services.sync_trial(t)
    h = t.hypothesis
    if h.status != Hypothesis.Status.ABANDONED:
        h.status = (Hypothesis.Status.RUNNING if h.trials.filter(outcome="").exists()
                    else Hypothesis.Status.CONCLUDED)
        h.save(update_fields=["status", "updated"])
    messages.success(request, "Outcome recorded." if t.outcome else "Trial reopened.")
    return redirect(t.url())


@require_POST
@farm_role(Role.MANAGER)
def trial_delete(request, farm, pk):
    t = _t(request, pk)
    h = t.hypothesis
    t.delete()
    return redirect(h.url())


# ----------------------------------------------------------------------------- recommendations
@farm_role(Role.VIEWER)
def recs(request, farm):
    f = request.farm
    status = request.GET.get("status", "open")
    qs = Recommendation.objects.for_farm(f).select_related("bed").prefetch_related("claims")
    if status in Recommendation.Status.values:
        qs = qs.filter(status=status)
    rated = Recommendation.objects.for_farm(f).exclude(feedback="").values_list("feedback").annotate(n=Count("id"))
    return render(request, "trials/recs.html", {
        "recs": qs, "status": status, "statuses": Recommendation.Status.choices, "feedbacks": Recommendation.Feedback.choices[1:],
        "rated": dict(rated)})


@farm_role(Role.MANAGER)
def rec_new(request, farm):
    f = request.farm
    if request.method == "POST":
        title = request.POST.get("title", "").strip()
        if not title:
            messages.error(request, "Give the recommendation a title.")
        else:
            bed = Bed.objects.for_farm(f).filter(pk=request.POST.get("bed") or 0).first()
            r = Recommendation.objects.create(farm=f, title=title[:200], body=request.POST.get("body", ""), bed=bed,
                                              created_by=request.user)
            claims = _claim_ids(request)
            r.claims.set(claims)
            r.reasons = [{"label": f"Claim: {c.statement[:110]}", "url": f"{f.base_url}knowledge/?claim={c.pk}"} for c in claims]
            r.save(update_fields=["reasons"])
            return redirect(f"{_base(request)}recs/")
    return render(request, "trials/rec_new.html", {
        "beds": Bed.objects.for_farm(f).filter(active=True), "claims": _claims(request).order_by("topic", "statement")[:400]})


def _r(request, pk):
    return get_object_or_404(Recommendation.objects.for_farm(request.farm), pk=pk)


@require_POST
@farm_role(Role.HELPER)
def rec_feedback(request, farm, pk):
    r = _r(request, pk)
    if request.POST.get("feedback") in Recommendation.Feedback.values:
        r.feedback = request.POST["feedback"]
        r.feedback_note = request.POST.get("feedback_note", "").strip()[:500]
        if r.feedback and r.status == Recommendation.Status.OPEN:
            r.status = Recommendation.Status.DONE
        r.save()
    return redirect(f"{_base(request)}recs/?status=all")


@require_POST
@farm_role(Role.HELPER)
def rec_status(request, farm, pk):
    r = _r(request, pk)
    if request.POST.get("status") in Recommendation.Status.values:
        r.status = request.POST["status"]
        r.save(update_fields=["status", "updated"])
    return redirect(request.POST.get("next") or f"{_base(request)}recs/")


@require_POST
@farm_role(Role.MANAGER)
def rec_delete(request, farm, pk):
    _r(request, pk).delete()
    return redirect(f"{_base(request)}recs/?status=all")


# ----------------------------------------------------------------------------- seasons
@farm_role(Role.VIEWER)
def seasons(request, farm):
    f = request.farm
    crops = Crop.objects.visible_to(f).filter(pk__in=Planting.objects.for_farm(f).values("crop")).order_by("name")
    crop = crops.filter(pk=request.GET.get("crop") or 0).first() or crops.first()
    rows = measure.season_rows(f, crop) if crop else []
    charts = []
    for key, title, unit in (("brix", "Brix by year", "°"), ("yield", "Yield by year", " lb/100 ft")):
        cols = [{"label": str(r["year"]), "value": r[key], "tip": f"{r['year']}: {r[key]:.1f}{unit} ({r['n_beds']} beds)"}
                for r in reversed(rows) if r[key] is not None]
        if len(cols) > 1:
            charts.append({"title": title, "svg": column_chart(cols, label=f"{title} for {crop.name}", unit=unit)})
    return render(request, "trials/seasons.html", {"crops": crops, "crop": crop, "rows": rows, "charts": charts})
