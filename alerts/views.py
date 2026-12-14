"""Alert rules and the alerts they raise, under /f/<farm>/alerts/. Managers write rules; helpers can dismiss alerts."""
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import farm_role
from knowledge.models import Claim

from . import rotation
from .engine import evaluate_farm
from .models import Alert, Metric, Op, Rule


def _base(request):
    return f"{request.farm.base_url}alerts/"


@farm_role(Role.VIEWER)
def home(request, farm):
    f = request.farm
    year = timezone.localdate().year
    return render(request, "alerts/home.html", {
        "open": Alert.objects.for_farm(f).filter(status=Alert.Status.OPEN).select_related("rule", "rule__claim", "bed"),
        "quiet": Alert.objects.for_farm(f).filter(status=Alert.Status.DISMISSED).select_related("rule", "bed"),
        "rules": Rule.objects.for_farm(f).select_related("claim"), "rot": rotation.conflicts(f, year), "year": year})


def _claims(request):
    return Claim.objects.visible_to(request.farm).filter(status=Claim.Status.ACCEPTED)


def _form(request, rule=None):
    rule = rule or Rule(farm=request.farm, created_by=request.user)
    p = request.POST
    errors = []
    rule.name = p.get("name", "").strip()[:120]
    rule.metric = p.get("metric") if p.get("metric") in Metric.values else ""
    rule.op = p.get("op") if p.get("op") in Op.values else Op.LT
    rule.lab_key = p.get("lab_key", "").strip()[:40]
    rule.action = p.get("action", "").strip()
    rule.active = bool(p.get("active"))
    try:
        rule.threshold = float(p.get("threshold", ""))
    except ValueError:
        errors.append("Threshold must be a number.")
    try:
        rule.days = max(1, min(int(p.get("days") or 14), 365))
    except ValueError:
        errors.append("Days must be a whole number.")
    cid = p.get("claim", "")
    rule.claim = _claims(request).filter(pk=cid).first() if cid.isdigit() else None
    if not rule.name:
        errors.append("Give the rule a name.")
    if not rule.metric:
        errors.append("Choose what to watch.")
    if rule.metric == Metric.LAB and not rule.lab_key:
        errors.append("Name the lab value to watch.")
    return rule, errors


def _render_form(request, rule, errors=()):
    return render(request, "alerts/rule_form.html", {
        "r": rule, "errors": errors, "metrics": Metric.choices, "ops": Op.choices, "claims": _claims(request)[:300]})


@farm_role(Role.MANAGER)
def rule_new(request, farm):
    if request.method == "POST":
        rule, errors = _form(request)
        if not errors:
            rule.save()
            evaluate_farm(request.farm, notify=False)
            messages.success(request, "Rule saved and checked against your records.")
            return redirect(_base(request))
        return _render_form(request, rule, errors)
    rule = Rule(farm=request.farm, active=True)
    claim = _claims(request).filter(pk=request.GET.get("claim") or 0).first()
    if claim:
        rule.claim, rule.name = claim, claim.statement[:100]
    return _render_form(request, rule)


@farm_role(Role.MANAGER)
def rule_edit(request, farm, pk):
    rule = get_object_or_404(Rule.objects.for_farm(request.farm), pk=pk)
    if request.method == "POST":
        rule, errors = _form(request, rule)
        if not errors:
            rule.save()
            evaluate_farm(request.farm, notify=False)
            messages.success(request, "Saved.")
            return redirect(_base(request))
        return _render_form(request, rule, errors)
    return _render_form(request, rule)


@require_POST
@farm_role(Role.MANAGER)
def rule_delete(request, farm, pk):
    get_object_or_404(Rule.objects.for_farm(request.farm), pk=pk).delete()
    messages.success(request, "Rule deleted.")
    return redirect(_base(request))


@require_POST
@farm_role(Role.MANAGER)
def run_now(request, farm):
    new, cleared = evaluate_farm(request.farm, notify=False)
    messages.success(request, f"Checked: {len(new)} new, {cleared} cleared.")
    return redirect(_base(request))


@require_POST
@farm_role(Role.HELPER)
def alert_status(request, farm, pk):
    a = get_object_or_404(Alert.objects.for_farm(request.farm), pk=pk)
    if a.status != Alert.Status.RESOLVED:
        a.status = Alert.Status.DISMISSED if request.POST.get("to") == "dismiss" else Alert.Status.OPEN
        a.save(update_fields=["status", "updated"])
    return redirect(_base(request))


@farm_role(Role.VIEWER)
def rotation_page(request, farm):
    y = request.GET.get("year", "")
    year = int(y) if y.isdigit() and 2000 <= int(y) <= 2100 else timezone.localdate().year
    return render(request, "alerts/rotation.html", {
        "year": year, "rows": rotation.conflicts(request.farm, year), "missing": rotation.missing_family(request.farm, year)})
