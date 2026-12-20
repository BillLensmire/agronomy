"""Shared fixtures: two farms (A and B) with a user at every role, and a Core curator."""
import pytest

from accounts.models import Farm, Membership, Role, User


@pytest.fixture(autouse=True)
def _isolated(settings, tmp_path):
    settings.FILES_DIR = tmp_path / "files"
    settings.SEMANTIC_SEARCH = False
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    settings.MAILERS = {"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}
    settings.STORAGES = {**settings.STORAGES, "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}


@pytest.fixture
def farm_a(db):
    return Farm.objects.create(name="Farm A", slug="farm-a", zip_code="53036")


@pytest.fixture
def farm_b(db):
    return Farm.objects.create(name="Farm B", slug="farm-b")


def _user(email, farm=None, role=None, **extra):
    u = User.objects.create_user(email, None, username=email.replace("@", "_"), **extra)
    if farm:
        Membership.objects.create(user=u, farm=farm, role=role)
    return u


@pytest.fixture
def users(farm_a, farm_b):
    return {
        "owner": _user("owner@a.test", farm_a, Role.OWNER),
        "manager": _user("manager@a.test", farm_a, Role.MANAGER),
        "helper": _user("helper@a.test", farm_a, Role.HELPER),
        "viewer": _user("viewer@a.test", farm_a, Role.VIEWER),
        "b_owner": _user("owner@b.test", farm_b, Role.OWNER),
        "curator": _user("curator@core.test", farm_b, Role.VIEWER, is_core_curator=True),
    }


@pytest.fixture
def login(client):
    def as_(user):
        client.force_login(user)
        return client
    return as_
