"""Knowledge layer: atomic, sourced claims about plant physiology, soil and practice.

A Claim is one testable statement ("Boron is needed to move calcium into developing fruit") with the mechanism
behind it, a confidence, and the library items that support it. Core claims (farm=NULL) are written by curators
and visible to every farm; a farm keeps its own claims privately. Claims extracted by Claude start as drafts
and only count (search, the agronomist's context) once a person accepts them.
"""
from django.conf import settings
from django.db import models
from pgvector.django import VectorField

from core.models import CoreOrFarm, FarmScoped


class Topic(models.TextChoices):
    PHOTOSYNTHESIS = "photosynth", "Photosynthesis & energy"
    NUTRIENT_UPTAKE = "uptake", "Nutrient uptake & transport"
    PROTEINS = "proteins", "Proteins, lipids & plant health pyramid"
    SECONDARY = "secondary", "Secondary metabolites & defence"
    ROOT_EXUDATES = "exudates", "Roots & exudates"
    SOIL_BIOLOGY = "biology", "Soil biology & food web"
    SOIL_CHEMISTRY = "chemistry", "Soil chemistry & minerals"
    SOIL_STRUCTURE = "structure", "Soil structure, water & organic matter"
    PEST_DISEASE = "pestdis", "Pests & disease"
    INPUTS = "inputs", "Inputs, ferments & foliars"
    PRACTICE = "practice", "Cover crops, tillage & practice"
    OTHER = "other", "Other"


class Confidence(models.TextChoices):
    UNRATED = "unrated", "Not rated"
    ESTABLISHED = "established", "Established (replicated research)"
    PLAUSIBLE = "plausible", "Plausible (mechanism fits, limited evidence)"
    PRACTITIONER = "practitioner", "Practitioner experience"
    CONTESTED = "contested", "Contested"


class Claim(CoreOrFarm):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft (needs review)"
        ACCEPTED = "accepted", "Accepted"

    statement = models.TextField(help_text="One testable statement, in plain words")
    mechanism = models.TextField(blank=True, help_text="Why it is thought to be true (the physiology)")
    topic = models.CharField(max_length=12, choices=Topic.choices, default=Topic.OTHER, db_index=True)
    crop = models.ForeignKey("garden.Crop", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                             help_text="Leave blank when it applies to plants in general")
    confidence = models.CharField(max_length=14, choices=Confidence.choices, default=Confidence.UNRATED,
                                  help_text="Set by a person; this is the authoritative rating")
    ai_confidence = models.CharField(max_length=14, choices=Confidence.choices, blank=True,
                                     help_text="Claude's suggestion, shown until a person accepts or overrides it")
    ai_confidence_note = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACCEPTED, db_index=True)
    copied_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="copies")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    embedding = VectorField(dimensions=384, null=True, blank=True, editable=False)

    class Meta:
        ordering = ["topic", "-updated"]

    def __str__(self):
        return self.statement[:80]

    @property
    def ai_suggestion_open(self) -> bool:
        """Claude suggested a rating that differs from the person's rating."""
        return bool(self.ai_confidence) and self.ai_confidence != self.confidence


class ClaimSource(models.Model):
    """A library item that supports a claim, optionally with the exact passage."""
    claim = models.ForeignKey(Claim, on_delete=models.CASCADE, related_name="sources")
    item = models.ForeignKey("library.Item", on_delete=models.CASCADE, related_name="claim_sources")
    quote = models.TextField(blank=True)
    locator = models.CharField(max_length=100, blank=True, help_text="Page, timestamp or section")
    quote_verified = models.BooleanField(default=False, help_text="The quote was found word-for-word in the item's text")

    class Meta:
        ordering = ["id"]
        constraints = [models.UniqueConstraint(fields=["claim", "item", "quote"], name="uniq_claim_item_quote")]


class ClaimLink(models.Model):
    class Relation(models.TextChoices):
        SUPPORTS = "supports", "supports"
        CONTRADICTS = "contradicts", "contradicts"
        CAUSES = "causes", "leads to"
        REQUIRES = "requires", "requires"
        RELATED = "related", "is related to"

    from_claim = models.ForeignKey(Claim, on_delete=models.CASCADE, related_name="links_out")
    to_claim = models.ForeignKey(Claim, on_delete=models.CASCADE, related_name="links_in")
    relation = models.CharField(max_length=12, choices=Relation.choices, default=Relation.RELATED)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["from_claim", "to_claim", "relation"], name="uniq_claim_link")]


class ExtractionRun(FarmScoped):
    """One 'extract claims' request on a library item. `farm` is the farm whose Anthropic key pays for it."""
    item = models.ForeignKey("library.Item", on_delete=models.CASCADE, related_name="extractions")
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="+")
    status = models.CharField(max_length=10, default="pending")  # agronomist.models.RunStatus values
    error = models.TextField(blank=True)
    claims_found = models.PositiveSmallIntegerField(default=0)
    truncated = models.BooleanField(default=False, help_text="The item was longer than what was sent to Claude")

    class Meta:
        ordering = ["-created"]
