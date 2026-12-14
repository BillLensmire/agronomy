"""Users page: farm creation doesn't email; invitations are sent, resent, re-roled, cancelled and logged."""
from datetime import timedelta

import re

import pytest
from django.core import mail
from django.utils import timezone

from accounts import invites
from accounts.models import Farm, Invitation, InvitationEvent, Membership, Role, User

F = "/f/farm-a/"


def link_token(message):
    """The one-time token in an invitation email (the database only keeps its hash, B.1)."""
    return re.search(r"/accounts/invite/([^/\s]+)/", message.body).group(1)


def actions(inv):
    return list(inv.events.order_by("at", "pk").values_list("action", flat=True))


def test_creating_a_farm_sends_no_email(client, db):
    admin = User.objects.create_superuser("admin@site.test", "pw-12345!")
    client.force_login(admin)
    r = client.post("/accounts/farms/new/", {"name": "Green Acres"})
    farm = Farm.objects.get(name="Green Acres")
    assert r.status_code == 302 and r["Location"] == f"/f/{farm.slug}/members/?role=owner"
    assert mail.outbox == [] and not Invitation.objects.exists()
    page = client.get(r["Location"])
    assert page.status_code == 200 and b'value="owner" selected' in page.content


def test_invite_and_send_now_logs_both(login, users):
    c = login(users["owner"])
    c.post(F + "members/", {"email": "New@x.test", "role": Role.HELPER, "send_now": "on"})
    inv = Invitation.objects.get(email="new@x.test")
    token = link_token(mail.outbox[0])
    assert len(mail.outbox) == 1 and Invitation.hash_token(token) == inv.token_hash
    assert inv.status == "sent" and inv.send_count == 1
    assert actions(inv) == ["created", "sent"]
    assert inv.events.first().by == users["owner"]


def test_create_without_sending_then_send_and_resend(login, users):
    c = login(users["owner"])
    c.post(F + "members/", {"email": "later@x.test", "role": Role.VIEWER})
    inv = Invitation.objects.get(email="later@x.test")
    assert mail.outbox == [] and inv.status == "not_sent"
    page = c.get(F + "members/").content.decode()
    assert "Not sent yet" in page and "Invitation log" in page
    c.post(F + f"invites/{inv.pk}/send/")
    c.post(F + f"invites/{inv.pk}/send/")
    inv.refresh_from_db()
    assert len(mail.outbox) == 2 and inv.send_count == 2
    assert actions(inv) == ["created", "sent", "sent"]
    assert "resend" in inv.events.first().detail


def test_reinviting_same_address_reuses_open_invitation(login, users):
    c = login(users["owner"])
    c.post(F + "members/", {"email": "dup@x.test", "role": Role.HELPER})
    c.post(F + "members/", {"email": "dup@x.test", "role": Role.MANAGER})
    inv = Invitation.objects.get(email="dup@x.test")
    assert inv.role == Role.MANAGER and actions(inv) == ["created", "role"]


def test_failed_email_is_recorded(login, users, monkeypatch):
    def boom(*a, **k):
        raise ConnectionRefusedError("SMTP down")
    monkeypatch.setattr("accounts.invites.send_mail", boom)
    c = login(users["owner"])
    c.post(F + "members/", {"email": "fail@x.test", "role": Role.HELPER, "send_now": "on"})
    inv = Invitation.objects.get(email="fail@x.test")
    assert inv.status == "failed" and inv.send_count == 0 and "SMTP down" in inv.last_error
    assert actions(inv) == ["created", "failed"]
    monkeypatch.undo()
    c.post(F + f"invites/{inv.pk}/send/")
    inv.refresh_from_db()
    assert inv.status == "sent" and inv.last_error == ""


def test_resending_expired_invitation_renews_it(users, farm_a):
    inv, _ = invites.create(farm_a, "old@x.test", Role.HELPER, users["owner"])
    Invitation.objects.filter(pk=inv.pk).update(expires=timezone.now() - timedelta(days=1))
    inv.refresh_from_db()
    assert inv.status == "expired"
    assert invites.send(inv, users["owner"])
    assert inv.expires > timezone.now() + timedelta(days=13)
    assert actions(inv) == ["created", "renewed", "sent"]


def test_change_role_and_cancel(login, users, client):
    c = login(users["owner"])
    c.post(F + "members/", {"email": "c@x.test", "role": Role.HELPER, "send_now": "on"})
    inv = Invitation.objects.get(email="c@x.test")
    c.post(F + f"invites/{inv.pk}/", {"role": Role.MANAGER})
    c.post(F + f"invites/{inv.pk}/cancel/")
    inv.refresh_from_db()
    assert inv.role == Role.MANAGER and inv.status == "cancelled"
    assert actions(inv) == ["created", "sent", "role", "cancelled"]
    assert c.post(F + f"invites/{inv.pk}/send/").status_code == 404  # closed invitations can't be resent
    c.logout()
    assert client.get(f"/accounts/invite/{link_token(mail.outbox[0])}/").status_code == 410


def test_accepting_is_logged(client, users, farm_a):
    inv, _ = invites.create(farm_a, "join@x.test", Role.HELPER, users["owner"])
    invites.send(inv, users["owner"])
    client.post(f"/accounts/invite/{link_token(mail.outbox[-1])}/", {
        "display_name": "Jo", "password1": "Long-pass-987!", "password2": "Long-pass-987!"})
    inv.refresh_from_db()
    assert inv.status == "accepted" and actions(inv)[-1] == "accepted"
    assert Membership.objects.get(user__email="join@x.test", farm=farm_a).role == Role.HELPER


@pytest.mark.parametrize("who", ["manager", "helper", "viewer", "b_owner"])
def test_only_owners_manage_invitations(login, users, farm_a, who):
    inv, _ = invites.create(farm_a, "z@x.test", Role.HELPER, users["owner"])
    c = login(users[who])
    assert c.get(F + "members/").status_code in (403, 404)
    assert c.post(F + f"invites/{inv.pk}/send/").status_code in (403, 404)
    assert c.post(F + f"invites/{inv.pk}/cancel/").status_code in (403, 404)
    assert not InvitationEvent.objects.filter(action__in=["sent", "cancelled"]).exists()


def test_token_is_not_stored_and_resend_replaces_the_link(client, users, farm_a):
    """B.1: only a hash is kept; every send makes a new link and the old one stops working."""
    inv, _ = invites.create(farm_a, "once@x.test", Role.HELPER, users["owner"])
    invites.send(inv, users["owner"])
    first = link_token(mail.outbox[-1])
    assert first not in (inv.token_hash, str(inv.__dict__))
    invites.send(inv, users["owner"])
    second = link_token(mail.outbox[-1])
    assert first != second
    assert client.get(f"/accounts/invite/{first}/").status_code == 404
    assert client.get(f"/accounts/invite/{second}/").status_code == 200


def test_invitation_works_once(client, users, farm_a):
    inv, _ = invites.create(farm_a, "single@x.test", Role.HELPER, users["owner"])
    invites.send(inv, users["owner"])
    url = f"/accounts/invite/{link_token(mail.outbox[-1])}/"
    body = {"display_name": "Jo", "password1": "Long-pass-987!", "password2": "Long-pass-987!"}
    assert client.post(url, body).status_code == 302
    client.logout()
    assert client.post(url, {**body, "display_name": "Evil"}).status_code == 410
    assert User.objects.filter(email="single@x.test").count() == 1


def test_accept_is_atomic_when_already_used(users, farm_a):
    """The conditional UPDATE decides: a second accept of the same invitation raises, even from a stale copy."""
    inv, _ = invites.create(farm_a, "race@x.test", Role.HELPER, users["owner"])
    stale = Invitation.objects.get(pk=inv.pk)
    invites.accept(inv, users["viewer"])
    with pytest.raises(invites.AlreadyUsed):
        invites.accept(stale, users["helper"])
