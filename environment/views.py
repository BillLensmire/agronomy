"""Weather & sensors pages under /f/<farm>/weather/."""
from datetime import date, timedelta

from django import forms
from django.contrib import messages
from django.db.models import Sum
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import farm_role
from core import charts
from core.crud import Crud, FarmModelForm

from . import weather
from .models import METRIC_SUGGESTIONS, FROST_F, ManualReading, SensorDevice, WeatherDaily


def season_totals(farm, year, upto):
    """GDD (base 50) and rain since Jan 1, plus the first day we have data for."""
    rows = list(WeatherDaily.objects.for_farm(farm).filter(date__gte=date(year, 1, 1), date__lte=upto))
    return {"gdd": round(sum(w.gdd for w in rows)), "rain": round(sum(w.precip_in or 0 for w in rows), 2),
            "since": rows[0].date if rows else None, "days": len(rows)}


def two_week_charts(past):
    """Highs/lows (line) and daily rain (columns) for the 'Last two weeks' panel; empty when there is no data."""
    days = sorted((w for w in past if w.tmax_f is not None and w.tmin_f is not None), key=lambda w: w.date)
    if not days:
        return {}
    temps = charts.line_chart(
        [{"name": "High", "points": [(w.date, w.tmax_f, f"{w.date:%a %b %-d}: high {w.tmax_f:.0f}°F") for w in days]},
         {"name": "Low", "points": [(w.date, w.tmin_f, f"{w.date:%a %b %-d}: low {w.tmin_f:.0f}°F") for w in days]}],
        label="Daily high and low temperature, last two weeks", y_label="°F", height=200)
    rain = charts.column_chart(
        [{"label": f"{w.date:%-d}", "value": float(w.precip_in or 0),
          "tip": f"{w.date:%a %b %-d}: {(w.precip_in or 0):.2f} in rain"} for w in days],
        label="Daily rain, last two weeks", unit=" in", height=160)
    return {"temps": temps, "rain": rain}


@farm_role(Role.VIEWER)
def home(request, farm):
    f = request.farm
    today = timezone.localdate()
    days = list(WeatherDaily.objects.for_farm(f).filter(date__gte=today - timedelta(days=14),
                                                        date__lte=today + timedelta(days=10)))
    forecast = [w for w in days if w.date >= today]
    past = [w for w in reversed(days) if w.date < today]
    week = WeatherDaily.objects.for_farm(f).filter(date__gte=today - timedelta(days=7), date__lt=today)
    devices = list(SensorDevice.objects.for_farm(f).select_related("bed", "block"))
    for d in devices:
        d.latest_readings = sorted(d.latest().values(), key=lambda r: r.metric)
    lf, ff = f.frost_dates_for(today.year)
    return render(request, "environment/home.html", {
        "today_w": next((w for w in days if w.date == today), None), "forecast": forecast, "past": past, "charts": two_week_charts(past),
        "frosts": [w for w in forecast if w.frost_alert], "frost_f": FROST_F,
        "season": season_totals(f, today.year, today), "rain_7d": week.aggregate(s=Sum("precip_in"))["s"] or 0,
        "devices": devices, "manual": ManualReading.objects.for_farm(f).select_related("bed", "block")[:10],
        "located": f.latitude is not None or bool(f.zip_code), "lf": lf, "ff": ff, "today": today,
        "last_update": WeatherDaily.objects.for_farm(f).order_by("-updated").values_list("updated", flat=True).first(),
    })


@require_POST
@farm_role(Role.HELPER)
def refresh(request, farm):
    f = request.farm
    try:
        n = weather.fetch(f)
        if request.POST.get("backfill"):
            n += weather.backfill(f, date(timezone.localdate().year, 1, 1))
        messages.success(request, f"Weather updated ({n} days).")
    except weather.WeatherError as exc:
        messages.error(request, str(exc))
    return redirect(f"{f.base_url}weather/")


# ---------------------------------------------------------------- sensor devices
class DeviceForm(FarmModelForm):
    class Meta:
        model = SensorDevice
        fields = ["name", "block", "bed", "active", "notes"]


def _device(request, pk):
    d = SensorDevice.objects.for_farm(request.farm).filter(pk=pk).first()
    if d is None:
        raise Http404
    return d


@farm_role(Role.VIEWER)
def device_detail(request, farm, pk):
    d = _device(request, pk)
    metric = request.GET.get("metric", "")
    qs = d.readings.all()
    if metric:
        qs = qs.filter(metric=metric)
    return render(request, "environment/device.html", {
        "d": d, "readings": qs[:300], "metric": metric, "latest": sorted(d.latest().values(), key=lambda r: r.metric),
        "token": request.session.pop(f"device_token_{d.pk}", ""),
        "api_url": request.build_absolute_uri("/api/sensors/readings")})


@farm_role(Role.MANAGER)
def device_edit(request, farm, pk=None):
    d = _device(request, pk) if pk else None
    form = DeviceForm(request.POST or None, instance=d, farm=request.farm)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        new = obj.pk is None
        if new:
            obj.farm = request.farm
            token = obj.issue_token()
        obj.save()
        if new:
            request.session[f"device_token_{obj.pk}"] = token
            messages.success(request, "Device added. Copy its token now: it is shown only once.")
        else:
            messages.success(request, "Device saved.")
        return redirect(f"{request.farm.base_url}weather/sensors/{obj.pk}/")
    return render(request, "environment/device_form.html", {"form": form, "d": d})


@require_POST
@farm_role(Role.MANAGER)
def device_token(request, farm, pk):
    d = _device(request, pk)
    token = d.issue_token()
    d.save(update_fields=["token_prefix", "token_hash"])
    request.session[f"device_token_{d.pk}"] = token
    messages.success(request, "New token made. The old one no longer works: update the device.")
    return redirect(f"{request.farm.base_url}weather/sensors/{d.pk}/")


@farm_role(Role.MANAGER)
def device_delete(request, farm, pk):
    d = _device(request, pk)
    if request.method == "POST":
        d.delete()
        messages.success(request, "Device and its readings deleted.")
        return redirect(f"{request.farm.base_url}weather/")
    return render(request, "core/confirm_delete.html", {
        "obj": d, "what": f"Sensor device (and its {d.readings.count()} readings)",
        "cancel": f"{request.farm.base_url}weather/sensors/{d.pk}/"})


# ---------------------------------------------------------------- manual readings
class DatalistInput(forms.TextInput):
    """A text box that suggests the usual metric names but accepts any."""
    def render(self, name, value, attrs=None, renderer=None):
        opts = "".join(format_html('<option value="{}">{}</option>', m, u) for m, u in METRIC_SUGGESTIONS)
        return super().render(name, value, attrs, renderer) + mark_safe(f'<datalist id="metric-list">{opts}</datalist>')


class ManualReadingForm(FarmModelForm):
    class Meta:
        model = ManualReading
        fields = ["date", "time", "metric", "value", "unit", "bed", "block", "notes"]
        widgets = {"metric": DatalistInput(attrs={"list": "metric-list", "autocomplete": "off"})}


def _manual_init(request):
    init = {"date": timezone.localdate(), "metric": request.GET.get("metric", "rain_in")}
    init["unit"] = dict(METRIC_SUGGESTIONS).get(init["metric"], "")
    if request.GET.get("bed"):
        init["bed"] = request.GET["bed"]
    return init


def _save_manual(obj, request, created):
    if created and not obj.recorded_by_id:
        obj.recorded_by = request.user
        obj.save(update_fields=["recorded_by"])


MANUAL = Crud(ManualReading, "readings", "Manual readings", ManualReadingForm.Meta.fields,
              [("Date", "date"), ("Metric", "metric"), ("Value", "value"), ("Unit", "unit"), ("Bed", "bed"),
               ("Notes", "notes")],
              singular="Manual reading", icon="📏", app="weather", edit_role=Role.HELPER,
              form_class=ManualReadingForm, initial=_manual_init, after_save=_save_manual,
              search_fields=("metric", "notes"),
              intro="Readings taken by hand: rain gauge, soil thermometer, tensiometer, moisture meter. "
                    "Use the same metric names as your sensors (rain_in, soil_moisture, soil_temp_f…) so they line up.")
