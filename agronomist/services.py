"""The four AI features. Each run_* function is called by the background worker (see jobs.py); each one
reads only the farm's own data, calls Claude once or twice, and stores the result for the page to show."""
import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from garden.models import Bed, Crop, LabTest, Observation, Planting, Variety
from planner.models import Area, Task, areas_for

from . import claude, context, prompts, tools
from .models import (ChatMessage, Feature, LabInterpretation, PhotoDiagnosis, Proposal, ProposedPlanting,
                     ProposedTask, RunStatus)

HISTORY_TURNS = 12  # earlier messages resent with each chat question


def _date(s: str):
    try:
        return date.fromisoformat((s or "").strip()[:10])
    except ValueError:
        return None


# ----------------------------------------------------------------------------- proposals from Claude's output
def _beds_by_name(farm) -> dict:
    return {b.name.lower(): b for b in Bed.objects.for_farm(farm)}


def add_tasks(proposal: Proposal, tasks, earliest=None, latest=None) -> int:
    """Store Claude's suggested tasks on a proposal. Bed names are matched against this farm's beds only."""
    farm = proposal.farm
    beds = _beds_by_name(farm)
    valid_areas = {a for a, _, _ in areas_for(farm, personal=False)} or {"general"}
    n = 0
    for t in tasks:
        due = _date(t.due_date)
        if due and earliest and due < earliest:
            due = earliest
        if due and latest and due > latest + timedelta(days=60):
            due = None  # wildly outside the window: leave undated rather than invent a date
        pt = ProposedTask.objects.create(
            proposal=proposal, title=t.title.strip()[:200] or "Task", notes=t.notes.strip(),
            area=t.area if t.area in valid_areas else Area.GENERAL, due_date=due,
            priority=t.priority if t.priority in (0, 1, 2, 3) else 0)
        matched = [beds[b.lower().strip()] for b in t.bed_names if b.lower().strip() in beds]
        unmatched = [b for b in t.bed_names if b.lower().strip() not in beds]
        if matched:
            pt.beds.set(matched)
        if unmatched:
            pt.notes += f"\n\n_Beds not found on this farm: {', '.join(unmatched)}_"
            pt.save(update_fields=["notes"])
        n += 1
    return n


def add_plantings(proposal: Proposal, plantings) -> list[str]:
    farm = proposal.farm
    beds = _beds_by_name(farm)
    crops = {c.name.lower(): c for c in Crop.objects.visible_to(farm)}
    skipped = []
    for p in plantings:
        bed = beds.get(p.bed_name.lower().strip())
        crop = crops.get(p.crop_name.lower().strip())
        if bed is None or crop is None:
            skipped.append(f"{p.crop_name} in {p.bed_name}")
            continue
        variety = None
        if p.variety_name.strip():
            variety = Variety.objects.visible_to(farm).filter(crop=crop, name__iexact=p.variety_name.strip()).first()
        dates = {f: _date(getattr(p, f)) for f in ("start_indoors_date", "sow_date", "transplant_date",
                                                   "first_harvest_date")}
        first = next((d for d in dates.values() if d), None)
        try:
            feet = Decimal(str(p.bed_feet)) if p.bed_feet and p.bed_feet > 0 else None
        except InvalidOperation:
            feet = None
        ProposedPlanting.objects.create(
            proposal=proposal, bed=bed, crop=crop, variety=variety,
            year=(first or timezone.localdate()).year, bed_feet=feet, notes=p.notes.strip(), **dates)
    return skipped


@transaction.atomic
def apply_proposal(proposal: Proposal, user, task_ids, planting_ids) -> tuple[int, int]:
    """Create the real Tasks and Plantings the reviewer ticked. Returns (tasks, plantings) created."""
    from planner.services import save_task, sync_planting
    if proposal.status != Proposal.Status.PENDING:
        return 0, 0
    task_ids, planting_ids = set(map(int, task_ids)), set(map(int, planting_ids))
    made_t = made_p = 0
    for pt in proposal.tasks.prefetch_related("beds"):
        pt.accepted = pt.pk in task_ids
        if pt.accepted and pt.task_id is None:
            beds = list(pt.beds.all())
            notes = pt.notes
            if len(beds) > 1:
                notes = f"**Beds:** {', '.join(b.name for b in beds)}\n\n{notes}"
            notes += f"\n\n_Suggested by the AI agronomist: [{proposal.title}]({proposal.url()})_"
            task = save_task(Task(farm=proposal.farm, title=pt.title, notes=notes, area=pt.area,
                                  due_date=pt.due_date, priority=pt.priority, owner=user,
                                  bed=beds[0] if len(beds) == 1 else None))
            pt.task = task
            made_t += 1
        pt.save()
    for pp in proposal.plantings.select_related("crop", "variety", "bed"):
        pp.accepted = pp.pk in planting_ids
        if pp.accepted and pp.planting_id is None:
            planting = Planting.objects.create(
                farm=proposal.farm, bed=pp.bed, crop=pp.crop, variety=pp.variety, year=pp.year,
                start_indoors_date=pp.start_indoors_date, sow_date=pp.sow_date,
                transplant_date=pp.transplant_date, first_harvest_date=pp.first_harvest_date,
                bed_feet=pp.bed_feet, notes=pp.notes)
            sync_planting(planting)
            pp.planting = planting
            made_p += 1
        pp.save()
    proposal.status = Proposal.Status.APPLIED
    proposal.reviewed_by = user
    proposal.reviewed = timezone.now()
    proposal.save()
    return made_t, made_p


# ----------------------------------------------------------------------------- chat
CITE = re.compile(r"\[S(\d+)\]")


def run_chat(msg: ChatMessage) -> None:
    """Answer the user message just before `msg` (an empty assistant message waiting to be filled)."""
    session = msg.session
    farm = session.farm
    question_msg = session.messages.filter(role=ChatMessage.Role.USER, pk__lt=msg.pk).order_by("-pk").first()
    if question_msg is None:
        raise claude.ClaudeError("There is no question to answer.")
    user = question_msg.author
    msg.drafts.filter(status="pending").delete()  # a retry starts clean
    sources = context.chat_sources(farm, user, question_msg.content)
    history = list(session.messages.filter(pk__lt=question_msg.pk, status=RunStatus.DONE)
                   .exclude(content="").order_by("-pk")[:HISTORY_TURNS])[::-1]
    messages = []
    for m in history:
        if messages and messages[-1]["role"] == m.role:
            messages[-1]["content"] += "\n\n" + m.content
        else:
            messages.append({"role": m.role, "content": m.content})
    if messages and messages[0]["role"] == "assistant":
        messages.insert(0, {"role": "user", "content": "(earlier conversation)"})
    content = [{"type": "text", "text": "Sources for this question:\n\n" + "\n\n".join(s.block() for s in sources)}]
    content += [claude.image_block(f) for f in question_msg.photos.all() if f.is_image]
    content.append({"type": "text", "text": f"Question: {question_msg.content}"})
    if messages and messages[-1]["role"] == "user":
        messages.append({"role": "assistant", "content": "(no answer)"})
    messages.append({"role": "user", "content": content})
    box = tools.ToolBox(farm, user, msg, sources)
    answer = claude.call_tools(farm, user, Feature.CHAT, system=prompts.CHAT, messages=messages, tools=tools.TOOLS,
                               run_tool=box, effort="medium")
    used = {int(n) for n in CITE.findall(answer)}
    msg.content = answer
    msg.sources = [s.ref() for s in sources if s.n in used]
    msg.status = RunStatus.DONE
    msg.error = ""
    msg.save()
    if not session.title:
        session.title = question_msg.content.strip().splitlines()[0][:120]
    session.save()


# ----------------------------------------------------------------------------- lab tests
def _merge_extraction(test: LabTest, ex) -> dict:
    values = dict(test.values or {})
    for v in ex.values:
        name = v.name.strip()
        if not name:
            continue
        if v.value is not None:
            values[name] = v.value
        elif v.text.strip():
            values[name] = v.text.strip()
    test.values = values
    fields = ["values"]
    if ex.lab and not test.lab:
        test.lab = ex.lab[:100]
        fields.append("lab")
    if ex.leaf and not test.leaf:
        test.leaf = ex.leaf
        fields.append("leaf")
    test.save(update_fields=fields)
    return {"lab": ex.lab, "sample_date": ex.sample_date, "test_type": ex.test_type, "leaf": ex.leaf,
            "notes": ex.notes, "values": [v.model_dump() for v in ex.values]}


def run_lab(interp: LabInterpretation) -> None:
    test = interp.lab_test
    farm = interp.farm
    user = interp.requested_by
    if test.report_id and (interp.re_extract or not test.values):
        ex = claude.call(farm, user, Feature.LAB, system=prompts.LAB_EXTRACT, output=prompts.LabExtraction,
                         effort="medium", messages=[{"role": "user", "content": [
                             claude.file_block(test.report),
                             {"type": "text", "text": f"This is a {test.get_type_display().lower()} report. "
                                                      "Copy every result."}]}])
        interp.extracted = _merge_extraction(test, ex)
        interp.save(update_fields=["extracted"])
        test.refresh_from_db()
    if not test.values:
        raise claude.ClaudeError("This test has no results to interpret. Enter the values or attach the lab's PDF.")
    today = timezone.localdate()
    beds = list(test.beds.all())
    parts = [
        "Farm:\n" + context.farm_profile(farm),
        "The test:\n" + context.lab_test_text(test, interpretation=False),
        "Earlier tests (for trends):\n" + "\n\n".join(
            context.lab_test_text(t, interpretation=False)
            for t in LabTest.objects.for_farm(farm).exclude(pk=test.pk).prefetch_related("beds")[:3]) or "none",
        "Beds tested:\n" + ("\n\n".join(context.bed_history(farm, b) for b in beds[:6]) if beds else "Not linked to beds."),
        "Farm catalog (prefer these):\n" + context.catalog_text(farm),
        "Weather:\n" + context.weather_text(farm),
        "Open tasks (don't duplicate):\n" + context.tasks_text(farm, user),
        f"Date tasks between {today} and {today + timedelta(weeks=12)}. "
        + (f"Bed names to use: {', '.join(b.name for b in beds)}." if beds else ""),
    ]
    out = claude.call(farm, user, Feature.LAB, system=prompts.LAB_INTERPRET, output=prompts.LabPlanOut,
                      effort="high", max_tokens=20000, messages=[{"role": "user", "content": "\n\n".join(parts)}])
    with transaction.atomic():
        proposal = Proposal.objects.create(
            farm=farm, source=Feature.LAB, lab_test=test, created_by=user,
            title=f"Plan from {test.get_type_display().lower()} {test.sample_date}", summary=out.summary_md)
        add_tasks(proposal, out.tasks, earliest=today, latest=today + timedelta(weeks=12))
        interp.summary = out.summary_md
        interp.findings = [f.model_dump() for f in out.findings]
        interp.proposal = proposal
        interp.status = RunStatus.DONE
        interp.error = ""
        interp.save()
        if not test.interpretation.strip():
            test.interpretation = out.summary_md
            test.save(update_fields=["interpretation"])


# ----------------------------------------------------------------------------- plans
def run_plan(proposal: Proposal) -> None:
    farm = proposal.farm
    user = proposal.created_by
    today = timezone.localdate()
    end = today + timedelta(weeks=proposal.horizon_weeks)
    parts = [
        "Farm:\n" + context.farm_profile(farm),
        "Beds:\n" + context.bed_list(farm),
        "Plantings:\n" + context.plantings_text(farm),
        "Crops and their planting windows this year:\n" + context.crops_text(farm),
        "Lab tests:\n" + context.lab_tests_text(farm),
        "Recent observations:\n" + context.observations_text(farm),
        "Brix:\n" + context.brix_text(farm),
        "Recent applications:\n" + context.applications_text(farm),
        "Catalog:\n" + context.catalog_text(farm),
        "Weather:\n" + context.weather_text(farm),
        "Open tasks (don't duplicate):\n" + context.tasks_text(farm, user, days=7 * proposal.horizon_weeks),
        f"Plan window: {today} to {end} ({proposal.horizon_weeks} weeks).",
        f"Request: {proposal.request}",
    ]
    out = claude.call(farm, user, Feature.PLAN, system=prompts.PLAN, output=prompts.PlanOut, effort="high",
                      messages=[{"role": "user", "content": "\n\n".join(parts)}])
    with transaction.atomic():
        proposal.title = out.title.strip()[:200] or proposal.title
        add_tasks(proposal, out.tasks, earliest=today, latest=end)
        skipped = add_plantings(proposal, out.plantings)
        proposal.summary = out.summary_md
        if skipped:
            proposal.summary += ("\n\n_Not added (bed or crop not found on this farm): "
                                 + "; ".join(skipped) + "._")
        proposal.run_status = RunStatus.DONE
        proposal.error = ""
        proposal.save()


# ----------------------------------------------------------------------------- photos
def run_photo(diag: PhotoDiagnosis) -> None:
    farm = diag.farm
    user = diag.requested_by
    today = timezone.localdate()
    parts = ["Farm:\n" + context.farm_profile(farm), "Weather:\n" + context.weather_text(farm)]
    if diag.bed_id:
        parts.append("The bed in the photo:\n" + context.bed_history(farm, diag.bed))
    if diag.planting_id:
        p = diag.planting
        parts.append(f"The planting: {p}, status {p.get_status_display()}, transplanted {p.transplant_date}, "
                     f"sown {p.sow_date}.")
    parts.append(f"Date any tasks between {today} and {today + timedelta(weeks=4)}.")
    parts.append("The grower says: " + (diag.question.strip() or "(nothing; diagnose from the photos)"))
    content = [claude.image_block(f) for f in diag.photos.all()]
    content.append({"type": "text", "text": "\n\n".join(parts)})
    out = claude.call(farm, user, Feature.PHOTO, system=prompts.PHOTO, output=prompts.PhotoOut, effort="high",
                      messages=[{"role": "user", "content": content}])
    with transaction.atomic():
        diag.summary = out.summary_md
        diag.issues = [i.model_dump() for i in out.issues]
        diag.pyramid_level = out.pyramid_level if 0 <= out.pyramid_level <= 4 else 0
        if out.tasks:
            proposal = Proposal.objects.create(
                farm=farm, source=Feature.PHOTO, created_by=user, summary=out.summary_md,
                title=f"Follow-up from photo diagnosis {today}"
                      + (f" ({diag.bed.name})" if diag.bed_id else ""))
            add_tasks(proposal, out.tasks, earliest=today, latest=today + timedelta(weeks=4))
            diag.proposal = proposal
        diag.status = RunStatus.DONE
        diag.error = ""
        diag.save()


def save_as_observation(diag: PhotoDiagnosis, user) -> Observation:
    if diag.observation_id:
        return diag.observation
    if not diag.bed_id:
        raise ValueError("Pick a bed first.")
    top = ", ".join(i["name"] for i in diag.issues[:3])
    obs = Observation.objects.create(
        farm=diag.farm, bed=diag.bed, planting=diag.planting, date=timezone.localdate(),
        pyramid_level=diag.pyramid_level, observer=user,
        notes=(diag.question + "\n\n" if diag.question else "") + f"AI photo diagnosis: {top}\n\n{diag.url()}")
    obs.photos.set(diag.photos.all())
    diag.observation = obs
    diag.save(update_fields=["observation"])
    return obs
