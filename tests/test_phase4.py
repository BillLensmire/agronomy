"""Phase 4: Web Push (RFC 8291 known answer, VAPID, delivery), reminders/digest over push, inventory draw-down and
reorder alerts, the bed map, Brix and yield charts, and the installable app (manifest, service worker)."""
import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest import mock

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.core import mail
from django.utils import timezone

from accounts.models import PushSubscription
from core import notify, webpush
from core.models import Job
from garden.models import Bed, Block, BrixReading, Crop, Harvest, Planting
from inputs.models import Application, InventoryItem, Material, Purchase, PurchaseLine, Recipe, RecipeBatch, RecipeComponent
from planner.models import Task, TaskNotification

# RFC 8291 §5 / Appendix A
RFC = {
    "plaintext": b"When I grow up, I want to be a watermelon",
    "as_private": "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw",
    "ua_public": "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
    "ua_private": "q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94",
    "auth": "BTBZMqHH6r4Tts7J_aSIgg",
    "salt": "DGv6ra1nlYgDCS1FRnbzlw",
    "body": "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27ml"
            "mlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT"
            "pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN",
}


@pytest.fixture(autouse=True)
def _vapid(settings, tmp_path):
    settings.DATA_DIR = tmp_path
    settings.VAPID_PRIVATE_KEY = ""
    webpush.reset_cache()
    yield
    webpush.reset_cache()


def _ua_keys():
    """A fake browser: its key pair and auth secret, as PushManager would hand them over."""
    priv = ec.generate_private_key(ec.SECP256R1())
    return priv, webpush.b64u(webpush._public_bytes(priv.public_key())), webpush.b64u(b"0123456789abcdef")


def _decrypt(body: bytes, ua_priv, auth_b64: str) -> bytes:
    salt, rs, idlen = body[:16], int.from_bytes(body[16:20], "big"), body[20]
    as_pub = body[21:21 + idlen]
    assert rs == 4096
    ua_pub = webpush._public_bytes(ua_priv.public_key())
    shared = ua_priv.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_pub))
    ikm = HKDF(hashes.SHA256(), 32, salt=webpush.unb64u(auth_b64), info=b"WebPush: info\x00" + ua_pub + as_pub).derive(shared)
    cek = HKDF(hashes.SHA256(), 16, salt=salt, info=b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt=salt, info=b"Content-Encoding: nonce\x00").derive(ikm)
    plain = AESGCM(cek).decrypt(nonce, body[21 + idlen:], None)
    assert plain.endswith(b"\x02")
    return plain[:-1]


# ----------------------------------------------------------------------------------- Web Push
def test_rfc8291_known_answer():
    server = webpush.Vapid.from_b64(RFC["as_private"]).private_key
    body = webpush.encrypt(RFC["plaintext"], RFC["ua_public"], RFC["auth"], salt=webpush.unb64u(RFC["salt"]),
                           server_key=server)
    assert webpush.b64u(body) == RFC["body"]
    ua_priv = webpush.Vapid.from_b64(RFC["ua_private"]).private_key
    assert _decrypt(body, ua_priv, RFC["auth"]) == RFC["plaintext"]


def test_vapid_keys_persist_and_jwt_verifies(settings):
    v = webpush.vapid()
    assert (settings.DATA_DIR / "vapid.json").exists()
    webpush.reset_cache()
    assert webpush.vapid().public_key_b64 == v.public_key_b64  # same pair after a restart
    assert len(webpush.unb64u(v.public_key_b64)) == 65
    token = v.jwt("https://fcm.googleapis.com/fcm/send/abc", "https://garden.example")
    h, c, sig = token.split(".")
    claims = json.loads(webpush.unb64u(c))
    assert claims["aud"] == "https://fcm.googleapis.com" and claims["sub"] == "https://garden.example"
    raw = webpush.unb64u(sig)
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    v.private_key.public_key().verify(der, f"{h}.{c}".encode(), ec.ECDSA(hashes.SHA256()))  # raises if wrong


def test_send_posts_encrypted_payload_and_detects_gone():
    ua_priv, p256dh, auth = _ua_keys()
    with mock.patch("core.webpush.httpx.post", return_value=mock.Mock(status_code=201)) as post:
        webpush.send("https://push.example/sub/1", p256dh, auth, {"title": "Hi", "url": "/x/"}, topic="task-1")
    kw = post.call_args.kwargs
    assert kw["headers"]["Content-Encoding"] == "aes128gcm"
    assert kw["headers"]["Authorization"].startswith("vapid t=") and kw["headers"]["Topic"] == "task-1"
    assert json.loads(_decrypt(kw["content"], ua_priv, auth)) == {"title": "Hi", "url": "/x/"}
    with mock.patch("core.webpush.httpx.post", return_value=mock.Mock(status_code=410)):
        with pytest.raises(webpush.Gone):
            webpush.send("https://push.example/sub/1", p256dh, auth, {"title": "Hi"})


def _subscribe(user, n=1):
    _, p256dh, auth = _ua_keys()
    return PushSubscription.objects.create(user=user, endpoint=f"https://push.example/{user.pk}/{n}", p256dh=p256dh,
                                           auth=auth)


def test_push_to_user_drops_dead_devices(users):
    u = users["owner"]
    alive, dead = _subscribe(u, 1), _subscribe(u, 2)

    def fake(url, **kw):
        return mock.Mock(status_code=410 if url == dead.endpoint else 201)
    with mock.patch("core.webpush.httpx.post", side_effect=fake):
        assert notify.push_to_user(u, "Hello") == 1
    assert list(PushSubscription.objects.filter(user=u)) == [alive]
    alive.refresh_from_db()
    assert alive.last_ok is not None


def test_subscribe_endpoints(login, users):
    c = login(users["helper"])
    _, p256dh, auth = _ua_keys()
    sub = {"endpoint": "https://push.example/abc", "keys": {"p256dh": p256dh, "auth": auth}}
    assert c.post("/accounts/push/subscribe/", {"subscription": json.dumps(sub)}).status_code == 200
    assert c.post("/accounts/push/subscribe/", {"subscription": "{}"}).status_code == 400
    assert PushSubscription.objects.get(endpoint=sub["endpoint"]).user == users["helper"]
    page = c.get("/accounts/profile/")
    assert webpush.vapid().public_key_b64 in page.content.decode()
    # someone else cannot remove it
    other = login(users["viewer"])
    other.post("/accounts/push/unsubscribe/", {"endpoint": sub["endpoint"]})
    assert PushSubscription.objects.filter(endpoint=sub["endpoint"]).exists()
    login(users["helper"]).post("/accounts/push/unsubscribe/", {"endpoint": sub["endpoint"]})
    assert not PushSubscription.objects.filter(endpoint=sub["endpoint"]).exists()


def test_task_reminder_goes_by_push_without_email(settings, farm_a, users):
    from planner.notifications import process_due, sync_for_task
    settings.MAILERS = {}  # no email server at all
    u = users["helper"]
    _subscribe(u)
    soon = timezone.localtime() + timedelta(minutes=40)
    t = Task.objects.create(farm=farm_a, title="Cover tomatoes", owner=u, due_date=soon.date(),
                            due_time=time(soon.hour, soon.minute), notify_15m=True)
    sync_for_task(t)
    TaskNotification.objects.update(scheduled_for=timezone.now() - timedelta(seconds=1))
    with mock.patch("core.webpush.httpx.post", return_value=mock.Mock(status_code=201)) as post:
        assert process_due() == 1
    assert post.call_count == 1
    assert TaskNotification.objects.get().status == "sent"


def test_alert_preferences_choose_channels(farm_a, users):
    u = users["helper"]
    _subscribe(u)
    u.alert_push = False
    u.save()
    with mock.patch("core.webpush.httpx.post") as post:
        out = notify.notify_user(u, "Title", "Body", "/f/farm-a/")
    assert out == {"push": 0, "email": True} and not post.called
    assert mail.outbox[-1].subject == "Title" and "/f/farm-a/" in mail.outbox[-1].body


def test_digest_reaches_push_only_users(settings, farm_a, users):
    from planner.scheduler import send_digests
    settings.MAILERS = {}
    u = users["helper"]
    _subscribe(u)
    Task.objects.create(farm=farm_a, title="Weekly Brix walk", owner=u, due_date=timezone.localdate())
    with mock.patch("core.webpush.httpx.post", return_value=mock.Mock(status_code=201)) as post:
        sent = send_digests(now=timezone.now().replace(hour=23))
    assert sent >= 1 and post.call_count == 1


# ----------------------------------------------------------------------------------- inventory & reorder
@pytest.fixture
def kelp(farm_a):
    return Material.objects.create(farm=farm_a, name="Kelp meal", default_unit="lb")


def _buy(farm, material, qty, unit="lb"):
    p = Purchase.objects.create(farm=farm)
    return PurchaseLine.objects.create(purchase=p, material=material, quantity=Decimal(qty), unit=unit,
                                       total_cost=Decimal("40"))


def _reorder_tasks(farm):
    return Task.objects.filter(farm=farm, source_key="reorder")


def test_application_draws_stock_and_raises_one_reorder_alert(farm_a, users, kelp, django_capture_on_commit_callbacks):
    _buy(farm_a, kelp, "10")
    inv = InventoryItem.objects.get(farm=farm_a, material=kelp)
    inv.reorder_at = Decimal("3")
    inv.save()
    assert not _reorder_tasks(farm_a).exists()
    with django_capture_on_commit_callbacks(execute=True):
        app = Application.objects.create(farm=farm_a, material=kelp, quantity=Decimal("128"), unit="oz", method="broadcast")
    inv.refresh_from_db()
    assert inv.on_hand == Decimal("2") and inv.reorder_alerted
    task = _reorder_tasks(farm_a).get()
    assert task.title == "Reorder Kelp meal" and not task.completed and "2 lb" in task.notes
    jobs = Job.objects.filter(kind="notify")
    assert {j.payload["user_id"] for j in jobs} == {users["owner"].pk, users["manager"].pk}
    # More use while low: no second reminder.
    Application.objects.create(farm=farm_a, material=kelp, quantity=Decimal("1"), unit="lb")
    assert _reorder_tasks(farm_a).count() == 1
    # Restock clears it and completes the reminder; editing the first application back to 0 restores stock.
    _buy(farm_a, kelp, "25")
    inv.refresh_from_db()
    assert inv.on_hand == Decimal("26") and not inv.reorder_alerted
    assert _reorder_tasks(farm_a).get().completed
    app.delete()
    inv.refresh_from_db()
    assert inv.on_hand == Decimal("34")


def test_batch_draws_ingredients_and_delete_returns_them(farm_a, kelp):
    _buy(farm_a, kelp, "5")
    r = Recipe.objects.create(farm=farm_a, name="Kelp tea", batch_volume=Decimal("5"), batch_unit="gal")
    RecipeComponent.objects.create(recipe=r, material=kelp, amount=Decimal("1"), unit="lb")
    b = RecipeBatch.objects.create(farm=farm_a, recipe=r, volume=Decimal("10"), unit="gal")  # double batch
    inv = InventoryItem.objects.get(farm=farm_a, material=kelp)
    assert inv.on_hand == Decimal("3")
    b.delete()
    inv.refresh_from_db()
    assert inv.on_hand == Decimal("5")


def test_untracked_material_is_not_created_by_use(farm_a, kelp):
    Application.objects.create(farm=farm_a, material=kelp, quantity=Decimal("1"), unit="lb")
    assert not InventoryItem.objects.filter(material=kelp).exists()


def test_sweep_catches_manual_stock_changes(farm_a, kelp):
    from inputs.reorder import sweep
    _buy(farm_a, kelp, "10")
    InventoryItem.objects.filter(material=kelp).update(on_hand=Decimal("1"), reorder_at=Decimal("2"))
    assert sweep() == 1
    assert _reorder_tasks(farm_a).count() == 1
    assert sweep() == 0


# ----------------------------------------------------------------------------------- bed map
@pytest.fixture
def garden(farm_a, farm_b):
    blk = Block.objects.create(farm=farm_a, name="North")
    beds = [Bed.objects.create(farm=farm_a, block=blk, name=f"A-{i:02d}", length_ft=Decimal("50"), sort=i)
            for i in range(1, 4)]
    loose = Bed.objects.create(farm=farm_a, name="Herb", length_ft=Decimal("20"))
    other = Bed.objects.create(farm=farm_b, name="B-01")
    tomato = Crop.objects.create(name="Tomato", brix_poor=Decimal("4"), brix_excellent=Decimal("12"))
    p = Planting.objects.create(farm=farm_a, bed=beds[0], crop=tomato, year=timezone.localdate().year, status="growing")
    return {"block": blk, "beds": beds, "loose": loose, "other": other, "crop": tomato, "planting": p}


def test_default_layout_rows_by_block(farm_a, garden):
    from garden.bedmap import layout
    beds = {mb.bed.name: mb for mb in layout(farm_a)}
    assert beds["A-01"].x == 0 and beds["A-02"].x == Decimal("4.0")  # 2.5 ft bed + 1.5 ft path
    assert beds["A-01"].vertical and beds["A-01"].h == Decimal("50")
    assert beds["Herb"].y == Decimal("60")  # next row: 50 ft beds + 10 ft gap
    assert "B-01" not in beds


def test_map_page_modes_and_save(login, users, farm_a, garden):
    today = timezone.localdate()
    BrixReading.objects.create(farm=farm_a, bed=garden["beds"][0], planting=garden["planting"], date=today,
                               brix=Decimal("13"))
    Harvest.objects.create(farm=farm_a, bed=garden["beds"][0], date=today, quantity=Decimal("30"))
    c = login(users["viewer"])
    for mode in ("crop", "brix", "checked", "yield"):
        r = c.get(f"/f/farm-a/garden/map/?color={mode}")
        assert r.status_code == 200, mode
    body = c.get("/f/farm-a/garden/map/?color=brix").content.decode()
    assert "13.0°" in body and "#0e3d7e" in body  # above 'excellent' → darkest step
    assert "Tomato" in c.get("/f/farm-a/garden/map/").content.decode()
    # viewers and helpers can't arrange
    pos = json.dumps([{"id": garden["beds"][0].pk, "x": 10.26, "y": 5, "v": False}])
    assert c.post("/f/farm-a/garden/map/save/", {"positions": pos}).status_code == 403
    assert login(users["helper"]).post("/f/farm-a/garden/map/save/", {"positions": pos}).status_code == 403
    m = login(users["manager"])
    pos = json.dumps([{"id": garden["beds"][0].pk, "x": 10.26, "y": 5, "v": False},
                      {"id": garden["other"].pk, "x": 1, "y": 1, "v": True}])
    r = m.post("/f/farm-a/garden/map/save/", {"positions": pos}, HTTP_ACCEPT="application/json")
    assert r.json() == {"saved": 1}
    b = Bed.objects.get(pk=garden["beds"][0].pk)
    assert (b.map_x, b.map_y, b.map_vertical) == (Decimal("10.5"), Decimal("5.0"), False)
    assert Bed.objects.get(pk=garden["other"].pk).map_x is None  # other farm's bed untouched
    assert m.get("/f/farm-a/garden/map/?edit=1").status_code == 200
    m.post("/f/farm-a/garden/map/save/", {"reset": "1"})
    assert Bed.objects.for_farm(farm_a).filter(map_x__isnull=False).count() == 0


# ----------------------------------------------------------------------------------- charts
def test_trends_and_bed_charts(login, users, farm_a, garden):
    y = timezone.localdate().year
    bed = garden["beds"][0]
    for d, v in ((date(y, 6, 1), "7.5"), (date(y, 6, 15), "9"), (date(y - 1, 6, 10), "6")):
        BrixReading.objects.create(farm=farm_a, bed=bed, planting=garden["planting"], date=d, brix=Decimal(v))
    Harvest.objects.create(farm=farm_a, bed=bed, date=date(y, 7, 1), quantity=Decimal("25"))
    Harvest.objects.create(farm=farm_a, bed=bed, date=date(y, 7, 8), quantity=Decimal("80"), unit="oz", brix=Decimal("10"))
    Harvest.objects.create(farm=farm_a, bed=bed, date=date(y, 7, 8), quantity=Decimal("12"), unit="bunch")
    c = login(users["viewer"])
    page = c.get(f"/f/farm-a/garden/trends/?year={y}").content.decode()
    assert page.count('<svg class="chart"') == 4
    assert "60 lb" in page or "60</td>" in page  # 30 lb from 50 ft = 60 lb per 100 bed-ft
    assert "1 harvest counted in bunches" in page
    bed_page = c.get(f"/f/farm-a/garden/beds/{bed.pk}/").content.decode()
    assert bed_page.count('<svg class="chart"') == 2
    assert "Tomato: poor 4 → excellent 12" in bed_page
    assert c.get("/f/farm-a/garden/trends/?year=1999").status_code == 200  # empty year


def test_chart_helpers_escape_and_handle_single_point():
    from core.charts import hbar_chart, line_chart, nice_ticks
    assert nice_ticks(0, 9.3) == [0, 2.5, 5, 7.5, 10]
    svg = line_chart([{"name": "x", "points": [(date(2026, 5, 1), 5, "<b>")]}], label="t")
    assert "&lt;b&gt;" in svg and "<b>" not in svg
    assert hbar_chart([], label="t") == ""


# ----------------------------------------------------------------------------------- installable app
def test_manifest_service_worker_and_offline_are_public(client):
    m = client.get("/manifest.webmanifest")
    assert m["Content-Type"] == "application/manifest+json"
    data = json.loads(m.content)
    assert data["display"] == "standalone" and any(i.get("purpose") == "maskable" for i in data["icons"])
    sw = client.get("/sw.js")
    assert sw["Content-Type"].startswith("application/javascript") and sw["Service-Worker-Allowed"] == "/"
    assert "addEventListener(\"push\"" in sw.content.decode()
    assert client.get("/offline/").status_code == 200


def test_shortcut_lands_on_quick_log(login, users, farm_a):
    r = login(users["helper"]).get("/?go=log")
    assert r.status_code == 302 and r["Location"] == "/f/farm-a/garden/log/"


def test_help_page_for_the_app(login, users):
    r = login(users["helper"]).get("/help/app/")
    assert r.status_code == 200 and "Turn on notifications" in r.content.decode()
