"""Environment: sensor API token auth, readings, weather parsing, GDD, frost reminders."""
import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from environment import weather
from environment.models import SensorDevice, SensorReading, WeatherDaily
from planner.models import Task

URL = "/api/sensors/readings"


@pytest.fixture
def device(farm_a):
    d = SensorDevice(farm=farm_a, name="Pi in block A")
    token = d.issue_token()
    d.save()
    return d, token


def post(client, body, token=None):
    headers = {"HTTP_AUTHORIZATION": f"Token {token}"} if token else {}
    return client.post(URL, data=json.dumps(body), content_type="application/json", **headers)


def test_token_required(client, device):
    assert post(client, {"metric": "soil_moisture", "value": 30}).status_code == 401
    assert post(client, {"metric": "soil_moisture", "value": 30}, "ra_wrong").status_code == 401
    assert SensorReading.objects.count() == 0


def test_only_hash_stored(device):
    d, token = device
    assert token.startswith("ra_") and token not in (d.token_hash, d.token_prefix) and d.token_hash


def test_post_single_and_batch(client, device, farm_a):
    d, token = device
    r = post(client, {"metric": "soil_moisture", "value": 31.5, "unit": "%"}, token)
    assert r.status_code == 201 and r.json()["saved"] == 1
    r = post(client, {"readings": [{"metric": "soil_temp_f", "value": 55.2, "taken_at": "2026-06-01T07:30:00"},
                                   {"metric": "soil_temp_f", "value": 56, "taken_at": "2026-06-01T12:30:00Z"}]}, token)
    assert r.status_code == 201 and r.json()["saved"] == 2
    naive = SensorReading.objects.get(value=55.2)
    assert naive.farm_id == farm_a.pk
    assert naive.taken_at == datetime(2026, 6, 1, 12, 30, tzinfo=ZoneInfo("UTC"))  # 07:30 CDT
    d.refresh_from_db()
    assert d.last_seen is not None
    assert set(d.latest()) == {"soil_moisture", "soil_temp_f"}


@pytest.mark.parametrize("body", [
    {"metric": "Soil Moisture!", "value": 1}, {"metric": "x", "value": "wet"}, {"metric": "x", "value": float("nan")},
    {"metric": "x", "value": 1, "taken_at": "yesterday"}, {"metric": "x", "value": 1, "taken_at": "2099-01-01T00:00:00Z"},
    [], "hello"])
def test_bad_readings_rejected_atomically(client, device, body):
    _, token = device
    r = client.post(URL, data=json.dumps(body) if not (isinstance(body, dict) and body.get("value") != body.get("value"))
                    else '{"metric": "x", "value": NaN}', content_type="application/json",
                    HTTP_AUTHORIZATION=f"Token {token}")
    assert r.status_code == 400
    assert SensorReading.objects.count() == 0


def test_inactive_device_and_rotated_token_refused(client, device):
    d, token = device
    d.active = False
    d.save()
    assert post(client, {"metric": "x", "value": 1}, token).status_code == 401
    d.active = True
    new = d.issue_token()
    d.save()
    assert post(client, {"metric": "x", "value": 1}, token).status_code == 401
    assert post(client, {"metric": "x", "value": 1}, new).status_code == 201


def test_device_pages_scoped_and_roles(login, users, device, farm_b):
    d, _ = device
    assert login(users["viewer"]).get(f"/f/farm-a/weather/sensors/{d.pk}/").status_code == 200
    assert login(users["b_owner"]).get(f"/f/farm-b/weather/sensors/{d.pk}/").status_code == 404
    assert login(users["helper"]).get("/f/farm-a/weather/sensors/new/").status_code == 403
    c = login(users["manager"])
    r = c.post("/f/farm-a/weather/sensors/new/", {"name": "Pi 2", "active": "on"})
    new = SensorDevice.objects.get(name="Pi 2")
    page = c.get(r.url)
    assert page.context["token"].startswith("ra_")
    assert SensorDevice.by_token(page.context["token"]) == new
    assert c.get(r.url).context["token"] == ""  # shown once


OPEN_METEO = {
    "daily": {"time": ["2026-05-08", "2026-05-09", "2026-05-10"],
              "temperature_2m_max": [61.0, 70.0, 90.0], "temperature_2m_min": [30.5, 45.0, 60.0],
              "precipitation_sum": [0.0, 0.42, 0.0], "et0_fao_evapotranspiration": [0.1, 0.12, 0.2],
              "wind_speed_10m_max": [12.0, 8.0, 5.0]},
    "hourly": {"time": ["2026-05-08T00:00", "2026-05-08T12:00", "2026-05-09T00:00"],
               "soil_temperature_6cm": [44.0, 50.0, 52.0]},
}


def test_parse_gdd_and_frost_reminder(farm_a, monkeypatch):
    farm_a.latitude, farm_a.longitude = 43.14, -88.6
    farm_a.save()
    monkeypatch.setattr(weather, "_get", lambda url, params: OPEN_METEO)
    monkeypatch.setattr(timezone, "now", lambda: datetime(2026, 5, 7, 15, 0, tzinfo=ZoneInfo("UTC")))
    assert weather.fetch(farm_a) == 3
    d8 = WeatherDaily.objects.get(farm=farm_a, date=date(2026, 5, 8))
    assert d8.frost and d8.soil_temp_f == 47.0 and d8.is_forecast and d8.gdd == 5.5  # (61+50)/2-50
    assert WeatherDaily.objects.get(farm=farm_a, date=date(2026, 5, 10)).gdd == 23   # (86+60)/2-50, capped
    frost = Task.objects.get(farm=farm_a, source_key="frost")
    assert frost.area == "crops" and frost.due_date == date(2026, 5, 7) and "Frost risk" in frost.title
    # the forecast warms up: the reminder goes away
    warm = json.loads(json.dumps(OPEN_METEO))
    warm["daily"]["temperature_2m_min"][0] = 40.0
    monkeypatch.setattr(weather, "_get", lambda url, params: warm)
    weather.fetch(farm_a)
    assert not Task.objects.filter(farm=farm_a, source_key="frost").exists()


def test_geocode_from_zip(farm_a, monkeypatch):
    calls = []

    def fake(url, params):
        calls.append(url)
        if url == weather.GEOCODE_URL:
            return {"results": [{"latitude": 43.1441, "longitude": -88.5973}]}
        return {"daily": {"time": []}}
    monkeypatch.setattr(weather, "_get", fake)
    weather.fetch(farm_a)
    farm_a.refresh_from_db()
    assert (farm_a.latitude, farm_a.longitude) == (43.1441, -88.5973) and calls[0] == weather.GEOCODE_URL


def test_no_location_is_a_clear_error(farm_b):
    with pytest.raises(weather.WeatherError):
        weather.fetch(farm_b)


def test_refresh_all_queues_once(farm_a, farm_b):
    from core.models import Job
    assert weather.refresh_all() == 1  # farm_a has a ZIP, farm_b has no location
    assert weather.refresh_all() == 0
    job = Job.objects.get(kind="weather.fetch")
    assert job.payload["farm"] == farm_a.pk and job.payload["backfill"].endswith("-01-01")


def test_manual_reading_helper_can_log(login, users, farm_a):
    c = login(users["helper"])
    r = c.post("/f/farm-a/weather/readings/new/", {"date": "2026-06-01", "metric": "rain_in", "value": "0.6",
                                                    "unit": "in"})
    assert r.status_code == 302
    from environment.models import ManualReading
    m = ManualReading.objects.get(farm=farm_a)
    assert m.recorded_by == users["helper"] and m.value == 0.6
    assert login(users["viewer"]).post("/f/farm-a/weather/readings/new/", {"date": "2026-06-01", "metric": "x",
                                                                           "value": "1"}).status_code == 403


# ---------------------------------------------------------------- application weather
class _Resp:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


@pytest.fixture
def located(farm_a):
    from django.core.cache import cache
    cache.clear()
    farm_a.latitude, farm_a.longitude = 43.14, -88.6
    farm_a.save()
    return farm_a


def test_new_application_form_has_live_conditions(login, users, located, monkeypatch):
    today = timezone.localdate()
    WeatherDaily.objects.create(farm=located, date=today, tmax_f=81, tmin_f=60, precip_in=0)
    calls = []

    def fake_get(url, **kw):
        calls.append(kw["params"])
        return _Resp({"current": {"temperature_2m": 72.4, "relative_humidity_2m": 58, "wind_speed_10m": 6.2,
                                  "weather_code": 2}})
    monkeypatch.setattr(weather.httpx, "get", fake_get)
    c = login(users["helper"])
    init = c.get("/f/farm-a/inputs/applications/new/").context["form"].initial["weather"]
    assert init == "Now 72°F, RH 58%, wind 6 mph, partly cloudy · day 81° / 60°F"
    c.get("/f/farm-a/inputs/applications/new/")
    assert len(calls) == 1  # cached


def test_application_weather_falls_back_without_live(login, users, located, monkeypatch):
    def down(url, **kw):
        raise weather.httpx.ConnectError("offline")
    monkeypatch.setattr(weather.httpx, "get", down)
    WeatherDaily.objects.create(farm=located, date=timezone.localdate(), tmax_f=70, tmin_f=50, precip_in=0.3)
    init = login(users["helper"]).get("/f/farm-a/inputs/applications/new/").context["form"].initial["weather"]
    assert init == "70° / 50°F, rain 0.30 in"


def test_backdated_application_gets_that_days_weather(login, users, farm_a):
    from garden.models import Bed
    from inputs.models import Application
    bed = Bed.objects.create(farm=farm_a, name="A-01")
    WeatherDaily.objects.create(farm=farm_a, date=date(2026, 6, 2), tmax_f=84, tmin_f=63, precip_in=0)
    r = login(users["helper"]).post("/f/farm-a/inputs/applications/new/", {
        "date": "2026-06-02", "beds": [bed.pk], "method": "foliar", "unit": "ml", "extra_cost": "0", "weather": ""})
    assert r.status_code == 302
    assert Application.objects.get(farm=farm_a).weather == "84° / 63°F"


def test_typed_weather_is_kept(login, users, farm_a):
    from garden.models import Bed
    from inputs.models import Application
    bed = Bed.objects.create(farm=farm_a, name="A-01")
    WeatherDaily.objects.create(farm=farm_a, date=date(2026, 6, 2), tmax_f=84, tmin_f=63)
    login(users["helper"]).post("/f/farm-a/inputs/applications/new/", {
        "date": "2026-06-02", "beds": [bed.pk], "method": "foliar", "unit": "ml", "extra_cost": "0",
        "weather": "Calm, overcast, 68°F at 7 AM"})
    assert Application.objects.get(farm=farm_a).weather == "Calm, overcast, 68°F at 7 AM"


def test_no_location_no_network(login, users, farm_a, monkeypatch):
    monkeypatch.setattr(weather.httpx, "get", lambda *a, **k: pytest.fail("network called"))
    assert login(users["helper"]).get("/f/farm-a/inputs/applications/new/").context["form"].initial["weather"] == ""


def test_weather_page_charts_last_two_weeks(login, users, farm_a):
    today = timezone.localdate()
    for i in range(1, 6):
        WeatherDaily.objects.create(farm=farm_a, date=today - timedelta(days=i), tmax_f=70 + i, tmin_f=50 + i, precip_in=0.1 * i)
    r = login(users["viewer"]).get("/f/farm-a/weather/")
    html = r.content.decode()
    assert r.status_code == 200
    assert html.count('<svg class="chart"') == 2
    assert html.index("Last two weeks") < html.index('<svg class="chart"') < html.index("<table class=\"plain small nowrap\">")


def test_weather_page_no_data_no_charts(login, users, farm_a):
    html = login(users["viewer"]).get("/f/farm-a/weather/").content.decode()
    assert '<svg class="chart"' not in html and "No data yet." in html
