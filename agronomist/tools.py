"""Tools the agronomist can use inside a chat: look things up (read-only, results become numbered sources it can
cite) and draft records for the user to confirm (nothing is saved until a person presses Save)."""
import json
from datetime import date, time
from decimal import Decimal, InvalidOperation

from django.utils import timezone

from garden.models import Bed, BrixReading, Harvest, Observation, Planting
from knowledge.models import Claim
from trials.models import Direction, Hypothesis, Metric, Recommendation

from . import context
from .models import ChatMessage, LogDraft

DATE = {"type": "string", "description": "YYYY-MM-DD; leave out for today"}
BED = {"type": "string", "description": "Bed name exactly as in the farm's bed list, e.g. A-01"}


def _tool(name, description, props, required):
    return {"name": name, "description": description,
            "input_schema": {"type": "object", "properties": props, "required": required}}


TOOLS = [
    _tool("search_library", "Search the Core and farm library for passages about a topic. Use when the numbered "
          "sources don't cover the question.", {"query": {"type": "string"}}, ["query"]),
    _tool("search_claims", "Search accepted, sourced claims about plant physiology and soil, with mechanism and "
          "confidence.", {"query": {"type": "string"}}, ["query"]),
    _tool("get_bed_history", "Plantings, observations, Brix, field tests, lab tests and applications for one bed "
          "over the last year.", {"bed": BED}, ["bed"]),
    _tool("get_lab_tests", "Recent lab, sap and tissue test results for the farm, or for one bed.",
          {"bed": {"type": "string", "description": "optional bed name"}}, []),
    _tool("log_brix", "DRAFT a Brix reading for the user to confirm. Use when they report a refractometer reading.",
          {"bed": BED, "brix": {"type": "number"}, "tissue": {"type": "string", "description": "e.g. new leaf, fruit"},
           "date": DATE, "time": {"type": "string", "description": "HH:MM, 24-hour (optional)"},
           "notes": {"type": "string"}}, ["bed", "brix"]),
    _tool("log_observation", "DRAFT a field observation for the user to confirm. Scores are whole numbers: "
          "vigor 1 (poor) to 5 (excellent); pest, disease and weed pressure 0 (none) to 5 (severe). Only fill in "
          "what the user said.",
          {"bed": BED, "date": DATE, "vigor": {"type": "integer"}, "pest_pressure": {"type": "integer"},
           "disease_pressure": {"type": "integer"}, "weed_pressure": {"type": "integer"},
           "pests_seen": {"type": "string"}, "diseases_seen": {"type": "string"}, "notes": {"type": "string"}},
          ["bed"]),
    _tool("log_harvest", "DRAFT a harvest record for the user to confirm.",
          {"bed": BED, "quantity": {"type": "number"}, "unit": {"type": "string", "enum": [u for u, _ in Harvest.Unit.choices]},
           "date": DATE, "notes": {"type": "string"}}, ["bed", "quantity"]),
    _tool("create_hypothesis", "DRAFT a testable hypothesis for the user to confirm, when they want to try something "
          "on their beds. Cite the [S#] numbers of the claims or records that inspired it.",
          {"statement": {"type": "string", "description": "If we do X, then Y happens"},
           "practice": {"type": "string", "description": "exactly what to do: input, rate, timing"},
           "metric": {"type": "string", "enum": [m for m, _ in Metric.choices]},
           "direction": {"type": "string", "enum": ["up", "down"]},
           "source_numbers": {"type": "array", "items": {"type": "integer"}}},
          ["statement", "metric", "direction"]),
    _tool("make_recommendation", "DRAFT a recommendation the user can keep and later rate. Use it when you advise "
          "doing something. source_numbers lists the [S#] numbers it rests on (claims and the farm's records): at "
          "least one is required.",
          {"title": {"type": "string"}, "body": {"type": "string", "description": "what to do and why, Markdown"},
           "bed": {"type": "string", "description": "optional bed name"},
           "source_numbers": {"type": "array", "items": {"type": "integer"}}}, ["title", "source_numbers"]),
]


class ToolBox:
    """Runs tool calls for one chat answer. New lookups are appended to `sources`, so [S#] citations work."""
    def __init__(self, farm, user, message: ChatMessage, sources: list):
        self.farm, self.user, self.message, self.sources = farm, user, message, sources
        self.beds = {b.name.lower(): b for b in Bed.objects.for_farm(farm)}

    def __call__(self, name: str, args: dict) -> str:
        fn = getattr(self, f"t_{name}", None)
        if fn is None:
            return f"Unknown tool {name}."
        try:
            return fn(**args)
        except TypeError:
            return "Those arguments were not valid."
        except ValueError as exc:
            return str(exc)

    # ---- helpers
    def _bed(self, name) -> Bed:
        bed = self.beds.get(str(name or "").strip().lower())
        if bed is None:
            names = ", ".join(b.name for b in list(self.beds.values())[:60]) or "none yet"
            raise ValueError(f"No bed named {name!r}. Ask which bed they mean. Beds: {names}.")
        return bed

    def _source(self, label, url, text, claim=None) -> str:
        s = context.Source(len(self.sources) + 1, label, url, text, claim)
        self.sources.append(s)
        return s.block()

    @staticmethod
    def _date(s) -> date:
        if not s:
            return timezone.localdate()
        try:
            d = date.fromisoformat(str(s)[:10])
        except ValueError:
            raise ValueError(f"{s!r} is not a date; use YYYY-MM-DD.")
        if d > timezone.localdate():
            raise ValueError("Records can't be dated in the future.")
        return d

    @staticmethod
    def _int(v, lo, hi, field):
        if v is None or v == "":
            return None
        try:
            n = int(v)
        except (TypeError, ValueError):
            raise ValueError(f"{field} must be a whole number {lo}-{hi}.")
        if not lo <= n <= hi:
            raise ValueError(f"{field} must be {lo}-{hi}.")
        return n

    def _stage(self, kind, bed, data, summary) -> str:
        LogDraft.objects.create(farm=self.farm, message=self.message, kind=kind, bed=bed, data=data, summary=summary[:300])
        return (f"Drafted: {summary}. It is NOT saved: the person must press Save under your answer. "
                "Say it is ready for them to confirm, never that it is saved.")

    # ---- read tools
    def t_search_library(self, query):
        hits = context.library_hits(self.farm, str(query), limit=4)
        if not hits:
            return "Nothing found in the library."
        fb = self.farm.base_url
        return "\n\n".join(self._source(f"{'Core Library' if it.farm_id is None else 'Farm library'}: "
                                        f"{it.display_title[:120]}", f"{fb}library/?item={it.pk}", ex)
                           for it, ex in hits)

    def t_search_claims(self, query):
        found = context.claim_hits(self.farm, str(query), limit=5)
        if not found:
            return "No matching claims."
        fb = self.farm.base_url
        return "\n\n".join(self._source(f"Claim ({'Core' if c.farm_id is None else 'farm'}): {c.statement[:110]}",
                                        f"{fb}knowledge/?claim={c.pk}", context.claim_text(c), c.pk) for c in found)

    def t_get_bed_history(self, bed):
        b = self._bed(bed)
        return self._source(f"Bed {b.name} history", f"{self.farm.base_url}garden/beds/{b.pk}/",
                            context.bed_history(self.farm, b))

    def t_get_lab_tests(self, bed=None):
        b = self._bed(bed) if bed else None
        return self._source("Lab tests" + (f" for {b.name}" if b else ""), f"{self.farm.base_url}garden/lab-tests/",
                            context.lab_tests_text(self.farm, limit=6, bed=b))

    # ---- hypotheses and recommendations
    def t_create_hypothesis(self, statement, metric, direction, practice="", source_numbers=None):
        if not str(statement).strip():
            raise ValueError("Give the hypothesis as: if we do X, then Y happens.")
        if metric not in Metric.values or direction not in Direction.values:
            raise ValueError("metric or direction is not one of the allowed values.")
        reasons, claims = _reasons(self, source_numbers)
        data = {"statement": str(statement).strip()[:300], "practice": str(practice)[:2000], "metric": metric,
                "direction": direction, "claims": claims, "reasons": reasons}
        return self._stage("hypothesis", None, data, f"Hypothesis: {data['statement']}")

    def t_make_recommendation(self, title, source_numbers, body="", bed=None):
        reasons, claims = _reasons(self, source_numbers)
        if not reasons:
            raise ValueError("A recommendation must cite at least one source: pass the [S#] numbers it rests on.")
        if not str(title).strip():
            raise ValueError("Give the recommendation a title.")
        b = self._bed(bed) if bed else None
        data = {"title": str(title).strip()[:200], "body": str(body)[:4000], "claims": claims, "reasons": reasons}
        return self._stage("recommendation", b, data, f"Recommendation: {data['title']}"
                           + (f" ({b.name})" if b else ""))

    # ---- drafting tools
    def t_log_brix(self, bed, brix, tissue="", date=None, time=None, notes=""):
        b = self._bed(bed)
        try:
            val = Decimal(str(brix))
        except InvalidOperation:
            raise ValueError("brix must be a number.")
        if not Decimal("0") < val <= Decimal("40"):
            raise ValueError("A Brix reading is between 0 and 40.")
        d = self._date(date)
        data = {"brix": str(val.quantize(Decimal("0.1"))), "date": d.isoformat(), "tissue": str(tissue)[:60],
                "notes": str(notes)[:300], "time": str(time or "")[:5]}
        return self._stage("brix", b, data, f"Brix {data['brix']}° on {b.name}"
                           + (f" ({data['tissue']})" if data["tissue"] else "") + f", {d:%b %-d}")

    def t_log_observation(self, bed, date=None, vigor=None, pest_pressure=None, disease_pressure=None,
                          weed_pressure=None, pests_seen="", diseases_seen="", notes=""):
        b = self._bed(bed)
        d = self._date(date)
        data = {"date": d.isoformat(), "vigor": self._int(vigor, 1, 5, "vigor"),
                "pest_pressure": self._int(pest_pressure, 0, 5, "pest_pressure"),
                "disease_pressure": self._int(disease_pressure, 0, 5, "disease_pressure"),
                "weed_pressure": self._int(weed_pressure, 0, 5, "weed_pressure"),
                "pests_seen": str(pests_seen)[:200], "diseases_seen": str(diseases_seen)[:200],
                "notes": str(notes)[:2000]}
        bits = [f"{k.replace('_', ' ')} {v}" for k, v in data.items()
                if k in ("vigor", "pest_pressure", "disease_pressure", "weed_pressure") and v is not None]
        bits += [data[k] for k in ("pests_seen", "diseases_seen") if data[k]]
        return self._stage("observation", b, data, f"Observation on {b.name}, {d:%b %-d}: "
                           + ("; ".join(bits) or data["notes"][:80] or "notes only"))

    def t_log_harvest(self, bed, quantity, unit="lb", date=None, notes=""):
        b = self._bed(bed)
        try:
            qty = Decimal(str(quantity))
        except InvalidOperation:
            raise ValueError("quantity must be a number.")
        if not Decimal("0") < qty < Decimal("1000000"):
            raise ValueError("quantity is out of range.")
        if unit not in Harvest.Unit.values:
            raise ValueError(f"unit must be one of {', '.join(Harvest.Unit.values)}.")
        d = self._date(date)
        data = {"quantity": str(qty.quantize(Decimal("0.01"))), "unit": unit, "date": d.isoformat(),
                "notes": str(notes)[:300]}
        return self._stage("harvest", b, data, f"Harvest {qty:g} {unit} from {b.name}, {d:%b %-d}")


def _reasons(box, numbers):
    """Resolve [S#] numbers Claude cited into reasons (label + link) and claim ids."""
    out, claims = [], []
    for n in numbers or []:
        try:
            s = box.sources[int(n) - 1]
        except (ValueError, TypeError, IndexError):
            continue
        if int(n) < 1:
            continue
        out.append({"label": s.label, "url": s.url})
        if s.claim:
            claims.append(s.claim)
    return out, claims


def _planting_for(farm, bed, d):
    """The bed's one planting for that year, when there is exactly one (otherwise leave it unlinked)."""
    found = list(Planting.objects.for_farm(farm).filter(bed=bed, year=d.year)[:2])
    return found[0] if len(found) == 1 else None


def save_draft(draft: LogDraft, user) -> str:
    """Create the real record from a confirmed draft. Returns its page URL."""
    farm, bed, d = draft.farm, draft.bed, draft.data
    base = farm.base_url
    if draft.kind == LogDraft.Kind.HYPOTHESIS:
        h = Hypothesis.objects.create(farm=farm, statement=d["statement"], practice=d.get("practice", ""),
                                      metric=d["metric"], direction=d["direction"], created_by=user)
        h.claims.set(Claim.objects.visible_to(farm).filter(pk__in=d.get("claims", []), status="accepted"))
        return h.url()
    if draft.kind == LogDraft.Kind.RECOMMENDATION:
        r = Recommendation.objects.create(farm=farm, title=d["title"], body=d.get("body", ""), bed=bed, ai=True,
                                          reasons=d.get("reasons", []), created_by=user)
        r.claims.set(Claim.objects.visible_to(farm).filter(pk__in=d.get("claims", []), status="accepted"))
        return f"{base}trials/recs/"
    day = date.fromisoformat(d["date"])
    planting = _planting_for(farm, bed, day)
    if draft.kind == LogDraft.Kind.BRIX:
        t = None
        if d.get("time"):
            try:
                t = time.fromisoformat(d["time"])
            except ValueError:
                t = None
        BrixReading.objects.create(farm=farm, bed=bed, planting=planting, date=day, time=t, brix=Decimal(d["brix"]),
                                   tissue=d.get("tissue", ""), notes=d.get("notes", ""))
        return f"{base}garden/beds/{bed.pk}/"
    if draft.kind == LogDraft.Kind.OBSERVATION:
        Observation.objects.create(
            farm=farm, bed=bed, planting=planting, date=day, observer=user, vigor=d.get("vigor"),
            pest_pressure=d.get("pest_pressure"), disease_pressure=d.get("disease_pressure"),
            weed_pressure=d.get("weed_pressure"), pests_seen=d.get("pests_seen", ""),
            diseases_seen=d.get("diseases_seen", ""), notes=d.get("notes", ""))
        return f"{base}garden/beds/{bed.pk}/"
    Harvest.objects.create(farm=farm, bed=bed, planting=planting, date=day, quantity=Decimal(d["quantity"]),
                           unit=d["unit"], notes=d.get("notes", ""))
    return f"{base}garden/beds/{bed.pk}/"
