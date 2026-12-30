"""Username + emailed single-use sign-in link (replaces email/password)."""
import re
from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone

from accounts import loginlinks
from accounts.models import Invitation, LoginLink, Membership, Role, User

pytestmark = pytest.mark.django_db


def token_from(message):
    return re.search(r"/accounts/signin/([\w-]+)/", message.body).group(1)


@pytest.fixture
def jo(farm_a):
    u = User.objects.create_user("jo@x.test", None, username="jo_farm")
    Membership.objects.create(user=u, farm=farm_a, role=Role.HELPER)
    return u


def test_known_and_unknown_usernames_get_the_same_answer(client, jo):
    a = client.post("/accounts/login/", {"username": "Jo_Farm"})
    b = client.post("/accounts/login/", {"username": "nobody"})
    strip = lambda r: re.sub(rb'value="[^"]*"', b"", re.sub(rb'[A-Za-z0-9]{32,}', b"", r.content))  # CSRF tokens differ per page
    assert a.status_code == b.status_code == 200 and strip(a) == strip(b)
    assert len(mail.outbox) == 1 and mail.outbox[0].to == ["jo@x.test"]


def test_the_email_address_is_not_a_valid_username_to_ask_with(client, jo):
    client.post("/accounts/login/", {"username": "jo@x.test"})
    assert mail.outbox == []


def test_link_signs_in_once_and_get_does_not_use_it_up(client, jo):
    client.post("/accounts/login/", {"username": "jo_farm"})
    tok = token_from(mail.outbox[0])
    assert client.get(f"/accounts/signin/{tok}/").status_code == 200  # a mail scanner opening it
    assert "_auth_user_id" not in client.session
    assert client.post(f"/accounts/signin/{tok}/").status_code == 302
    assert client.session["_auth_user_id"] == str(jo.pk)
    client.post("/accounts/logout/")
    assert client.post(f"/accounts/signin/{tok}/").status_code == 410
    assert client.get(f"/accounts/signin/{tok}/").status_code == 410


def test_link_expires_after_15_minutes_and_is_stored_hashed(client, jo):
    client.post("/accounts/login/", {"username": "jo_farm"})
    tok = token_from(mail.outbox[0])
    link = LoginLink.objects.get()
    assert tok not in (link.token_hash, str(link.__dict__)) and link.token_hash == LoginLink.hash_token(tok)
    assert timedelta(minutes=14) < link.expires - link.created <= timedelta(minutes=15, seconds=5)
    LoginLink.objects.update(expires=timezone.now() - timedelta(seconds=1))
    assert client.post(f"/accounts/signin/{tok}/").status_code == 410


def test_a_new_request_kills_the_older_link(client, jo):
    client.post("/accounts/login/", {"username": "jo_farm"})
    client.post("/accounts/login/", {"username": "jo_farm"})
    first, second = (token_from(m) for m in mail.outbox)
    assert client.post(f"/accounts/signin/{first}/").status_code == 410
    assert client.post(f"/accounts/signin/{second}/").status_code == 302


def test_link_requests_are_rate_limited(client, jo):
    for _ in range(loginlinks.MAX_PER_HOUR + 3):
        client.post("/accounts/login/", {"username": "jo_farm"})
    assert len(mail.outbox) == loginlinks.MAX_PER_HOUR


def test_inactive_user_gets_no_link(client, jo):
    User.objects.filter(pk=jo.pk).update(is_active=False)
    client.post("/accounts/login/", {"username": "jo_farm"})
    assert mail.outbox == []


def test_next_is_kept_but_only_for_local_urls(client, jo):
    client.post("/accounts/login/", {"username": "jo_farm", "next": "/f/farm-a/"})
    tok = token_from(mail.outbox[-1])
    assert client.post(f"/accounts/signin/{tok}/", {"next": "/f/farm-a/"})["Location"] == "/f/farm-a/"
    client.post("/accounts/logout/")
    client.post("/accounts/login/", {"username": "jo_farm", "next": "https://evil.example/x"})
    assert "next=" not in mail.outbox[-1].body
    tok = token_from(mail.outbox[-1])
    assert client.post(f"/accounts/signin/{tok}/", {"next": "https://evil.example/x"})["Location"] == "/"


# ---- usernames ------------------------------------------------------------------------------------------------
def test_usernames_are_unique_regardless_of_case(db):
    User.objects.create_user("a@x.test", None, username="Bill")
    assert User.objects.get(email="a@x.test").username == "bill"
    with pytest.raises(Exception):
        User.objects.create_user("b@x.test", None, username="BILL")


def test_many_accounts_may_have_no_username_yet(db):
    User.objects.create_user("a@x.test", None)
    User.objects.create_user("b@x.test", None)
    assert User.objects.filter(username=None).count() == 2


@pytest.mark.parametrize("bad", ["ab", "x" * 31, "has space", "-lead", "a@b.c", "admin", "Root"])
def test_username_rules_on_invitation_accept(client, users, farm_a, bad):
    from accounts import invites
    inv, _ = invites.create(farm_a, "new@x.test", Role.HELPER, users["owner"])
    invites.send(inv, users["owner"])
    tok = re.search(r"/accounts/invite/([\w-]+)/", mail.outbox[-1].body).group(1)
    r = client.post(f"/accounts/invite/{tok}/", {"display_name": "N", "username": bad})
    assert r.status_code == 200 and not User.objects.filter(email="new@x.test").exists()
    assert Invitation.objects.get(pk=inv.pk).accepted_at is None


def test_invitation_refuses_a_taken_username_in_any_case(client, users, farm_a):
    from accounts import invites
    inv, _ = invites.create(farm_a, "new@x.test", Role.HELPER, users["owner"])
    invites.send(inv, users["owner"])
    tok = re.search(r"/accounts/invite/([\w-]+)/", mail.outbox[-1].body).group(1)
    r = client.post(f"/accounts/invite/{tok}/", {"display_name": "N", "username": "OWNER_a.test"})
    assert r.status_code == 200 and b"taken" in r.content
    r = client.post(f"/accounts/invite/{tok}/", {"display_name": "N", "username": "newbie"})
    assert r.status_code == 302 and User.objects.get(email="new@x.test").username == "newbie"
    assert not User.objects.get(email="new@x.test").has_usable_password()


# ---- accounts that predate usernames ---------------------------------------------------------------------------
def test_old_account_gets_a_link_by_command_and_must_choose_a_username(client, farm_a):
    from django.core.management import call_command
    old = User.objects.create_user("old@x.test", None)
    Membership.objects.create(user=old, farm=farm_a, role=Role.OWNER)
    call_command("send_login_link", "old@x.test")
    tok = token_from(mail.outbox[-1])
    assert client.post(f"/accounts/signin/{tok}/")["Location"] == "/accounts/username/"
    assert client.get("/f/farm-a/")["Location"] == "/accounts/username/"  # gated until chosen
    assert client.post("/accounts/username/", {"username": "ab"}).status_code == 200
    assert client.post("/accounts/username/", {"username": "oldtimer"}).status_code == 302
    assert User.objects.get(pk=old.pk).username == "oldtimer"
    assert client.get("/accounts/username/")["Location"] == "/"  # only once


def test_username_cannot_be_changed_from_the_profile(login, users):
    c = login(users["owner"])
    c.post("/accounts/profile/", {"display_name": "Own", "username": "hijack", "email": "x@y.z"})
    u = User.objects.get(pk=users["owner"].pk)
    assert u.username == "owner_a.test" and u.email == "owner@a.test"


# ---- email change ------------------------------------------------------------------------------------------------
def test_email_changes_only_after_the_link_to_the_new_address_is_opened(login, users):
    c = login(users["helper"])
    c.post("/accounts/email/change/", {"email": "New@A.test"})
    assert mail.outbox[-1].to == ["new@a.test"]
    assert User.objects.get(pk=users["helper"].pk).email == "helper@a.test"
    url = re.search(r"(/accounts/email/confirm/\S+/)", mail.outbox[-1].body).group(1)
    assert c.get(url).status_code == 200 and User.objects.get(pk=users["helper"].pk).email == "helper@a.test"
    c.post(url)
    assert User.objects.get(pk=users["helper"].pk).email == "new@a.test"


def test_email_change_link_works_only_for_its_own_account_and_not_for_taken_addresses(login, users):
    c = login(users["helper"])
    c.post("/accounts/email/change/", {"email": "owner@a.test"})  # taken
    assert mail.outbox == []
    c.post("/accounts/email/change/", {"email": "fresh@a.test"})
    url = re.search(r"(/accounts/email/confirm/\S+/)", mail.outbox[-1].body).group(1)
    c.logout()
    assert login(users["viewer"]).get(url).status_code == 403


# ---- typed code (for installed PWAs) ----------------------------------------------------------------------------
def code_from(message):
    return re.search(r"code on the sign-in screen: ([A-Z0-9]{4}-[A-Z0-9]{4})", message.body).group(1)


def test_code_signs_in_once_and_kills_the_link(client, jo):
    client.post("/accounts/login/", {"username": "jo_farm"})
    code, tok = code_from(mail.outbox[0]), token_from(mail.outbox[0])
    r = client.post("/accounts/login/code/", {"username": "Jo_Farm", "code": code.lower().replace("-", " "), "next": "/f/farm-a/"})
    assert r.status_code == 302 and r["Location"] == "/f/farm-a/" and client.session["_auth_user_id"] == str(jo.pk)
    client.post("/accounts/logout/")
    assert client.post("/accounts/login/code/", {"username": "jo_farm", "code": code}).status_code == 400
    assert client.post(f"/accounts/signin/{tok}/").status_code == 410


def test_link_use_kills_the_code(client, jo):
    client.post("/accounts/login/", {"username": "jo_farm"})
    client.post(f"/accounts/signin/{token_from(mail.outbox[0])}/")
    client.post("/accounts/logout/")
    assert client.post("/accounts/login/code/", {"username": "jo_farm", "code": code_from(mail.outbox[0])}).status_code == 400


def test_code_is_stored_only_as_a_keyed_hash(client, jo):
    client.post("/accounts/login/", {"username": "jo_farm"})
    code = code_from(mail.outbox[0]).replace("-", "")
    link = LoginLink.objects.get()
    assert code not in str(link.__dict__) and link.code_hash == LoginLink.hash_code(jo.pk, code)
    assert link.code_hash != __import__("hashlib").sha256(code.encode()).hexdigest()


def test_wrong_guesses_burn_the_link_even_for_the_right_code(client, jo):
    client.post("/accounts/login/", {"username": "jo_farm"})
    code = code_from(mail.outbox[0])
    for _ in range(LoginLink.MAX_ATTEMPTS):
        assert client.post("/accounts/login/code/", {"username": "jo_farm", "code": "AAAA-AAAA"}).status_code == 400
    assert client.post("/accounts/login/code/", {"username": "jo_farm", "code": code}).status_code == 400
    assert "_auth_user_id" not in client.session


def test_every_code_failure_looks_the_same(client, jo):
    client.post("/accounts/login/", {"username": "jo_farm"})
    strip = lambda r: re.sub(rb'value="[^"]*"', b"", re.sub(rb'[A-Za-z0-9]{32,}', b"", r.content))
    a = client.post("/accounts/login/code/", {"username": "jo_farm", "code": "AAAA-AAAA"})
    b = client.post("/accounts/login/code/", {"username": "nobody", "code": "AAAA-AAAA"})
    c = client.post("/accounts/login/code/", {"username": "jo_farm", "code": "x"})
    d = client.post("/accounts/login/code/", {"username": "", "code": ""})
    assert {r.status_code for r in (a, b, c, d)} == {400} and len({strip(r) for r in (a, b, c, d)}) == 1


def test_code_does_not_work_for_another_user_or_after_expiry(client, jo, farm_a):
    other = User.objects.create_user("k@x.test", None, username="kay_farm")
    client.post("/accounts/login/", {"username": "jo_farm"})
    code = code_from(mail.outbox[0])
    assert client.post("/accounts/login/code/", {"username": "kay_farm", "code": code}).status_code == 400
    LoginLink.objects.update(expires=timezone.now() - timedelta(seconds=1))
    assert client.post("/accounts/login/code/", {"username": "jo_farm", "code": code}).status_code == 400


def test_code_needs_post_csrf_and_rejects_foreign_next(client, jo):
    from django.test import Client
    client.post("/accounts/login/", {"username": "jo_farm"})
    code = code_from(mail.outbox[0])
    strict = Client(enforce_csrf_checks=True)
    assert strict.post("/accounts/login/code/", {"username": "jo_farm", "code": code}).status_code == 403
    r = client.post("/accounts/login/code/", {"username": "jo_farm", "code": code, "next": "https://evil.example/"})
    assert r["Location"] == "/"


def test_code_page_escapes_what_was_typed(client, jo):
    r = client.post("/accounts/login/code/", {"username": '"><script>x</script>', "code": "AAAA-AAAA"})
    assert b"<script>x" not in r.content
