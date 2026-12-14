"""Load the Claude-authored starter content in seed/*.yaml into the Core Library.

Idempotent: re-running updates the Core rows by name/title (it never touches farm copies).
Every row is tagged with --batch so `manage.py delete_batch seed-2026-12` can remove it all again.
"""
from decimal import Decimal
from pathlib import Path

import yaml
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core import files, monthday
from garden.models import Crop
from inputs.formulation import element_pct
from inputs.models import Applicator, DilutionTarget, Material, Recipe, RecipeComponent, TankMix, TankMixLine
from library.capture import apply_tags
from library.models import Attachment, Item
from library.search import index_item
from planner.models import TaskTemplate

SEED_DIR = Path(settings.BASE_DIR) / "seed"
CHELATE_PDF = Path.home() / "Downloads" / "DIY_Chelated_Mineral_Recipes_Updated.pdf"
CROP_COLS = ["name", "category", "family", "start_indoors_wk", "transplant_wk", "direct_sow_wk",
             "last_sow_wk_before_fall_frost", "days_to_maturity", "rows_per_bed", "in_row_spacing_in",
             "succession_days", "frost_tolerant", "brix_poor", "brix_excellent", "life_cycle", "notes"]


def dec(v):
    return None if v is None else Decimal(str(v))


def load(name):
    path = SEED_DIR / name
    if not path.exists():
        raise CommandError(f"Missing seed file {path}")
    return yaml.safe_load(path.read_text())


class Command(BaseCommand):
    help = "Load starter Core content (library articles, materials, recipes, tank mixes, applicators, crop calendar)."

    def add_arguments(self, parser):
        parser.add_argument("--batch", default="seed-2026-12")
        parser.add_argument("--pdf", default=str(CHELATE_PDF), help="Chelate master-reference PDF to attach")
        parser.add_argument("--no-embed", action="store_true", help="Don't queue semantic-search embeddings")

    @transaction.atomic
    def handle(self, *args, batch, pdf, no_embed, **opts):
        self.batch = batch
        self.embed = not no_embed
        self.stats = {}
        self.items()
        self.materials()
        source = self.chelate_source(Path(pdf))
        self.recipes(load("chelates.yaml")["recipes"], kind=Recipe.Kind.STOCK, source=source,
                     tradition="Kempf-inspired (DIY)", default_area="crops")
        self.recipes(load("recipes.yaml")["recipes"])
        self.tank_mixes()
        self.applicators()
        self.crops()
        self.task_templates()
        for k, v in self.stats.items():
            self.stdout.write(f"  {k:<12} {v}")
        self.stdout.write(self.style.SUCCESS(f"Core seed loaded (batch '{batch}')."))

    def count(self, key, created):
        s = self.stats.setdefault(key, "0 new / 0 updated")
        new, _, rest = s.partition(" new / ")
        upd = rest.split()[0]
        new, upd = int(new) + created, int(upd) + (not created)
        self.stats[key] = f"{new} new / {upd} updated"

    # ---------- library ----------
    def save_item(self, d):
        item, created = Item.objects.update_or_create(
            farm=None, title=d["title"],
            defaults=dict(shelf=d.get("shelf", "general"), kind=d.get("kind", Item.Kind.NOTE),
                          notes=d.get("notes", "").strip(), source_url=d.get("source_url", ""),
                          title_locked=True, import_batch=self.batch, pinned=d.get("pinned", False)))
        apply_tags(item, d.get("tags") or [])
        index_item(item)
        if self.embed:
            from library.processors import queue_embed
            queue_embed(item)
        self.count("articles", created)
        return item

    def items(self):
        for name in ("library_teachers.yaml", "library_guides.yaml"):
            for d in load(name)["items"]:
                self.save_item(d)

    def chelate_source(self, pdf: Path):
        data = load("chelates.yaml")
        item = self.save_item({
            "title": data["source_item"], "shelf": "recipes", "pinned": True,
            "tags": ["chelates", "foliar", "kempf", "formulation"],
            "notes": "The five DIY citrate/glycine mineral stocks are **structured recipes** in *Inputs → Recipes* "
                     "(scaling, dilution table, cost, audit). This item keeps the original notebook reference.\n\n"
                     + data.get("common_notes", ""),
        })
        if pdf.exists() and not item.attachments.exists():
            f = files.save_path(pdf, farm=None)
            text = ""
            try:
                import pymupdf
                with pymupdf.open(files.file_path(f)) as doc:
                    text = "\n".join(page.get_text() for page in doc)
            except Exception as e:  # noqa: BLE001 — text is optional
                self.stderr.write(f"PDF text extraction failed: {e}")
            Attachment.objects.create(item=item, file=f, extracted_text=text)
            item.kind = Item.Kind.PDF
            item.content_text = text
            item.save()
            index_item(item)
        elif not pdf.exists():
            self.stdout.write(self.style.WARNING(f"  (PDF not found at {pdf}; source item created without it)"))
        return item

    # ---------- inputs ----------
    def materials(self):
        for d in load("materials.yaml")["materials"]:
            mw = dec(d.get("mw"))
            elements = {}
            if mw and d.get("atoms"):
                elements = {el: round(element_pct(el, float(mw), n), 2) for el, n in d["atoms"].items()}
            defaults = dict(role=d.get("role", "other"), formula=d.get("formula", ""), molecular_weight=mw,
                            elements=elements or d.get("elements", {}), supplies=d.get("supplies", ""),
                            typical_rates=d.get("typical_rates", ""), organic_status=d.get("organic", "check"),
                            safety_notes=d.get("safety", ""), notes=d.get("notes", ""),
                            default_unit=d.get("default_unit", "g"), import_batch=self.batch)
            if d.get("price_kg") is not None:
                defaults.update(price=dec(d["price_kg"]), price_unit="kg")
            elif d.get("price") is not None:
                defaults.update(price=dec(d["price"]), price_unit=d.get("price_unit", "kg"))
            else:
                defaults["price_unit"] = d.get("price_unit", "kg")
            _, created = Material.objects.update_or_create(farm=None, name=d["name"], defaults=defaults)
            self.count("materials", created)

    def material(self, name, role="other"):
        m = Material.objects.filter(farm=None, name=name).first()
        if not m:
            m = Material.objects.create(farm=None, name=name, role=role or "other", import_batch=self.batch)
            self.stdout.write(self.style.WARNING(f"  material '{name}' not in materials.yaml — created a stub"))
        return m

    def recipes(self, rows, kind=None, source=None, tradition="", default_area=None):
        for d in rows:
            defaults = dict(
                kind=d.get("kind", kind or Recipe.Kind.GENERAL), summary=d.get("summary", ""),
                tradition=d.get("tradition", tradition), batch_volume=dec(d.get("batch_volume", 1)),
                batch_unit=d.get("batch_unit", "gal"), target_element=d.get("target_element", ""),
                stabilization_hours=d.get("stabilization_hours", 24 if kind == Recipe.Kind.STOCK else 0),
                ferment_days=d.get("ferment_days", 0), shelf_life_days=d.get("shelf_life_days"),
                steps=(d.get("steps") or "").strip(), uses=(d.get("uses") or "").strip(),
                safety_notes=(d.get("safety") or "").strip(), notes=(d.get("notes") or "").strip(),
                stated=d.get("stated", {}), default_area=d.get("default_area", default_area or "crops"),
                source_item=source, import_batch=self.batch)
            recipe, created = Recipe.objects.update_or_create(farm=None, name=d["name"], defaults=defaults)
            recipe.components.all().delete()
            for i, row in enumerate(d.get("components") or []):
                mat, amount, unit, role, *rest = row
                RecipeComponent.objects.create(recipe=recipe, material=self.material(mat, role), amount=dec(amount),
                                               unit=unit, role=role or "", note=(rest[0] if rest else "") or "",
                                               order=i)
            recipe.targets.all().delete()
            for label, ppm, recommended in d.get("targets") or []:
                DilutionTarget.objects.create(recipe=recipe, label=label, ppm=dec(ppm), recommended=recommended)
            self.count("recipes", created)

    def tank_mixes(self):
        for d in load("tankmixes.yaml")["tank_mixes"]:
            tm, created = TankMix.objects.update_or_create(
                farm=None, name=d["name"],
                defaults=dict(purpose=d.get("purpose", ""), method=d.get("method", "foliar"),
                              tank_volume=dec(d.get("tank_volume", 1)), tank_unit=d.get("tank_unit", "gal"),
                              mixing_notes=(d.get("mixing_notes") or "").strip(), import_batch=self.batch))
            tm.lines.all().delete()
            for i, ln in enumerate(d["lines"]):
                line = TankMixLine(tank_mix=tm, order=i, note=ln.get("note", ""))
                if "recipe" in ln:
                    line.recipe = Recipe.objects.get(farm=None, name=ln["recipe"])
                    line.target_ppm = dec(ln["ppm"])
                else:
                    line.material = self.material(ln["material"])
                    line.rate_per_gal = dec(ln.get("rate_per_gal"))
                    line.rate_percent = dec(ln.get("percent"))
                    line.rate_per_acre = dec(ln.get("rate_per_acre"))
                    line.rate_unit = ln.get("rate_unit", "qt")
                line.save()
            self.count("tank mixes", created)

    def applicators(self):
        for d in load("applicators.yaml")["applicators"]:
            _, created = Applicator.objects.update_or_create(
                farm=None, name=d["name"],
                defaults=dict(kind=d.get("kind", "backpack"), tank_gal=dec(d["tank_gal"]),
                              gal_per_100ft=dec(d["gal_per_100ft"]), agitation=bool(d.get("agitation", False)),
                              notes=(d.get("notes") or "").strip(), import_batch=self.batch))
            self.count("applicators", created)

    # ---------- garden ----------
    def crops(self):
        data = load("crops.yaml")
        perennials = data.get("perennials") or {}
        for row in data["crops"]:
            d = dict(zip(CROP_COLS, row))
            name = d.pop("name")
            for k in ("in_row_spacing_in", "brix_poor", "brix_excellent"):
                d[k] = dec(d[k])
            d["notes"] = d["notes"] or ""
            d["import_batch"] = self.batch
            p = perennials.get(name) or {}
            if p and d["life_cycle"] != Crop.LifeCycle.PERENNIAL:
                raise CommandError(f"crops.yaml: '{name}' has perennial details but is not marked perennial")
            d["life_years"] = p.get("life_years")
            d["years_to_first_harvest"] = p.get("years_to_first_harvest")
            for prefix, key in (("harvest", "harvest"), ("harvest2", "harvest2")):
                start, end = (p.get(key) or [None, None])
                d[f"{prefix}_start"], d[f"{prefix}_end"] = monthday.parse(start), monthday.parse(end)
            _, created = Crop.objects.update_or_create(farm=None, name=name, defaults=d)
            self.count("crops", created)
        unknown = set(perennials) - {row[0] for row in data["crops"]}
        if unknown:
            raise CommandError(f"crops.yaml perennials: no such crop {sorted(unknown)}")

    # ---------- planner ----------
    def task_templates(self):
        cols = {f.name for f in TaskTemplate._meta.fields}
        for i, d in enumerate(load("task_templates.yaml")["templates"]):
            d = dict(d)
            title = d.pop("title")
            unknown = set(d) - cols
            if unknown:
                raise CommandError(f"task_templates.yaml '{title}': unknown keys {sorted(unknown)}")
            d.setdefault("notes", "")
            d["notes"] = (d["notes"] or "").strip()
            d.update(sort=i, import_batch=self.batch)
            _, created = TaskTemplate.objects.update_or_create(farm=None, title=title, defaults=d)
            self.count("templates", created)
