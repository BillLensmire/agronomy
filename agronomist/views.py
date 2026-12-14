"""Agronomist pages under /f/<farm>/agronomist/."""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import farm_role, require_role
from core import files
from core.crud import FarmModelForm
from garden.models import Bed, LabTest, Planting

from . import jobs, services, tools
from .models import (AIUsage, ChatMessage, ChatSession, Feature, LabInterpretation, LogDraft, PhotoDiagnosis,
                     Proposal, RunStatus)

MAX_PHOTOS = 4
IMAGE_TYPES = ("image/jpeg", "image/png", "image/webp", "image/gif")


def _base(request):
    return f"{request.farm.base_url}agronomist/"


def _poll(busy: bool):
    """Pages poll ?poll=1 while Claude works: 204 (nothing yet), then HX-Refresh to reload once it is done."""
    resp = HttpResponse(status=204)
    if not busy:
        resp["HX-Refresh"] = "true"
    return resp


def _key_ok(request):
    return bool(request.farm.anthropic_key_enc and request.farm.get_anthropic_key())


def _month_cost(farm):
    start = timezone.localdate().replace(day=1)
    return AIUsage.objects.for_farm(farm).filter(created__date__gte=start).aggregate(
        c=Sum("cost_usd"))["c"] or Decimal("0")


def _need_key(request):
    if not _key_ok(request):
        messages.error(request, "This farm has no Anthropic API key yet. The farm owner adds it in Farm settings.")
        return True
    return False


# ----------------------------------------------------------------------------- home
@farm_role(Role.VIEWER)
def home(request, farm):
    f = request.farm
    return render(request, "agronomist/home.html", {
        "key_ok": _key_ok(request),
        "chats": ChatSession.visible_to(f, request.user).annotate(n=Count("messages"))[:12],
        "proposals": Proposal.objects.for_farm(f).filter(status=Proposal.Status.PENDING)[:10],
        "labs": LabInterpretation.objects.for_farm(f).select_related("lab_test")[:6],
        "photos": PhotoDiagnosis.objects.for_farm(f).select_related("bed")[:6],
        "lab_tests": LabTest.objects.for_farm(f)[:8],
        "month_cost": _month_cost(f),
    })


# ----------------------------------------------------------------------------- chat
def _ask(session, user, text, photos=()):
    q = ChatMessage.objects.create(session=session, role=ChatMessage.Role.USER, content=text.strip(), author=user)
    if photos:
        q.photos.set(photos)
    a = ChatMessage.objects.create(session=session, role=ChatMessage.Role.ASSISTANT, status=RunStatus.PENDING)
    session.save()  # bump updated
    jobs.start("ai.chat", a)
    return a


def _chat_photos(request):
    out = []
    for up in request.FILES.getlist("photos")[:MAX_PHOTOS]:
        if (up.content_type or "").lower() in IMAGE_TYPES:
            sf = files.save_upload(up, request.farm, request.user)
            files.make_thumb(sf)
            out.append(sf)
    return out


@farm_role(Role.HELPER)
@require_POST
def chat_new(request, farm):
    text = request.POST.get("q", "").strip()
    if not text:
        return redirect(_base(request))
    if _need_key(request):
        return redirect(_base(request))
    session = ChatSession.objects.create(farm=request.farm, owner=request.user, title=text.splitlines()[0][:120])
    _ask(session, request.user, text, _chat_photos(request))
    return redirect(session.url())


def _session(request, pk):
    s = ChatSession.visible_to(request.farm, request.user).filter(pk=pk).first()
    if s is None:
        raise Http404
    return s


@farm_role(Role.VIEWER)
def chat_detail(request, farm, pk):
    s = _session(request, pk)
    mine = s.owner_id == request.user.pk
    if request.method == "POST":
        if not mine:
            raise PermissionDenied("Only the person who started this conversation can continue it.")
        require_role(request, Role.HELPER)
        text = request.POST.get("q", "").strip()
        if text and not _need_key(request):
            if s.messages.filter(status__in=[RunStatus.PENDING, RunStatus.RUNNING]).exists():
                messages.info(request, "Wait for the current answer first.")
            else:
                _ask(s, request.user, text, _chat_photos(request))
        return redirect(s.url())
    msgs = list(s.messages.prefetch_related("photos", "drafts"))
    if request.GET.get("poll"):
        return _poll(any(m.busy for m in msgs))
    return render(request, "agronomist/chat.html", {
        "session": s, "msgs": msgs, "mine": mine, "busy": any(m.busy for m in msgs), "key_ok": _key_ok(request),
        "can_plan": request.membership.can_edit})


@farm_role(Role.HELPER)
@require_POST
def chat_retry(request, farm, pk, mid):
    s = _session(request, pk)
    if s.owner_id != request.user.pk:
        raise PermissionDenied
    m = get_object_or_404(s.messages, pk=mid, role=ChatMessage.Role.ASSISTANT, status=RunStatus.FAILED)
    if not _need_key(request):
        jobs.start("ai.chat", m)
    return redirect(s.url())


@farm_role(Role.HELPER)
@require_POST
def chat_share(request, farm, pk):
    s = _session(request, pk)
    if s.owner_id != request.user.pk:
        raise PermissionDenied
    s.shared = not s.shared
    s.save(update_fields=["shared"])
    messages.success(request, "Shared with the farm." if s.shared else "Now private to you.")
    return redirect(s.url())


@farm_role(Role.VIEWER)
@require_POST
def chat_delete(request, farm, pk):
    s = _session(request, pk)
    if s.owner_id != request.user.pk and not request.membership.is_owner:
        raise PermissionDenied
    s.delete()
    messages.success(request, "Conversation deleted.")
    return redirect(_base(request))


def _draft(request, pk, did):
    s = _session(request, pk)
    if s.owner_id != request.user.pk:
        raise PermissionDenied("Only the person who started this conversation can save its drafts.")
    return s, get_object_or_404(LogDraft, pk=did, farm=request.farm, message__session=s,
                                status=LogDraft.Status.PENDING)


@farm_role(Role.HELPER)
@require_POST
def draft_save(request, farm, pk, did):
    """Confirm a record Claude drafted from what the user said: only now does it become a real record."""
    s, d = _draft(request, pk, did)
    if d.kind in (LogDraft.Kind.HYPOTHESIS, LogDraft.Kind.RECOMMENDATION):
        require_role(request, Role.MANAGER)  # these change the farm's plan, not just its log
    try:
        with transaction.atomic():
            d.record_url = tools.save_draft(d, request.user)
            d.status, d.saved_by = LogDraft.Status.SAVED, request.user
            d.save()
        messages.success(request, f"Saved: {d.summary}.")
    except (ValueError, KeyError, InvalidOperation):
        messages.error(request, "That draft has values that can't be saved. Discard it and log it by hand.")
    return redirect(s.url())


@farm_role(Role.HELPER)
@require_POST
def draft_discard(request, farm, pk, did):
    s, d = _draft(request, pk, did)
    d.status = LogDraft.Status.DISCARDED
    d.save(update_fields=["status"])
    return redirect(s.url())


@farm_role(Role.MANAGER)
@require_POST
def chat_save_answer(request, farm, pk, mid):
    """Keep an answer (with its sources) as a note in the farm library, where search and claims can use it."""
    s = _session(request, pk)
    m = get_object_or_404(s.messages, pk=mid, role=ChatMessage.Role.ASSISTANT, status=RunStatus.DONE)
    q = s.messages.filter(role=ChatMessage.Role.USER, pk__lt=m.pk).order_by("-pk").first()
    fb = request.farm.base_url
    body = m.content + ("\n\n**Sources**\n" + "\n".join(f"- S{r['n']}: [{r['label']}]({r['url']})" for r in m.sources)
                        if m.sources else "")
    body += f"\n\n*Saved from an agronomist chat, {timezone.localdate():%b %-d, %Y}. AI-written: check before relying on it.*"
    from library.capture import create_note
    item = create_note(request.farm, request.user, "general", (q.content.strip().splitlines()[0] if q else "Agronomist answer")[:200],
                       body, "agronomist")
    messages.success(request, "Saved to your library.")
    return redirect(f"{fb}library/?item={item.pk}")


@farm_role(Role.MANAGER)
@require_POST
def chat_to_plan(request, farm, pk):
    """Turn a conversation into a plan proposal (the conversation is the request)."""
    s = _session(request, pk)
    if _need_key(request):
        return redirect(s.url())
    convo = "\n\n".join(f"{m.get_role_display()}: {m.content}" for m in s.messages.filter(status=RunStatus.DONE))
    p = Proposal.objects.create(farm=request.farm, source=Feature.PLAN, created_by=request.user,
                                title=f"Plan from chat: {s}"[:200], horizon_weeks=8,
                                request="Turn the advice in this conversation into tasks (and plantings if any "
                                        "were discussed):\n\n" + convo[-12000:])
    jobs.start("ai.plan", p)
    return redirect(p.url())


# ----------------------------------------------------------------------------- plans and proposals
class PlanForm(forms.Form):
    request = forms.CharField(label="What do you want a plan for?", widget=forms.Textarea(attrs={
        "rows": 5, "placeholder": "e.g. Get blocks A and B ready for spring: soil prep, compost, and the first "
                                  "plantings of lettuce, peas and onions."}))
    horizon_weeks = forms.IntegerField(label="Weeks ahead", min_value=1, max_value=52, initial=8)


@farm_role(Role.MANAGER)
def plan_new(request, farm):
    form = PlanForm(request.POST or None, initial={"request": request.GET.get("q", "")})
    if request.method == "POST" and form.is_valid() and not _need_key(request):
        p = Proposal.objects.create(farm=request.farm, source=Feature.PLAN, created_by=request.user,
                                    title="New plan", request=form.cleaned_data["request"],
                                    horizon_weeks=form.cleaned_data["horizon_weeks"])
        jobs.start("ai.plan", p)
        return redirect(p.url())
    return render(request, "agronomist/plan_new.html", {"form": form, "key_ok": _key_ok(request)})


@farm_role(Role.VIEWER)
def proposals(request, farm):
    status = request.GET.get("status", "")
    qs = Proposal.objects.for_farm(request.farm).annotate(nt=Count("tasks", distinct=True),
                                                          np=Count("plantings", distinct=True))
    if status:
        qs = qs.filter(status=status)
    return render(request, "agronomist/proposals.html", {"proposals": qs[:100], "status": status,
                                                         "statuses": Proposal.Status.choices})


def _proposal(request, pk):
    return get_object_or_404(Proposal.objects.for_farm(request.farm), pk=pk)


@farm_role(Role.VIEWER)
def proposal_detail(request, farm, pk):
    p = _proposal(request, pk)
    ctx = {"p": p, "tasks": p.tasks.prefetch_related("beds").select_related("task"),
           "plantings": p.plantings.select_related("bed", "crop", "variety", "planting"),
           "can_apply": request.membership.can_edit and p.status == Proposal.Status.PENDING}
    if request.GET.get("poll"):
        return _poll(p.busy)
    return render(request, "agronomist/proposal.html", ctx)


@farm_role(Role.MANAGER)
@require_POST
def proposal_apply(request, farm, pk):
    p = _proposal(request, pk)
    if p.busy:
        messages.info(request, "Still working on it.")
        return redirect(p.url())
    nt, np_ = services.apply_proposal(p, request.user, request.POST.getlist("task"), request.POST.getlist("planting"))
    messages.success(request, f"Created {nt} task{'s' if nt != 1 else ''}"
                              + (f" and {np_} planting{'s' if np_ != 1 else ''}" if np_ else "") + ".")
    return redirect(p.url())


@farm_role(Role.MANAGER)
@require_POST
def proposal_discard(request, farm, pk):
    p = _proposal(request, pk)
    if p.status == Proposal.Status.PENDING:
        p.status = Proposal.Status.DISCARDED
        p.reviewed_by = request.user
        p.reviewed = timezone.now()
        p.save()
        messages.success(request, "Proposal discarded. Nothing was created.")
    return redirect(p.url())


@farm_role(Role.MANAGER)
@require_POST
def proposal_retry(request, farm, pk):
    p = _proposal(request, pk)
    if p.source == Feature.PLAN and p.run_status == RunStatus.FAILED and not _need_key(request):
        p.tasks.all().delete()
        p.plantings.all().delete()
        jobs.start("ai.plan", p)
    return redirect(p.url())


@farm_role(Role.OWNER)
@require_POST
def proposal_delete(request, farm, pk):
    _proposal(request, pk).delete()
    messages.success(request, "Proposal deleted (tasks already created stay).")
    return redirect(f"{_base(request)}proposals/")


# ----------------------------------------------------------------------------- lab tests
@farm_role(Role.MANAGER)
@require_POST
def lab_interpret(request, farm, test_pk):
    test = get_object_or_404(LabTest.objects.for_farm(request.farm), pk=test_pk)
    if _need_key(request):
        return redirect(f"{request.farm.base_url}garden/lab-tests/{test.pk}/edit/")
    if not test.values and not test.report_id:
        messages.error(request, "Enter the results or attach the lab's PDF first.")
        return redirect(f"{request.farm.base_url}garden/lab-tests/{test.pk}/edit/")
    li = LabInterpretation.objects.create(farm=request.farm, lab_test=test, requested_by=request.user,
                                          re_extract=bool(request.POST.get("re_extract")))
    jobs.start("ai.lab", li)
    return redirect(li.url())


@farm_role(Role.VIEWER)
def lab_detail(request, farm, pk):
    li = get_object_or_404(LabInterpretation.objects.for_farm(request.farm).select_related("lab_test", "proposal"),
                           pk=pk)
    ctx = {"li": li, "test": li.lab_test}
    if request.GET.get("poll"):
        return _poll(li.busy)
    return render(request, "agronomist/lab.html", ctx)


@farm_role(Role.MANAGER)
@require_POST
def lab_retry(request, farm, pk):
    li = get_object_or_404(LabInterpretation.objects.for_farm(request.farm), pk=pk)
    if li.status == RunStatus.FAILED and not _need_key(request):
        jobs.start("ai.lab", li)
    return redirect(li.url())


# ----------------------------------------------------------------------------- photos
class PhotoForm(FarmModelForm):
    class Meta:
        model = PhotoDiagnosis
        fields = ["bed", "planting", "question"]
        widgets = {"question": forms.Textarea(attrs={
            "rows": 3, "placeholder": "e.g. Yellowing between the veins on older leaves, started last week after "
                                      "heavy rain."})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["bed"].queryset = Bed.objects.for_farm(self.farm).filter(active=True)
        self.fields["planting"].queryset = (Planting.objects.for_farm(self.farm)
                                            .exclude(status__in=[Planting.Status.DONE, Planting.Status.FAILED])
                                            .select_related("bed", "crop", "variety"))
        self.fields["question"].label = "What are you seeing?"


@farm_role(Role.HELPER)
def photo_new(request, farm):
    form = PhotoForm(request.POST or None, farm=request.farm, initial={"bed": request.GET.get("bed")})
    if request.method == "POST" and form.is_valid():
        ups = [u for u in request.FILES.getlist("photos") if (u.content_type or "").lower() in IMAGE_TYPES]
        if not ups:
            form.add_error(None, "Add at least one photo (JPEG, PNG or WebP).")
        elif not _need_key(request):
            d = form.save(commit=False)
            d.farm = request.farm
            d.requested_by = request.user
            d.save()
            stored = []
            for up in ups[:MAX_PHOTOS]:
                sf = files.save_upload(up, request.farm, request.user)
                files.make_thumb(sf)
                stored.append(sf)
            d.photos.set(stored)
            jobs.start("ai.photo", d)
            return redirect(d.url())
    return render(request, "agronomist/photo_new.html", {"form": form, "key_ok": _key_ok(request),
                                                         "max_photos": MAX_PHOTOS})


def _diag(request, pk):
    return get_object_or_404(PhotoDiagnosis.objects.for_farm(request.farm).select_related("bed", "planting"), pk=pk)


@farm_role(Role.VIEWER)
def photo_detail(request, farm, pk):
    d = _diag(request, pk)
    ctx = {"d": d, "photos": d.photos.all()}
    if request.GET.get("poll"):
        return _poll(d.busy)
    return render(request, "agronomist/photo.html", ctx)


@farm_role(Role.HELPER)
@require_POST
def photo_observe(request, farm, pk):
    d = _diag(request, pk)
    if d.status != RunStatus.DONE:
        raise Http404
    try:
        obs = services.save_as_observation(d, request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(d.url())
    messages.success(request, "Saved as an observation on the bed.")
    return redirect(f"{request.farm.base_url}garden/beds/{obs.bed_id}/")


@farm_role(Role.HELPER)
@require_POST
def photo_retry(request, farm, pk):
    d = _diag(request, pk)
    if d.status == RunStatus.FAILED and not _need_key(request):
        jobs.start("ai.photo", d)
    return redirect(d.url())


# ----------------------------------------------------------------------------- usage
@farm_role(Role.MANAGER)
def usage(request, farm):
    f = request.farm
    today = timezone.localdate()
    month_start = today.replace(day=1)
    qs = AIUsage.objects.for_farm(f)
    by_feature = defaultdict(lambda: {"calls": 0, "cost": Decimal("0")})
    for row in (qs.filter(created__date__gte=month_start).values("feature")
                .annotate(calls=Count("id"), cost=Sum("cost_usd"))):
        by_feature[dict(Feature.choices)[row["feature"]]] = {"calls": row["calls"], "cost": row["cost"]}
    by_user = (qs.filter(created__date__gte=month_start).values("user__email", "user__display_name")
               .annotate(calls=Count("id"), cost=Sum("cost_usd")).order_by("-cost"))
    months = []
    for i in range(5, -1, -1):
        start = (month_start - timedelta(days=31 * i)).replace(day=1)
        nxt = (start + timedelta(days=32)).replace(day=1)
        c = qs.filter(created__date__gte=start, created__date__lt=nxt).aggregate(c=Sum("cost_usd"))["c"]
        months.append({"month": start, "cost": c or Decimal("0")})
    return render(request, "agronomist/usage.html", {
        "month_cost": _month_cost(f), "by_feature": dict(by_feature), "by_user": by_user, "months": months,
        "recent": qs.select_related("user")[:50]})
