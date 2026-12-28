"""Only a superuser sees everyone's email address; farm owners never see (or touch) superuser accounts."""
import pytest
from django.core import mail

from accounts import invites
from accounts.models import Membership, Role, User

pytestmark = pytest.mark.django_db
F = "/f/farm-a/"


@pytest.fixture
def boss(farm_a):
    u = User.objects.create_superuser(username="bigboss", email="boss@secret.test", password="pw-12345-long-x",
                                      display_name="Big Boss")
    Membership.objects.create(user=u, farm=farm_a, role=Role.OWNER)
    return u


def test_owner_sees_usernames_not_emails_and_no_superusers(login, users, boss):
    html = login(users["owner"]).get(F + "members/").content.decode()
    assert "@helper_a.test" in html  # the username
    assert "helper@a.test" not in html and "manager@a.test" not in html
    assert "bigboss" not in html and "boss@secret.test" not in html and "Big Boss" not in html


def test_superuser_sees_everything(login, users, boss):
    html = login(boss).get(F + "members/").content.decode()
    assert "helper@a.test" in html and "boss@secret.test" in html and "bigboss" in html


def test_owner_cannot_change_or_remove_a_superuser(login, users, boss):
    m = Membership.objects.get(user=boss, farm__slug="farm-a")
    c = login(users["owner"])
    assert c.post(F + f"members/{m.pk}/", {"action": "remove"}).status_code == 404
    assert c.post(F + f"members/{m.pk}/", {"action": "role", "role": Role.VIEWER}).status_code == 404
    m.refresh_from_db()
    assert m.role == Role.OWNER


def test_inviting_a_superuser_address_does_not_reveal_or_add_it(login, users, boss, farm_a):
    r = login(users["owner"]).post(F + "members/", {"email": "boss@secret.test", "role": Role.VIEWER, "send_now": "on"},
                                   follow=True)
    html = r.content.decode()
    assert "boss@secret.test" not in html and "already has an account" not in html
    assert Membership.objects.get(user=boss, farm=farm_a).role == Role.OWNER  # untouched


def test_invitation_addresses_are_masked_for_owners_but_not_superusers(login, users, boss, farm_a):
    inv, _ = invites.create(farm_a, "janedoe@example.org", Role.HELPER, users["owner"])
    invites.send(inv, users["owner"])
    html = login(users["owner"]).get(F + "members/").content.decode()
    assert "janedoe@example.org" not in html and "j***@example.org" in html
    msgs = login(users["owner"]).post(F + "members/", {"email": "newperson@example.org", "role": Role.HELPER,
                                                       "send_now": "on"}, follow=True).content.decode()
    assert "newperson@example.org" not in msgs
    assert "janedoe@example.org" in login(boss).get(F + "members/").content.decode()


def test_invitations_sent_by_a_superuser_do_not_name_them(login, users, boss, farm_a):
    inv, _ = invites.create(farm_a, "x@example.org", Role.HELPER, boss)
    invites.send(inv, boss)
    html = login(users["owner"]).get(F + "members/").content.decode()
    assert "Big Boss" not in html and "Administrator" in html


def test_activity_log_hides_emails_and_superuser_identity(login, users, boss, farm_a):
    from core.models import AuditLog
    AuditLog.objects.create(action="update", farm_id=farm_a.pk, object_repr="thing", user=boss, user_email=boss.email)
    AuditLog.objects.create(action="update", farm_id=farm_a.pk, object_repr="thing2", user=users["manager"],
                            user_email=users["manager"].email, detail="to someone@example.org")
    html = login(users["owner"]).get(F + "audit/").content.decode()
    assert "boss@secret.test" not in html and "bigboss" not in html and "Administrator" in html
    assert "manager@a.test" not in html and "manager_a.test" in html and "someone@example.org" not in html
    assert "boss@secret.test" in login(boss).get(F + "audit/").content.decode()


def test_assignee_choices_never_list_superusers_or_emails(login, users, boss):
    from planner.sequence_views import UseForm
    f = UseForm(farm=users["owner"].memberships.first().farm)
    names = [str(u) for u in f.fields["assignee"].queryset]
    assert "Big Boss" not in names and not any("@" in n for n in names)
