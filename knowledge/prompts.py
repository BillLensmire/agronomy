"""System prompt and output schema for claim extraction. The prompt never changes between calls (prompt cache)."""
from typing import Literal

from pydantic import BaseModel, Field

TOPICS = Literal["photosynth", "uptake", "proteins", "secondary", "exudates", "biology", "chemistry",
                 "structure", "pestdis", "inputs", "practice", "other"]
CONFIDENCE = Literal["established", "plausible", "practitioner", "contested"]

EXTRACT = """\
You read one document from a regenerative-agriculture library (a paper, talk transcript, article, book chapter \
or notes) and pull out its atomic claims about plant physiology, soil biology and chemistry, and growing practice.

A claim is ONE statement that could be tested or checked, written in plain words a market gardener understands. \
Not a summary, not a list, not advice with several parts.
- statement: one sentence, self-contained (name the crop, nutrient or organism; never "it" or "this").
- mechanism: one or two sentences on why it is thought to be true (the physiology), only if the document gives \
or clearly implies it; otherwise leave empty. Never add mechanisms the document does not support.
- quote: the supporting passage copied WORD FOR WORD from the document, 1-3 sentences, no paraphrase and no \
ellipses. If you cannot copy an exact passage, leave quote empty rather than inventing one.
- topic: the best single area.
- crop: the crop's common name when the claim is specific to one crop, otherwise empty.
- confidence: rate the evidence as the DOCUMENT presents it, not as you believe it.
  established = replicated, peer-reviewed or well-documented science;
  plausible = a sound mechanism but limited or single-study evidence;
  practitioner = grower or teacher experience without controlled evidence;
  contested = the document itself notes disagreement, or the claim conflicts with mainstream findings.
  confidence_note: one short sentence saying why (for example "peer-reviewed field trial" or "teacher's \
observation, no data given").
- Skip marketing, anecdotes without a lesson, biography, and anything not about growing or soil.
- Return at most 15 claims, the most useful and best supported first. If there are none, return an empty list.
- Never invent numbers, studies or authors."""


class ClaimOut(BaseModel):
    statement: str
    mechanism: str = ""
    quote: str = ""
    topic: TOPICS = "other"
    crop: str = ""
    confidence: CONFIDENCE = "practitioner"
    confidence_note: str = ""


class ExtractionOut(BaseModel):
    claims: list[ClaimOut] = Field(default_factory=list)
