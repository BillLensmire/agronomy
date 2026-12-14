"""What Claude gets to see: numbered sources from the library (Core + this farm only) and the farm's own
records. Everything here is scoped to one farm; nothing from another farm can reach a prompt."""
import re
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from django.utils.html import strip_tags

from garden.models import Bed, BrixReading, Crop, FieldTest, LabTest, Observation, Planting, Variety
from inputs.models import Application, Material, Recipe, TankMix
from library.models import Chunk, Item
from planner.models import Task

LIBRARY_HITS = 6
EXCERPT_CHARS = 1800
STOP = set("""a an and are as at be but by can do does for from how i if in is it my of on or should so that the
this to was what when where which who why will with you your me we our there their they them have has had
any some about into than then too very just also get got use using""".split())


@dataclass
class Source:
    n: int
    label: str
    url: str
    text: str
    claim: int | None = None  # set when this source is a claim, so a recommendation can link to it

    def block(self):
        return f'<source id="S{self.n}" title="{self.label}">\n{self.text.strip()}\n</source>'

    def ref(self):
        return {"n": self.n, "label": self.label, "url": self.url}


def _d(v):
    return v.isoformat() if v else "—"


def _n(v):
    if v is None or v == "":
        return "—"
    try:
        return f"{float(v):g}"
    except (TypeError, ValueError):
        return str(v)


# ----------------------------------------------------------------------------- farm records
def farm_profile(farm) -> str:
    today = timezone.localdate()
    lf, ff = farm.frost_dates_for(today.year)
    beds = Bed.objects.for_farm(farm).filter(active=True)
    total_ft = sum(b.length_ft for b in beds)
    lines = [f"Farm: {farm.name}. Today is {today:%A %B %-d, %Y}.",
             f"Location: ZIP {farm.zip_code or '?'}, hardiness zone {farm.hardiness_zone or '?'}"
             + (f", lat {farm.latitude:.3f} lon {farm.longitude:.3f}" if farm.latitude and farm.longitude else "")
             + f". Time zone {farm.timezone}.",
             f"Average last spring frost {lf:%b %-d}." if lf else "Last spring frost date not set.",
             f"Average first fall frost {ff:%b %-d}." if ff else "First fall frost date not set.",
             f"{beds.count()} active beds, {total_ft:.0f} bed-feet in total, default width {farm.default_bed_width_in} in."]
    if farm.notes:
        lines.append(f"Farm notes: {farm.notes[:600]}")
    return "\n".join(lines)


def bed_list(farm) -> str:
    rows = []
    for b in Bed.objects.for_farm(farm).filter(active=True).select_related("block"):
        crops = ", ".join(sorted({p.crop.name for p in b.current_plantings().select_related("crop")}))
        rows.append(f"{b.name} | {b.block.name if b.block_id else '—'} | {b.length_ft:g} ft x {b.width_in} in"
                    f"{' | perennial' if b.perennial else ''} | now: {crops or 'empty'}")
    return "Bed | Block | Size | Current crops\n" + "\n".join(rows) if rows else "No beds recorded yet."


def _perennial_note(p, year) -> str:
    if not p.is_perennial:
        return ""
    note = f"perennial, planted {p.year}" + (f", expected through {p.last_year}" if p.last_year else "")
    dates = p.harvest_dates(year)
    if dates:
        note += ", harvest " + "; ".join(f"{a:%b %-d}–{b:%b %-d}" for a, b in dates)
    return note + " | "


def plantings_text(farm, year=None) -> str:
    year = year or timezone.localdate().year
    qs = (Planting.objects.for_farm(farm).filter(Q(year__gte=year - 1) | (Planting.in_year(year) & ~Q(status="done")))
          .exclude(status=Planting.Status.FAILED).select_related("bed", "crop", "variety").order_by("bed__name")[:150])
    rows = [f"{p.bed.name} | {p.crop.name}{' (' + p.variety.name + ')' if p.variety_id else ''} | {p.year} | "
            f"{_perennial_note(p, year)}"
            f"{p.get_status_display()} | indoors {_d(p.start_indoors_date)} sow {_d(p.sow_date)} "
            f"transplant {_d(p.transplant_date)} harvest {_d(p.first_harvest_date)} end {_d(p.end_date)}"
            for p in qs]
    return "Bed | Crop | Year | Status | Dates\n" + "\n".join(rows) if rows else "No plantings recorded."


def observations_text(farm, days=60, bed=None) -> str:
    since = timezone.localdate() - timedelta(days=days)
    qs = Observation.objects.for_farm(farm).filter(date__gte=since).select_related("bed")
    if bed:
        qs = qs.filter(bed=bed)
    rows = []
    for o in qs[:25]:
        bits = [f"{o.date} {o.bed.name}"]
        if o.pyramid_level:
            bits.append(f"pyramid {o.pyramid_level}")
        for label, v in (("vigor", o.vigor), ("pests", o.pest_pressure), ("disease", o.disease_pressure),
                         ("weeds", o.weed_pressure)):
            if v is not None:
                bits.append(f"{label} {v}")
        if o.pests_seen:
            bits.append(f"pests seen: {o.pests_seen}")
        if o.diseases_seen:
            bits.append(f"diseases seen: {o.diseases_seen}")
        if o.notes:
            bits.append(o.notes[:200].replace("\n", " "))
        rows.append(" · ".join(bits))
    return "\n".join(rows) or f"No observations in the last {days} days."


def lab_test_text(t: LabTest, interpretation=True) -> str:
    beds = ", ".join(b.name for b in t.beds.all()) or "not linked to beds"
    head = f"{t.get_type_display()} from {t.lab or 'unknown lab'}, sampled {t.sample_date}, beds: {beds}"
    if t.leaf:
        head += f", {t.leaf} leaf"
    vals = "; ".join(f"{k}: {v}" for k, v in (t.values or {}).items()) or "(no values entered)"
    out = f"{head}\nResults: {vals}"
    if interpretation and t.interpretation:
        out += f"\nNotes: {t.interpretation[:800]}"
    return out


def lab_tests_text(farm, limit=4, bed=None) -> str:
    qs = LabTest.objects.for_farm(farm).prefetch_related("beds")
    if bed:
        qs = qs.filter(beds=bed)
    return "\n\n".join(lab_test_text(t) for t in qs[:limit]) or "No lab tests recorded."


def brix_text(farm, days=60, bed=None) -> str:
    since = timezone.localdate() - timedelta(days=days)
    qs = BrixReading.objects.for_farm(farm).filter(date__gte=since).select_related("bed", "planting__crop")
    if bed:
        qs = qs.filter(bed=bed)
    rows = [f"{r.date} {r.bed.name} {r.planting.crop.name if r.planting_id else ''} {r.brix}° {r.tissue}".strip()
            for r in qs[:30]]
    return "\n".join(rows) or f"No Brix readings in the last {days} days."


def field_tests_text(farm, bed=None) -> str:
    qs = FieldTest.objects.for_farm(farm).select_related("bed")
    if bed:
        qs = qs.filter(bed=bed)
    rows = [f"{t.date} {t.bed.name}: pH {_n(t.ph)}, EC {_n(t.ec_us_cm)} µS/cm, compaction {_n(t.compaction_psi)} psi, "
            f"infiltration {_n(t.infiltration_min_per_in)} min/in, slake {_n(t.slake_score)}, worms {_n(t.worms_per_sqft)}/ft²"
            for t in qs[:12]]
    return "\n".join(rows) or "No field tests recorded."


def applications_text(farm, days=90, bed=None) -> str:
    since = timezone.localdate() - timedelta(days=days)
    qs = (Application.objects.for_farm(farm).filter(date__gte=since)
          .select_related("material", "tank_mix", "batch__recipe").prefetch_related("beds"))
    if bed:
        qs = qs.filter(beds=bed)
    rows = []
    for a in qs[:20]:
        what = (a.tank_mix.name if a.tank_mix_id else a.batch.recipe.name if a.batch_id
                else a.material.name if a.material_id else "?")
        rows.append(f"{a.date} {a.get_method_display()}: {what} {a.rate_note} on "
                    f"{', '.join(b.name for b in a.beds.all())}".strip())
    return "\n".join(rows) or f"No applications in the last {days} days."


def weather_text(farm) -> str:
    try:
        from environment.models import WeatherDaily
    except ImportError:  # pragma: no cover
        return ""
    today = timezone.localdate()
    rows = [f"{w.date} {'forecast ' if w.date >= today else ''}high {_n(round(w.tmax_f or 0))}°F low "
            f"{_n(round(w.tmin_f or 0))}°F rain {_n(w.precip_in)} in soil {_n(round(w.soil_temp_f)) if w.soil_temp_f is not None else '—'}°F"
            for w in WeatherDaily.objects.for_farm(farm).filter(date__gte=today - timedelta(days=7),
                                                                 date__lte=today + timedelta(days=7))]
    return "\n".join(rows) or "No weather data."


def trials_text(farm) -> str:
    from trials.models import Hypothesis, Recommendation, Trial
    lines = []
    for t in Trial.objects.for_farm(farm).select_related("hypothesis")[:12]:
        h = t.hypothesis
        lines.append(f"Trial \"{t.name}\" ({h.get_metric_display()} {h.get_direction_display()}; {t.start_date}"
                     f"{' to ' + str(t.end_date) if t.end_date else ', running'}): "
                     + (f"outcome {t.get_outcome_display()}. {t.outcome_note[:300]}" if t.outcome else "no outcome yet")
                     + f" — hypothesis: {h.statement}")
    for r in Recommendation.objects.for_farm(farm).exclude(feedback="")[:10]:
        lines.append(f"Past recommendation \"{r.title}\": {r.get_feedback_display()}. {r.feedback_note}")
    return "\n".join(lines) or "No trials or rated recommendations yet."


def tasks_text(farm, user, days=28) -> str:
    today = timezone.localdate()
    qs = (Task.objects.visible_to(farm, user).filter(completed=False)
          .filter(Q(due_date__lte=today + timedelta(days=days)) | Q(due_date__isnull=True)).select_related("bed"))
    rows = [f"{_d(t.due_date)} [{t.area}] {t.title}{' (bed ' + t.bed.name + ')' if t.bed_id else ''}" for t in qs[:40]]
    return "\n".join(rows) or "No open tasks."


def catalog_text(farm) -> str:
    mats = Material.objects.visible_to(farm).order_by("name")
    recipes = Recipe.objects.visible_to(farm).order_by("name")
    mixes = TankMix.objects.visible_to(farm).order_by("name")
    return ("Materials: " + "; ".join(f"{m.name} ({m.get_organic_status_display()})" for m in mats[:120])
            + "\nDIY recipes: " + "; ".join(r.name for r in recipes[:80])
            + "\nTank mixes: " + "; ".join(t.name for t in mixes[:40]))


def crops_text(farm) -> str:
    year = timezone.localdate().year
    rows = []
    for c in Crop.objects.visible_to(farm).order_by("name"):
        w = c.windows(farm, year)
        if c.is_perennial:
            life = (f"perennial, {c.life_years}-yr life" if c.life_years else "perennial") + (
                f", first harvest {c.years_to_first_harvest} yr after planting" if c.years_to_first_harvest else "")
            life += f", harvest {c.harvest_label()}" if c.harvest_label() else ""
        else:
            life = f"{c.get_life_cycle_display().lower()}, {c.days_to_maturity or '?'} days"
        rows.append(f"{c.name} ({c.get_category_display()}, {life}): "
                    + (", ".join(f"{k.replace('_', ' ')} {v:%b %-d}" for k, v in w.items()) or "no calendar"))
    vars_ = Variety.objects.visible_to(farm).select_related("crop")[:200]
    return "\n".join(rows) + ("\nVarieties: " + "; ".join(
        str(v) + (f" (harvest {v.harvest_label()})" if v.own_harvest_windows() else "")
        + (f" ({v.life_years}-yr life)" if v.life_years else "") for v in vars_) if vars_ else "")


# ----------------------------------------------------------------------------- library retrieval
def _or_query(q: str) -> str:
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z0-9'-]{2,}", q.lower()) if w not in STOP]
    return " or ".join(dict.fromkeys(words))[:500]


def claim_hits(farm, question: str, limit=5):
    """Accepted claims (Core + this farm) that match the question, best first."""
    from knowledge.models import Claim
    from knowledge.search import search_claims
    visible = Claim.objects.visible_to(farm).filter(status=Claim.Status.ACCEPTED)
    ids, seen = [], set()
    for q, mode in ((question, "semantic"), (_or_query(question), "keyword")):
        if not q.strip():
            continue
        try:
            ordered = search_claims(visible, q, mode)
        except Exception:  # noqa: BLE001 — retrieval must never break the chat
            continue
        for pk in ordered:
            if pk not in seen:
                seen.add(pk)
                ids.append(pk)
    found = Claim.objects.in_bulk(ids[:limit])
    return [found[i] for i in ids[:limit] if i in found]


def claim_text(c) -> str:
    srcs = "; ".join(f"{s.item.display_title[:80]}" + (f" ({s.locator})" if s.locator else "")
                     for s in c.sources.select_related("item")[:4])
    return (f"{c.statement}\nMechanism: {c.mechanism or 'not recorded'}\n"
            f"Confidence: {c.get_confidence_display()}" + (f" ({c.ai_confidence_note})" if c.ai_confidence_note and c.confidence == 'unrated' else "")
            + (f"\nSources: {srcs}" if srcs else ""))


def library_hits(farm, question: str, limit=LIBRARY_HITS):
    """[(item, excerpt)] from Core + this farm's library, best first."""
    from library.search import search
    visible = Item.objects.visible_to(farm)
    ids = []
    seen = set()
    for q, mode in ((question, "semantic"), (_or_query(question), "keyword")):
        if not q.strip():
            continue
        try:
            ordered, snippets, _ = search(visible, q, mode)
        except Exception:  # noqa: BLE001 — retrieval must never break the chat
            continue
        for pk in ordered:
            if pk not in seen:
                seen.add(pk)
                ids.append(pk)
    ids = ids[:limit]
    items = {i.pk: i for i in visible.filter(pk__in=ids)}
    best = _best_chunks(ids, question)
    out = []
    for pk in ids:
        it = items.get(pk)
        if it is None:
            continue
        text = best.get(pk) or "\n\n".join(p for p in (it.notes, it.content_text) if p)
        out.append((it, strip_tags(text)[:EXCERPT_CHARS]))
    return out


def _best_chunks(ids, question) -> dict:
    if not ids or not settings.SEMANTIC_SEARCH:
        return {}
    try:
        from pgvector.django import CosineDistance

        from library.embeddings import embed_query
        vec = embed_query(question)
        best = {}
        for c in (Chunk.objects.filter(item_id__in=ids).annotate(d=CosineDistance("embedding", vec))
                  .order_by("d")[:len(ids) * 4]):
            best.setdefault(c.item_id, c.text)
        return best
    except Exception:  # noqa: BLE001
        return {}


def beds_mentioned(farm, text: str):
    beds = list(Bed.objects.for_farm(farm))
    low = text.lower()
    return [b for b in beds if re.search(rf"(?<![\w-]){re.escape(b.name.lower())}(?![\w-])", low)][:4]


def bed_history(farm, bed) -> str:
    return "\n\n".join([
        f"Bed {bed.name}: {bed.length_ft:g} ft x {bed.width_in} in, block {bed.block.name if bed.block_id else '—'}"
        + (f". Notes: {bed.notes[:400]}" if bed.notes else ""),
        "Plantings:\n" + "\n".join(f"{p.year} {p.crop.name} ({p.get_status_display()})"
                                   for p in bed.plantings.select_related("crop")[:15]),
        "Observations:\n" + observations_text(farm, days=365, bed=bed),
        "Brix:\n" + brix_text(farm, days=365, bed=bed),
        "Field tests:\n" + field_tests_text(farm, bed=bed),
        "Lab tests:\n" + lab_tests_text(farm, limit=3, bed=bed),
        "Applications:\n" + applications_text(farm, days=365, bed=bed),
    ])


def chat_sources(farm, user, question: str) -> list[Source]:
    fb = farm.base_url
    sources: list[Source] = []

    def add(label, url, text, claim=None):
        sources.append(Source(len(sources) + 1, label, url, text, claim))

    for c in claim_hits(farm, question):
        add(f"Claim ({'Core' if c.farm_id is None else 'farm'}): {c.statement[:110]}", f"{fb}knowledge/?claim={c.pk}",
            claim_text(c), c.pk)
    for it, excerpt in library_hits(farm, question):
        scope = "Core Library" if it.farm_id is None else "Farm library"
        add(f"{scope}: {it.display_title[:120]}", f"{fb}library/?item={it.pk}", excerpt)
    add("Farm profile", f"{fb}settings/", farm_profile(farm))
    for b in beds_mentioned(farm, question):
        add(f"Bed {b.name} history", f"{fb}garden/beds/{b.pk}/", bed_history(farm, b))
    add("Beds", f"{fb}garden/beds/", bed_list(farm))
    add("Plantings", f"{fb}garden/plantings/", plantings_text(farm))
    add("Recent observations", f"{fb}garden/observations/", observations_text(farm))
    add("Lab tests", f"{fb}garden/lab-tests/", lab_tests_text(farm))
    add("Brix readings", f"{fb}garden/brix/", brix_text(farm))
    add("Recent applications", f"{fb}inputs/applications/", applications_text(farm))
    add("Weather (past week and forecast)", f"{fb}weather/", weather_text(farm))
    add("Trials and rated recommendations", f"{fb}trials/", trials_text(farm))
    add("Open tasks", f"{fb}reminders/", tasks_text(farm, user))
    return sources
