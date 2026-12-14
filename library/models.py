"""Core Library (farm=NULL, curated) + each farm's own library, organised on agronomy shelves."""
from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVectorField
from django.db import models
from pgvector.django import VectorField

from core.models import CoreOrFarm, StoredFile


class Shelf(models.TextChoices):
    SOIL = "soil", "Soil"
    CROPS = "crops", "Crops"
    WATER = "water", "Water & Climate"
    PEST = "pest", "Pest & Weed"
    SUSTAIN = "sustain", "Sustainability"
    INPUTS = "inputs", "Materials & Inputs"
    RECIPES = "recipes", "DIY Recipes"
    TEACHERS = "teachers", "Teachers & Sources"
    GENERAL = "general", "Unsorted"


SHELF_ICONS = {"soil": "🪱", "crops": "🌱", "water": "💧", "pest": "🐞", "sustain": "♻️", "inputs": "🧪",
               "recipes": "🫙", "teachers": "🎓", "general": "📥"}


class Tag(models.Model):
    name = models.CharField(max_length=60, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @staticmethod
    def normalize(name: str) -> str:
        return " ".join((name or "").strip().lstrip("#").lower().split())[:60]


class Item(CoreOrFarm):
    class Kind(models.TextChoices):
        NOTE = "note", "Note"
        TEXT = "text", "Clipping"
        URL = "url", "Link"
        WEBPAGE = "webpage", "Web page"
        PDF = "pdf", "PDF"
        IMAGE = "image", "Image"
        FILE = "file", "File"

    class Processing(models.TextChoices):
        DONE = "done"
        PENDING = "pending"
        ERROR = "error"

    shelf = models.CharField(max_length=10, choices=Shelf.choices, default=Shelf.GENERAL, db_index=True)
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.NOTE)
    title = models.CharField(max_length=500, blank=True)
    title_locked = models.BooleanField(default=False)
    notes = models.TextField(blank=True, help_text="Markdown")
    content_text = models.TextField(blank=True, help_text="Extracted/pasted text (searchable)")
    source_url = models.URLField(max_length=2000, blank=True)
    site_name = models.CharField(max_length=200, blank=True)
    authors = models.TextField(blank=True)
    year = models.CharField(max_length=10, blank=True)
    tags = models.ManyToManyField(Tag, blank=True, related_name="items")
    pinned = models.BooleanField(default=False)
    processing = models.CharField(max_length=10, choices=Processing.choices, default=Processing.DONE)
    processing_error = models.TextField(blank=True)
    copied_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="copies")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    source_ref = models.CharField(max_length=120, blank=True, db_index=True, editable=False,
                                  help_text="Where an imported item came from, e.g. hr:soil-health:42")
    search_vector = SearchVectorField(null=True, editable=False)

    class Meta:
        ordering = ["-pinned", "-updated"]
        indexes = [GinIndex(fields=["search_vector"])]

    def __str__(self):
        return self.display_title

    @property
    def display_title(self):
        if self.title:
            return self.title
        if self.source_url:
            return self.source_url
        text = (self.content_text or self.notes or "").strip()
        return (text[:80] + "…") if len(text) > 80 else (text or "(untitled)")

    @property
    def icon(self):
        return {"note": "📝", "text": "✂️", "url": "🔗", "webpage": "🌐", "pdf": "📄", "image": "🖼️",
                "file": "📎"}.get(self.kind, "📝")

    @property
    def first_image(self):
        for a in self.attachments.all():
            if a.file.is_image:
                return a.file
        return None


class Attachment(models.Model):
    class Role(models.TextChoices):
        ORIGINAL = "original"
        ARCHIVE = "archive"

    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="attachments")
    file = models.ForeignKey(StoredFile, on_delete=models.CASCADE, related_name="+")
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.ORIGINAL)
    extracted_text = models.TextField(blank=True)

    class Meta:
        ordering = ["id"]


class Chunk(models.Model):
    """Embedding of a piece of an item's text (semantic search, and later the Agronomist's retrieval)."""
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="chunks")
    position = models.PositiveIntegerField()
    text = models.TextField()
    embedding = VectorField(dimensions=384)

    class Meta:
        ordering = ["item", "position"]


class Suggestion(models.Model):
    """A farm proposes a new Core item, or a change to one. A curator approves or rejects it.

    The proposal is one of: a library item, a recipe, or a tank mix (exactly one of item / recipe / tank_mix)."""
    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for review"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    farm = models.ForeignKey("accounts.Farm", on_delete=models.CASCADE, related_name="+")
    proposed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    item = models.ForeignKey(Item, null=True, blank=True, on_delete=models.CASCADE, related_name="suggestions",
                             help_text="The farm's library item that holds the proposed content.")
    recipe = models.ForeignKey("inputs.Recipe", null=True, blank=True, on_delete=models.CASCADE,
                               related_name="suggestions", help_text="A farm recipe proposed for Core.")
    tank_mix = models.ForeignKey("inputs.TankMix", null=True, blank=True, on_delete=models.CASCADE,
                                 related_name="suggestions", help_text="A farm tank mix proposed for Core.")
    as_change = models.BooleanField(default=False, help_text="Recipes/tank mixes: update the Core original "
                                                             "it was copied from, instead of adding a new one.")
    target = models.ForeignKey(Item, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                               help_text="The Core item to change (blank = propose as a new Core item).")
    message = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")
    review_note = models.TextField(blank=True)
    created = models.DateTimeField(auto_now_add=True)
    reviewed = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]

    @property
    def subject(self):
        return self.item or self.recipe or self.tank_mix

    @property
    def kind_label(self):
        return "Recipe" if self.recipe_id else "Tank mix" if self.tank_mix_id else "Library item"

    @property
    def core_target(self):
        """The Core row this would change (None = add as new)."""
        if self.item_id:
            return self.target
        if self.as_change:
            src = getattr(self.subject, "copied_from", None)
            return src if src is not None and src.farm_id is None else None
        return None
