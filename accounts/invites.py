"""Invitations: create, email (and re-email), change role, cancel, accept. Every step is logged.

Creating an invitation never sends email by itself; `send` does, and records whether it worked.
"""
import logging

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from .models import Invitation, InvitationEvent, Membership, Role, _expiry

log = logging.getLogger("accounts.invites")
Action = InvitationEvent.Action


def _log(inv, action, by=None, detail=""):
    return InvitationEvent.objects.create(invitation=inv, action=action, detail=detail,
                                          by=by if by is not None and by.is_authenticated else None)


def create(farm, email, role, by) -> tuple[Invitation, bool]:
    """Return (invitation, created). Reuses an open invitation for the same address (updating its role)."""
    email = email.strip().lower()
    inv = Invitation.objects.filter(farm=farm, email=email, accepted_at=None, cancelled_at=None).first()
    if inv:
        if inv.role != role:
            set_role(inv, role, by)
        return inv, False
    inv = Invitation.objects.create(farm=farm, email=email, role=role, invited_by=by)
    _log(inv, Action.CREATED, by, f"as {inv.get_role_display()}")
    return inv, True


def send(inv: Invitation, by=None) -> bool:
    """Email the invitation link. An expired invitation gets a fresh 14 days first. Returns True if sent."""
    if not inv.is_open:
        raise ValueError("This invitation was already accepted or cancelled.")
    if inv.expires <= timezone.now():
        inv.expires = _expiry()
        inv.save(update_fields=["expires"])
        _log(inv, Action.RENEWED, by, f"now expires {timezone.localtime(inv.expires):%b %-d}")
    who = by.name if by is not None and by.is_authenticated else "RegenAgro"
    inv.new_token()  # a new link each time; the old one stops working
    inv.save(update_fields=["token_hash"])
    expires = timezone.localtime(inv.expires)
    try:
        send_mail(
            f"You're invited to {inv.farm.name} on RegenAgro",
            f"{who} invited you to join {inv.farm.name} as {inv.get_role_display()}.\n\n"
            f"Accept the invitation and choose your username here (valid until {expires:%B %-d}).\n"
            f"After that you sign in with your username: we email you a one-time link each time.\n"
            f"{inv.accept_url()}\n",
            settings.DEFAULT_FROM_EMAIL, [inv.email], fail_silently=False)
    except Exception as e:  # SMTP refusals, timeouts, bad config: record them, don't break the page
        log.warning("Invitation %s to %s failed: %s", inv.pk, inv.email, e)
        inv.last_error = f"{type(e).__name__}: {e}"[:500]
        inv.save(update_fields=["last_error"])
        _log(inv, Action.FAILED, by, inv.last_error)
        return False
    inv.send_count += 1
    inv.last_sent_at = timezone.now()
    inv.last_error = ""
    inv.save(update_fields=["send_count", "last_sent_at", "last_error"])
    _log(inv, Action.SENT, by, f"to {inv.email}" + (" (resend)" if inv.send_count > 1 else ""))
    return True


def set_role(inv: Invitation, role, by=None):
    old = inv.get_role_display()
    inv.role = role
    inv.save(update_fields=["role"])
    _log(inv, Action.ROLE, by, f"{old} → {inv.get_role_display()}")


def cancel(inv: Invitation, by=None):
    inv.cancelled_at = timezone.now()
    inv.save(update_fields=["cancelled_at"])
    _log(inv, Action.CANCELLED, by)


class AlreadyUsed(Exception):
    """The invitation was accepted or cancelled between the page loading and the form being sent."""


def accept(inv: Invitation, user):
    """Single use (B.1): the conditional UPDATE is the lock, so two simultaneous requests cannot both win."""
    now = timezone.now()
    won = Invitation.objects.filter(pk=inv.pk, accepted_at__isnull=True, cancelled_at__isnull=True,
                                    expires__gt=now).update(accepted_at=now)
    if won != 1:
        raise AlreadyUsed()
    inv.accepted_at = now
    Membership.objects.update_or_create(user=user, farm=inv.farm, defaults={"role": inv.role})
    _log(inv, Action.ACCEPTED, user, f"joined as {Role(inv.role).label}")
