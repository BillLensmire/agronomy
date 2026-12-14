"""Farm isolation and role permissions."""
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from core import files
from garden.models import Bed
from library.capture import create_note
from library.models import Item


@pytest.fixture
def data(farm_a, farm_b, users):
    return {
        "a_item": create_note(farm_a, users["owner"], title="Farm A secret compost notes", notes="alpha"),
        "b_item": create_note(farm_b, users["b_owner"], title="Farm B private notes", notes="beta"),
        "core_item": create_note(None, users["curator"], title="Core: Brix basics", notes="gamma"),
        "b_bed": Bed.objects.create(farm=farm_b, name="B-01"),
        "a_bed": Bed.objects.create(farm=farm_a, name="A-01"),
        "b_file": files.save_bytes(b"secret", "b.txt", farm_b),
    }


def test_non_member_cannot_open_other_farm(login, users, data):
    c = login(users["owner"])
    assert c.get("/f/farm-b/").status_code in (403, 404)
    assert c.get("/f/farm-b/library/").status_code in (403, 404)


def test_library_lists_own_and_core_only(login, users, data):
    c = login(users["viewer"])
    html = c.get("/f/farm-a/library/").content.decode()
    assert "Farm A secret" in html and "Core: Brix basics" in html
    assert "Farm B private" not in html


def test_search_does_not_leak(login, users, data):
    html = login(users["owner"]).get("/f/farm-a/library/?q=notes").content.decode()
    assert "Farm B private" not in html


def test_cannot_open_other_farms_item_or_bed(login, users, data):
    c = login(users["owner"])
    assert c.get(f"/f/farm-a/library/?item={data['b_item'].pk}").content.decode().count("Farm B private") == 0
    assert c.get(f"/f/farm-a/garden/beds/{data['b_bed'].pk}/").status_code == 404
    assert c.get(f"/f/farm-a/garden/beds/{data['b_bed'].pk}/edit/").status_code == 404


def test_cannot_download_other_farms_file(login, users, data):
    f = data["b_file"]
    assert login(users["owner"]).get(f"/files/{f.pk}/b.txt").status_code in (403, 404)
    assert login(users["b_owner"]).get(f"/files/{f.pk}/b.txt").status_code == 200


def test_viewer_is_read_only(login, users, data):
    c = login(users["viewer"])
    assert c.get("/f/farm-a/garden/beds/new/").status_code == 403
    r = c.post(f"/f/farm-a/library/item/{data['a_item'].pk}/delete/")
    assert r.status_code == 403
    assert Item.objects.filter(pk=data["a_item"].pk).exists()


def test_helper_can_log_but_not_edit_library(login, users, data):
    c = login(users["helper"])
    r = c.post("/f/farm-a/garden/brix/new/", {"bed": data["a_bed"].pk, "date": "2026-06-01", "brix": "11.5"})
    assert r.status_code == 302
    assert c.post(f"/f/farm-a/library/item/{data['a_item'].pk}/delete/").status_code == 403


def test_only_curators_edit_core(login, users, data):
    core = data["core_item"]
    assert login(users["owner"]).post(f"/f/farm-a/library/item/{core.pk}/delete/").status_code == 403
    assert Item.objects.filter(pk=core.pk).exists()
    r = login(users["curator"]).post(f"/f/farm-b/library/item/{core.pk}/delete/")
    assert r.status_code == 302
    assert not Item.objects.filter(pk=core.pk).exists()


def test_cannot_attach_other_farms_bed(login, users, data):
    r = login(users["owner"]).post("/f/farm-a/garden/brix/new/",
                                   {"bed": data["b_bed"].pk, "date": "2026-06-01", "brix": "9"})
    assert r.status_code == 200  # form re-rendered with an error, nothing saved
    from garden.models import BrixReading
    assert not BrixReading.objects.exists()


def test_member_upload_goes_to_own_farm(login, users, farm_a):
    c = login(users["manager"])
    up = SimpleUploadedFile("note.txt", b"hello compost", content_type="text/plain")
    c.post("/f/farm-a/library/add/", {"files": up, "shelf": "soil"})
    assert Item.objects.filter(farm=farm_a).exists()


def test_md_preview_renders_and_escapes(client, django_user_model):
    u = django_user_model.objects.create_user("mdu@example.com", "pw12345678")
    assert client.post("/md-preview/", {"text": "**hi**"}).status_code in (302, 403)
    client.force_login(u)
    r = client.post("/md-preview/", {"text": "**hi** <script>x</script>"})
    assert b"<strong>hi</strong>" in r.content and b"<script>" not in r.content
