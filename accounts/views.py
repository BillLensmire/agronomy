import json

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.core import signing
from django.core.mail import send_mail
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.http import HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import invites, loginlinks
from .forms import (AcceptInviteForm, ChooseUsernameForm, EmailChangeForm, FarmForm, InviteForm, LoginCodeForm, LoginRequestForm,
                    NewFarmForm, ProfileForm)
from .models import Farm, Invitation, InvitationEvent, Membership, PushSubscription, Role, User
from .permissions import farm_role
from core.templatetags.agro import mask_emails, person_name


BACKEND = "accounts.throttle.ThrottledModelBackend"


@login_required
def home(request):
    """Go to the last farm used; otherwise list farms."""
    if not request.user.username:
        return redirect("/accounts/username/")
    farms = my_farms(request.user)
    last = request.user.last_farm
    # App-icon shortcuts (PWA manifest) land on a page of the last farm used.
    go = {"log": "garden/log/", "reminders": "reminders/"}.get(request.GET.get("go", ""), "")
    if last and last in farms and "list" not in request.GET:
        return redirect(last.base_url + go)
    if len(farms) == 1 and "list" not in request.GET:
        return redirect(farms[0].base_url + go)
    return render(request, "accounts/farms.html", {"farms": farms})


def my_farms(user):
    if user.is_superuser:
        return list(Farm.objects.all())
    return [m.farm for m in Membership.objects.filter(user=user).select_related("farm")]


@login_required
def farm_new(request):
    """Create a farm. Inviting its owner is a separate step on the farm's Users page."""
    if not request.user.is_superuser:
        raise PermissionDenied("Only the site administrator creates farms.")
    form = NewFarmForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        farm = form.save()
        from planner.models import ensure_defaults
        ensure_defaults(farm)
        messages.success(request, f"{farm.name} created. Now invite its owner.")
        return redirect(f"{farm.base_url}members/?role={Role.OWNER}")
    return render(request, "accounts/farm_new.html", {"form": form})


@farm_role(Role.OWNER)
def farm_settings(request, farm):
    form = FarmForm(request.POST or None, instance=request.farm)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Farm settings saved.")
        return redirect(f"{request.farm.base_url}settings/")
    return render(request, "accounts/farm_settings.html", {"form": form})


def _users_url(request):
    return f"{request.farm.base_url}members/"


def _shown(request, email):
    """Only a superuser sees full email addresses; owners see j***@domain."""
    return mask_emails(email, request.user)


def _send_message(request, inv, ok):
    if ok:
        messages.success(request, f"Invitation emailed to {_shown(request, inv.email)}.")
    else:
        messages.error(request, f"The email to {_shown(request, inv.email)} failed ({mask_emails(inv.last_error, request.user)}). "
                                f"You can retry, or copy the link and send it yourself.")


def _visible_memberships(request):
    """Owners never see superuser accounts; superusers see everyone."""
    q = Membership.objects.filter(farm=request.farm)
    return q if request.user.is_superuser else q.filter(user__is_superuser=False)


@farm_role(Role.OWNER)
def members(request, farm):
    """User management: members and their roles, invitations and the invitation log."""
    initial = {"send_now": True}
    if request.GET.get("role") in Role.values:
        initial["role"] = request.GET["role"]
    form = InviteForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"].lower()
        role = form.cleaned_data["role"]
        user = User.objects.filter(email=email).first()
        if user and user.is_superuser and not request.user.is_superuser:
            user = None  # superuser accounts are invisible to owners: handled like any new address
        if user:
            Membership.objects.update_or_create(user=user, farm=request.farm, defaults={"role": role})
            messages.success(request, f"{_shown(request, email)} already has an account and was added as {Role(role).label}.")
        else:
            inv, created = invites.create(request.farm, email, role, request.user)
            if form.cleaned_data["send_now"]:
                _send_message(request, inv, invites.send(inv, request.user))
            elif created:
                messages.success(request, f"Invitation for {_shown(request, email)} created, not emailed. Its link, shown only now: "
                                          f"{inv.accept_url()}")
            else:
                messages.info(request, f"{_shown(request, email)} already has an open invitation (shown below).")
        return redirect(_users_url(request))
    invitations = Invitation.objects.filter(farm=request.farm)
    return render(request, "accounts/members.html", {
        "form": form,
        "members": _visible_memberships(request).select_related("user").order_by("user__username"),
        "invites": invitations.filter(accepted_at=None, cancelled_at=None).select_related("invited_by"),
        "events": InvitationEvent.objects.filter(invitation__farm=request.farm)
                  .select_related("invitation", "by")[:100],
        "roles": Role.choices,
    })


@require_POST
@farm_role(Role.OWNER)
def member_update(request, farm, pk):
    m = get_object_or_404(_visible_memberships(request), pk=pk)
    who = m.user.email if request.user.is_superuser else (m.user.username or "that user")
    action = request.POST.get("action")
    owners = Membership.objects.filter(farm=request.farm, role=Role.OWNER)
    if action == "remove":
        if m.role == Role.OWNER and owners.count() == 1:
            messages.error(request, "A farm needs at least one owner.")
        else:
            m.delete()
            messages.success(request, f"{who} removed.")
    elif action == "role" and request.POST.get("role") in Role.values:
        new = request.POST["role"]
        if m.role == Role.OWNER and new != Role.OWNER and owners.count() == 1:
            messages.error(request, "A farm needs at least one owner.")
        else:
            m.role = new
            m.save()
            messages.success(request, f"{who} is now {Role(new).label}.")
    return redirect(_users_url(request))


def _open_invite(request, pk):
    return get_object_or_404(Invitation, pk=pk, farm=request.farm, accepted_at=None, cancelled_at=None)


@require_POST
@farm_role(Role.OWNER)
def invite_send(request, farm, pk):
    """Send, or resend, an invitation email (an expired one gets a fresh 14 days)."""
    inv = _open_invite(request, pk)
    _send_message(request, inv, invites.send(inv, request.user))
    return redirect(_users_url(request))


@require_POST
@farm_role(Role.OWNER)
def invite_link(request, farm, pk):
    """Make a new link without emailing it. Only a hash is stored (B.1), so the link is shown once and the old one dies."""
    inv = _open_invite(request, pk)
    inv.new_token()
    inv.save(update_fields=["token_hash"])
    invites._log(inv, invites.Action.RENEWED, request.user, "new link made (not emailed)")
    messages.success(request, f"New link for {_shown(request, inv.email)}, shown only now (the previous link no longer works): {inv.accept_url()}")
    return redirect(_users_url(request))


@require_POST
@farm_role(Role.OWNER)
def invite_update(request, farm, pk):
    inv = _open_invite(request, pk)
    role = request.POST.get("role")
    if role in Role.values and role != inv.role:
        invites.set_role(inv, role, request.user)
        messages.success(request, f"The invitation for {_shown(request, inv.email)} is now for {Role(role).label}.")
    return redirect(_users_url(request))


@require_POST
@farm_role(Role.OWNER)
def invite_cancel(request, farm, pk):
    inv = _open_invite(request, pk)
    invites.cancel(inv, request.user)
    messages.success(request, f"Invitation for {_shown(request, inv.email)} cancelled; its link no longer works.")
    return redirect(_users_url(request))


def accept_invite(request, token):
    inv = get_object_or_404(Invitation, token_hash=Invitation.hash_token(token))
    if not inv.is_valid:
        return render(request, "accounts/invite_invalid.html", {"inv": inv}, status=410)
    existing = User.objects.filter(email=inv.email).first()
    if existing:
        if request.user.is_authenticated and request.user == existing:
            try:
                invites.accept(inv, existing)
            except invites.AlreadyUsed:
                return render(request, "accounts/invite_invalid.html", {"inv": inv}, status=410)
            return redirect(inv.farm.base_url)
        messages.info(request, f"You already have an account. Sign in as {inv.email} to join {inv.farm.name}.")
        return redirect(f"/accounts/login/?next=/accounts/invite/{token}/")
    form = AcceptInviteForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                user = User.objects.create_user(inv.email, None, username=form.cleaned_data["username"],
                                                display_name=form.cleaned_data["display_name"])
                invites.accept(inv, user)
        except invites.AlreadyUsed:
            return render(request, "accounts/invite_invalid.html", {"inv": inv}, status=410)
        except IntegrityError:  # the username (or email) was taken a moment ago
            form.add_error("username", "That username is taken. Please choose another.")
            return render(request, "accounts/accept_invite.html", {"inv": inv, "form": form})
        login(request, user, backend=BACKEND)
        messages.success(request, f"Welcome to {inv.farm.name}!")
        return redirect(inv.farm.base_url)
    return render(request, "accounts/accept_invite.html", {"inv": inv, "form": form})


def login_request(request):
    """Ask for a sign-in link by username. The answer is the same whether or not the username exists."""
    next_url = loginlinks.safe_next(request, request.POST.get("next") or request.GET.get("next", ""))
    if request.user.is_authenticated and request.method == "GET":
        return redirect(next_url or "/")
    form = LoginRequestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        loginlinks.request_link(form.cleaned_data["username"], request, next_url)
        return render(request, "accounts/login_code.html", {
            "form": LoginCodeForm(initial={"username": form.cleaned_data["username"]}), "next": next_url, "sent": True})
    return render(request, "accounts/login.html", {"form": form, "next": next_url})


def login_code(request):
    """Type the emailed code (for an installed app, where the emailed link would open in the browser instead)."""
    next_url = loginlinks.safe_next(request, request.POST.get("next") or request.GET.get("next", ""))
    if request.user.is_authenticated and request.method == "GET":
        return redirect(next_url or "/")
    form = LoginCodeForm(request.POST or None)
    if request.method == "POST":
        user = loginlinks.consume_code(request.POST.get("username", ""), request.POST.get("code", ""), request) \
            if form.is_valid() else None
        if user is not None:
            login(request, user, backend=BACKEND)
            return redirect("/accounts/username/" if not user.username else (next_url or "/"))
        # One answer for every failure (wrong, expired, used up, unknown user).
        form = LoginCodeForm(initial={"username": request.POST.get("username", "")[:254]})
        return render(request, "accounts/login_code.html", {
            "form": form, "next": next_url, "failed": True}, status=400)
    return render(request, "accounts/login_code.html", {"form": form, "next": next_url})


def signin(request, token):
    """The emailed link. GET only shows a button (mail scanners open links); the POST uses the link up."""
    next_url = loginlinks.safe_next(request, request.POST.get("next") or request.GET.get("next", ""))
    if request.method == "POST":
        user = loginlinks.consume(token)
        if user is None:
            return render(request, "accounts/link_invalid.html", status=410)
        login(request, user, backend=BACKEND)
        if not user.username:
            return redirect("/accounts/username/")
        return redirect(next_url or "/")
    if not loginlinks.is_valid(token):
        return render(request, "accounts/link_invalid.html", status=410)
    return render(request, "accounts/signin_confirm.html", {"next": next_url})


@login_required
def choose_username(request):
    """Accounts made before usernames existed pick one here, once, right after their first link sign-in."""
    if request.user.username:
        return redirect("/")
    form = ChooseUsernameForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        request.user.username = form.cleaned_data["username"]
        try:
            request.user.save(update_fields=["username"])
        except IntegrityError:
            request.user.username = None
            form.add_error("username", "That username is taken. Please choose another.")
        else:
            messages.success(request, f"Your username is {request.user.username}. Use it to sign in next time.")
            return redirect("/")
    return render(request, "accounts/form_page.html", {
        "form": form, "title": "Choose your username",
        "intro": "You'll sign in with this username; we email a one-time link to your address. It can't be changed later."})


EMAIL_SALT = "accounts.email-change"
EMAIL_MAX_AGE = 60 * 60


@login_required
@require_POST
def email_change(request):
    """Step 1: a confirmation link goes to the NEW address. The email changes only when it is opened."""
    form = EmailChangeForm(request.POST, user=request.user)
    if form.is_valid():
        new = form.cleaned_data["email"]
        token = signing.dumps({"uid": request.user.pk, "email": new}, salt=EMAIL_SALT)
        try:
            send_mail("Confirm your new RegenAgro email",
                      f"Open this link while signed in to RegenAgro to use this address for your account "
                      f"(valid for one hour):\n{settings.SITE_URL}/accounts/email/confirm/{token}/\n",
                      settings.DEFAULT_FROM_EMAIL, [new], fail_silently=False)
            messages.success(request, f"A confirmation link was sent to {new}. Your email changes when you open it.")
        except Exception:
            messages.error(request, "The confirmation email could not be sent. Try again later.")
    else:
        messages.error(request, " ".join(e for errs in form.errors.values() for e in errs))
    return redirect("/accounts/profile/")


@login_required
def email_confirm(request, token):
    """Step 2: the signed link, opened by the signed-in owner of the account."""
    try:
        data = signing.loads(token, salt=EMAIL_SALT, max_age=EMAIL_MAX_AGE)
    except signing.BadSignature:
        return render(request, "accounts/message.html", {"title": "Link not valid", "text": "This link has expired or is not valid. "
                      "Ask for a new one from your profile.", "link": "/accounts/profile/"}, status=410)
    if data.get("uid") != request.user.pk:
        raise PermissionDenied("This link belongs to another account.")
    new = data["email"]
    if request.method == "POST":
        if User.objects.filter(email__iexact=new).exclude(pk=request.user.pk).exists():
            messages.error(request, "That address now belongs to another account.")
        else:
            request.user.email = new
            request.user.save(update_fields=["email"])
            messages.success(request, f"Your email is now {new}.")
        return redirect("/accounts/profile/")
    return render(request, "accounts/message.html", {"title": "Confirm your new email", "text": f"Use {new} for your account?",
                                                      "post_button": "Yes, change my email"})


@login_required
def profile(request):
    form = ProfileForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Profile saved.")
        return redirect("/accounts/profile/")
    from core import notify, webpush
    return render(request, "accounts/profile.html", {
        "form": form, "farms": my_farms(request.user),
        "memberships": Membership.objects.filter(user=request.user).select_related("farm"),
        "email_form": EmailChangeForm(user=request.user), "vapid_key": webpush.vapid().public_key_b64,
        "devices": request.user.push_subscriptions.all(), "email_on": notify.email_configured()})


@login_required
@require_POST
def push_subscribe(request):
    """Store this browser's push subscription (JSON from PushManager.subscribe())."""
    try:
        sub = json.loads(request.POST.get("subscription", ""))
        endpoint, keys = sub["endpoint"], sub["keys"]
        p256dh, auth = keys["p256dh"], keys["auth"]
    except (ValueError, KeyError, TypeError):
        return HttpResponseBadRequest("Bad subscription")
    if not endpoint.startswith("https://") or len(endpoint) > 1000:
        return HttpResponseBadRequest("Bad endpoint")
    label = (request.POST.get("label") or "")[:40]
    ua = request.headers.get("User-Agent", "")
    browser = next((name for key, name in (("Edg", "Edge"), ("Firefox", "Firefox"), ("Chrome", "Chrome"),
                                           ("Safari", "Safari")) if key in ua), "Browser")
    label = f"{browser} on {label or 'this device'}"
    PushSubscription.objects.update_or_create(endpoint=endpoint, defaults={
        "user": request.user, "p256dh": p256dh, "auth": auth, "label": label, "failures": 0})
    if not request.user.alert_push:
        User.objects.filter(pk=request.user.pk).update(alert_push=True)
    return JsonResponse({"ok": True})


@login_required
@require_POST
def push_unsubscribe(request):
    q = PushSubscription.objects.filter(user=request.user)
    if request.POST.get("pk", "").isdigit():
        q = q.filter(pk=int(request.POST["pk"]))
    else:
        q = q.filter(endpoint=request.POST.get("endpoint", ""))
    q.delete()
    if request.headers.get("X-CSRFToken"):
        return JsonResponse({"ok": True})
    messages.success(request, "Device removed.")
    return redirect("/accounts/profile/")


@login_required
@require_POST
def push_test(request):
    from core.notify import push_to_user
    n = push_to_user(request.user, "🌱 Test from RegenAgro", "Notifications work on this device.", "/accounts/profile/",
                     tag="test")
    if n:
        messages.success(request, f"Sent to {n} device{'s' if n != 1 else ''}. It should pop up in a few seconds.")
    else:
        messages.error(request, "No device accepted it. Turn notifications on again on the phone.")
    return redirect("/accounts/profile/")


@farm_role(Role.OWNER)
def audit_log(request, farm):
    """Who changed what on this farm (STANDARD.md D.1). Read-only; owners only."""
    from django.core.paginator import Paginator
    from core.models import AuditLog
    qs = AuditLog.objects.filter(farm_id=request.farm.pk)
    action = request.GET.get("action", "")
    if action:
        qs = qs.filter(action=action)
    model = request.GET.get("model", "").strip()
    if model:
        qs = qs.filter(model__icontains=model)
    if not request.user.is_superuser:  # superuser accounts are invisible to owners
        hidden = [str(pk) for pk in User.objects.filter(is_superuser=True).values_list("pk", flat=True)]
        qs = qs.exclude(model="accounts.User", object_id__in=hidden)
    qs = qs.select_related("user")
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    for e in page:
        e.who = ("system" if not e.user_email else mask_emails(e.user_email, request.user)) if request.user.is_superuser else (
            person_name(e.user, request.user) if e.user else ("Administrator" if e.user_email in _superuser_emails() else "former member"))
        if not request.user.is_superuser:
            e.object_repr = mask_emails(e.object_repr, request.user)
            e.detail = mask_emails(e.detail, request.user)
            e.changes = {k: [mask_emails(v[0], request.user), mask_emails(v[1], request.user)] for k, v in (e.changes or {}).items()}
    actions = list(AuditLog.objects.filter(farm_id=request.farm.pk).order_by().values_list("action", flat=True).distinct())
    return render(request, "accounts/audit.html", {"page": page, "actions": actions, "action": action, "model": model})


def _superuser_emails():
    return set(User.objects.filter(is_superuser=True).values_list("email", flat=True))
