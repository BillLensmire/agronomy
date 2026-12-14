"""Materials, suppliers, DIY recipes (incl. formulated mineral stocks), batches, tank mixes, purchases,
inventory and the application log with cost per application."""
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone

from core.models import CoreOrFarm, FarmScoped, StoredFile
from planner.recurrence import REPEAT_CHOICES

from . import formulation as fm
from . import reorder, units
from .units import UNIT_CHOICES

D0 = Decimal("0")
SQFT_PER_ACRE = 43560


class Supplier(CoreOrFarm):
    name = models.CharField(max_length=120)
    website = models.URLField(blank=True)
    phone = models.CharField(max_length=40, blank=True)
    email = models.EmailField(blank=True)
    account_no = models.CharField("Account no.", max_length=60, blank=True, help_text="Your account number with them")
    location = models.CharField(max_length=120, blank=True, help_text="Town/state, or 'online'")
    notes = models.TextField(blank=True)
    copied_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="copies")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Material(CoreOrFarm):
    class Role(models.TextChoices):
        MINERAL = "mineral", "Mineral / salt"
        LIGAND = "ligand", "Chelating agent (amino acid)"
        ACIDIFIER = "acidifier", "Acidifier / organic acid"
        CARBON = "carbon", "Carbon buffer (humic/fulvic/molasses)"
        BIOLOGICAL = "biological", "Biological / inoculant"
        AMENDMENT = "amendment", "Soil amendment"
        FERTILITY = "fertility", "Organic fertility (fish, kelp, meals)"
        FERMENT = "ferment", "Ferment ingredient"
        OTHER = "other", "Other"

    class Organic(models.TextChoices):
        ALLOWED = "allowed", "Allowed (natural / OMRI-type)"
        RESTRICTED = "restricted", "Allowed with documented need (e.g. synthetic micronutrients)"
        CHECK = "check", "Check product label / certifier"
        AVOID = "avoid", "Not allowed / avoid"

    name = models.CharField(max_length=150)
    role = models.CharField(max_length=12, choices=Role.choices, default=Role.OTHER)
    formula = models.CharField(max_length=80, blank=True, help_text="e.g. CuSO₄·5H₂O")
    molecular_weight = models.DecimalField(max_digits=9, decimal_places=3, null=True, blank=True)
    elements = models.JSONField(default=dict, blank=True,
                                help_text='Percent by weight, e.g. {"Cu": 25.45, "S": 12.84}')
    purity = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("100"))
    supplies = models.CharField(max_length=200, blank=True, help_text="Plain words: what it supplies / does")
    typical_rates = models.TextField(blank=True, help_text="Soil and foliar rates (Markdown)")
    organic_status = models.CharField(max_length=10, choices=Organic.choices, default=Organic.CHECK)
    safety_notes = models.TextField(blank=True, help_text="Hazards and PPE")
    default_unit = models.CharField(max_length=6, choices=UNIT_CHOICES, default="g")
    price = models.DecimalField(max_digits=10, decimal_places=4, null=True, blank=True,
                                help_text="Reference price per price unit (latest purchase overrides)")
    price_unit = models.CharField(max_length=6, choices=UNIT_CHOICES, default="kg")
    suppliers = models.ManyToManyField(Supplier, blank=True, related_name="materials")
    notes = models.TextField(blank=True)
    copied_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="copies")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def has_sulfate(self):
        return "SO" in self.formula or "sulfate" in self.name.lower()

    @property
    def has_phosphate(self):
        return "PO" in self.formula or "phosph" in self.name.lower()

    def price_per_base(self, farm=None) -> Decimal | None:
        """Price per gram / mL / each. A farm's latest purchase of this material wins."""
        if farm is not None:
            line = (PurchaseLine.objects.filter(purchase__farm=farm, material=self,
                                                purchase__status=Purchase.Status.RECEIVED)
                    .order_by("-purchase__date", "-pk").first())
            if line and line.quantity:
                return line.total_cost / units.to_base(line.quantity, line.unit)
        if self.price is None:
            return None
        return self.price / units.to_base(1, self.price_unit)

    def price_per_kg(self, farm=None) -> float | None:
        p = self.price_per_base(farm)
        return float(p * 1000) if p is not None else None


class Recipe(CoreOrFarm):
    class Kind(models.TextChoices):
        STOCK = "stock", "Formulated mineral stock (chelate)"
        FERMENT = "ferment", "Ferment (KNF / JADAM / fish)"
        TEA = "tea", "Compost tea / extract"
        GENERAL = "general", "General recipe"

    name = models.CharField(max_length=150)
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.GENERAL)
    summary = models.CharField(max_length=300, blank=True)
    tradition = models.CharField(max_length=60, blank=True, help_text="e.g. Kempf-inspired, KNF, JADAM, Ingham")
    batch_volume = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("1"))
    batch_unit = models.CharField(max_length=6, choices=UNIT_CHOICES, default="gal")
    target_element = models.CharField(max_length=3, blank=True, help_text="Stocks: element symbol, e.g. Cu")
    stabilization_hours = models.PositiveSmallIntegerField(default=0, help_text="Wait before use (e.g. 24 h)")
    ferment_days = models.PositiveSmallIntegerField(default=0)
    shelf_life_days = models.PositiveSmallIntegerField(null=True, blank=True)
    steps = models.TextField(blank=True, help_text="Markdown. One step per numbered line.")
    uses = models.TextField(blank=True, help_text="How and when to use it (Markdown)")
    safety_notes = models.TextField(blank=True)
    notes = models.TextField(blank=True, help_text="Background, corrections, sources (Markdown)")
    stated = models.JSONField(default=dict, blank=True,
                              help_text='Figures the source claims, checked by the calculator, e.g. {"stock_ppm": 6723.18}')
    default_area = models.CharField(max_length=10, default="crops")
    source_item = models.ForeignKey("library.Item", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    copied_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="copies")

    class Meta:
        ordering = ["kind", "name"]

    def __str__(self):
        return self.name

    @property
    def batch_ml(self) -> float:
        return float(units.to_base(self.batch_volume, self.batch_unit))

    def components_for_calc(self, farm=None, factor: float = 1.0) -> list[fm.Component]:
        out = []
        for c in self.components.select_related("material"):
            if units.kind(c.unit) != "mass":
                continue
            m = c.material
            out.append(fm.Component(
                name=m.name, grams=float(units.to_base(c.amount, c.unit)) * factor, role=c.role or m.role,
                molecular_weight=float(m.molecular_weight) if m.molecular_weight else None,
                elements={k: float(v) for k, v in (m.elements or {}).items()}, purity=float(m.purity),
                price_per_kg=m.price_per_kg(farm)))
        return out

    def analyze(self, farm=None, volume_ml: float | None = None):
        if self.kind != self.Kind.STOCK or not self.target_element:
            return None
        factor = (volume_ml / self.batch_ml) if volume_ml else 1.0
        return fm.analyze_stock(self.components_for_calc(farm, factor), self.target_element,
                                volume_ml or self.batch_ml)

    def batch_cost(self, farm=None, factor: float = 1.0) -> Decimal:
        total = D0
        for c in self.components.select_related("material"):
            p = c.material.price_per_base(farm)
            if p is not None:
                total += p * units.to_base(c.amount, c.unit) * Decimal(str(factor))
        return total


class RecipeComponent(models.Model):
    recipe = models.ForeignKey(Recipe, on_delete=models.CASCADE, related_name="components")
    material = models.ForeignKey(Material, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=12, decimal_places=3)
    unit = models.CharField(max_length=6, choices=UNIT_CHOICES, default="g")
    role = models.CharField(max_length=12, choices=Material.Role.choices, blank=True)
    note = models.CharField(max_length=200, blank=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "pk"]


class DilutionTarget(models.Model):
    recipe = models.ForeignKey(Recipe, on_delete=models.CASCADE, related_name="targets")
    label = models.CharField(max_length=30, default="MID")
    ppm = models.DecimalField(max_digits=9, decimal_places=2)
    recommended = models.BooleanField(default=False)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["ppm"]


class RecipeBatch(FarmScoped):
    """A batch actually made on a farm, from a Core or farm recipe."""
    recipe = models.ForeignKey(Recipe, on_delete=models.PROTECT, related_name="batches")
    made_on = models.DateTimeField(default=timezone.now)
    volume = models.DecimalField(max_digits=10, decimal_places=2)
    unit = models.CharField(max_length=6, choices=UNIT_CHOICES, default="gal")
    remaining_ml = models.DecimalField(max_digits=12, decimal_places=1, default=D0)
    ready_at = models.DateTimeField(null=True, blank=True)
    expires_on = models.DateField(null=True, blank=True)
    cost = models.DecimalField(max_digits=10, decimal_places=2, default=D0)
    ph = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    ec_us_cm = models.DecimalField(max_digits=8, decimal_places=1, null=True, blank=True)
    label = models.CharField(max_length=60, blank=True, help_text="What's written on the jug")
    notes = models.TextField(blank=True)
    photos = models.ManyToManyField(StoredFile, blank=True, related_name="+")
    made_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    stock_drawn = models.JSONField(default=list, blank=True, editable=False,
                                   help_text="[[material_id, qty, unit], …] taken from inventory when made")

    class Meta:
        ordering = ["-made_on"]

    def __str__(self):
        return f"{self.recipe.name} · {self.made_on:%b %-d, %Y}"

    @property
    def volume_ml(self) -> Decimal:
        return units.to_base(self.volume, self.unit)

    @property
    def cost_per_ml(self) -> Decimal:
        return (self.cost / self.volume_ml) if self.volume_ml else D0

    @property
    def is_ready(self):
        return self.ready_at is None or self.ready_at <= timezone.now()

    def save(self, *args, **kwargs):
        new = self.pk is None
        if new:
            self.remaining_ml = self.volume_ml
            if self.ready_at is None:
                hours = self.recipe.stabilization_hours + self.recipe.ferment_days * 24
                if hours:
                    self.ready_at = self.made_on + timedelta(hours=hours)
            if self.expires_on is None and self.recipe.shelf_life_days:
                self.expires_on = (self.made_on + timedelta(days=self.recipe.shelf_life_days)).date()
            if not self.cost:
                factor = float(self.volume_ml) / self.recipe.batch_ml if self.recipe.batch_ml else 1.0
                self.cost = self.recipe.batch_cost(self.farm, factor).quantize(Decimal("0.01"))
        super().save(*args, **kwargs)
        if new:
            self._draw_ingredients()

    def _draw_ingredients(self):
        """Making a batch uses its recipe's materials from the farm's shelf (scaled to the batch volume)."""
        factor = Decimal(str(float(self.volume_ml) / self.recipe.batch_ml)) if self.recipe.batch_ml else Decimal(1)
        drawn = []
        for c in self.recipe.components.select_related("material"):
            qty = (c.amount * factor).quantize(Decimal("0.001"))
            reorder.adjust(self.farm, c.material, qty, c.unit, -1)
            drawn.append([c.material_id, str(qty), c.unit])
        if drawn:
            self.stock_drawn = drawn
            RecipeBatch.objects.filter(pk=self.pk).update(stock_drawn=drawn)

    def delete(self, *args, **kwargs):
        """Deleting a batch (a mistake, usually) puts its ingredients back on the shelf."""
        for material_id, qty, unit in self.stock_drawn or []:
            m = Material.objects.filter(pk=material_id).first()
            reorder.adjust(self.farm, m, Decimal(qty), unit, +1)
        return super().delete(*args, **kwargs)


class TankMix(CoreOrFarm):
    """A reusable spray/drench recipe combining stocks and materials, e.g. 'Full-spectrum foliar (MID)'."""
    name = models.CharField(max_length=150)
    purpose = models.CharField(max_length=300, blank=True)
    method = models.CharField(max_length=10, default="foliar")
    tank_volume = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("1"))
    tank_unit = models.CharField(max_length=6, choices=UNIT_CHOICES, default="gal")
    mixing_notes = models.TextField(blank=True, help_text="Order of addition, timing (Markdown)")
    copied_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="copies")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def tank_ml(self) -> float:
        return float(units.to_base(self.tank_volume, self.tank_unit))

    def calculate(self, farm=None, tank_ml: float | None = None, area_sqft: float | None = None):
        """Per-line amounts and the combined result for a tank of `tank_ml` (default: template size).

        Lines dosed per acre (label rates) scale with the area sprayed, not the water: they need `area_sqft`.
        Without it their amount is 0 and the row is flagged `needs_area`."""
        tank_ml = tank_ml or self.tank_ml
        lines, rows = [], []
        for ln in self.lines.select_related("recipe", "material"):
            if ln.recipe_id:
                stock = ln.recipe.analyze(farm)
                if stock is None:
                    continue
                ml = fm.dilution(stock.stock_ppm, float(ln.target_ppm or 0), tank_ml)
                comps = list(ln.recipe.components.select_related("material"))
                tl = fm.TankLine(ln.recipe.name, ml, {stock.element: stock.stock_ppm},
                                 stock.batch_cost / stock.volume_ml if stock.volume_ml else 0.0,
                                 is_calcium=stock.element == "Ca",
                                 has_sulfate=any(c.material.has_sulfate for c in comps),
                                 has_phosphate=any(c.material.has_phosphate for c in comps), order=ln.order)
                rows.append({"line": ln, "amount": ml, "unit": "mL stock", "ppm": float(ln.target_ppm or 0),
                             "element": stock.element, "cost": tl.cost_per_ml * ml})
            else:
                needs_area = False
                if ln.rate_per_acre:
                    unit_kind = units.kind(ln.rate_unit)
                    needs_area = not area_sqft
                    rate_ml = float(units.to_base(ln.rate_per_acre, ln.rate_unit)) * (area_sqft or 0) / SQFT_PER_ACRE
                else:
                    unit_kind = units.kind(ln.material.default_unit)
                    rate_ml = float(ln.rate_per_gal or 0) * tank_ml / fm.GALLON_ML
                    if ln.rate_percent:
                        rate_ml = float(ln.rate_percent) / 100 * tank_ml
                p = ln.material.price_per_base(farm)
                tl = fm.TankLine(ln.material.name, rate_ml, {}, float(p) if p is not None else 0.0,
                                 has_sulfate=ln.material.has_sulfate, has_phosphate=ln.material.has_phosphate,
                                 order=ln.order)
                rows.append({"line": ln, "amount": rate_ml, "unit": "g" if unit_kind == "mass" else "mL",
                             "ppm": None, "element": "", "cost": tl.cost_per_ml * rate_ml, "needs_area": needs_area})
            lines.append(tl)
        return rows, fm.tank_mix(lines, tank_ml)


class TankMixLine(models.Model):
    tank_mix = models.ForeignKey(TankMix, on_delete=models.CASCADE, related_name="lines")
    order = models.PositiveSmallIntegerField(default=0)
    recipe = models.ForeignKey(Recipe, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                               help_text="A stock solution recipe (dosed to a target ppm)")
    target_ppm = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True)
    material = models.ForeignKey(Material, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                 help_text="Or a material dosed by rate")
    rate_per_gal = models.DecimalField(max_digits=9, decimal_places=3, null=True, blank=True,
                                       help_text="g or mL per gallon of spray")
    rate_percent = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True,
                                       help_text="% of tank volume (e.g. Humicarb 3%)")
    rate_per_acre = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True,
                                        help_text="Or a label rate per acre sprayed (e.g. 1 qt/acre) — "
                                                  "scales with the area, not the water")
    rate_unit = models.CharField(max_length=6, choices=UNIT_CHOICES, default="qt", blank=True,
                                 help_text="Unit of the per-acre rate")
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["order", "pk"]

    def rate_label(self) -> str:
        if self.recipe_id:
            return f"{units.plain(self.target_ppm) or '?'} ppm"
        if self.rate_per_acre:
            return f"{units.plain(self.rate_per_acre)} {units.UNIT_LABELS.get(self.rate_unit, self.rate_unit)}/acre"
        if self.rate_percent:
            return f"{units.plain(self.rate_percent)}% of tank"
        if self.rate_per_gal:
            u = "g" if self.material_id and units.kind(self.material.default_unit) == "mass" else "mL"
            return f"{units.plain(self.rate_per_gal)} {u}/gal"
        return ""


class Purchase(FarmScoped):
    """An order from a supplier. Its lines go into inventory when it is received (an order placed but not yet
    delivered counts as "on order" in the spray-needs forecast)."""
    class Status(models.TextChoices):
        ORDERED = "ordered", "Ordered — not yet received"
        RECEIVED = "received", "Received"

    supplier = models.ForeignKey(Supplier, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.RECEIVED)
    date = models.DateField(default=timezone.localdate, help_text="Order date, or the day it arrived")
    expected_on = models.DateField(null=True, blank=True, help_text="When an order is due to arrive")
    invoice_no = models.CharField(max_length=60, blank=True)
    shipping = models.DecimalField(max_digits=10, decimal_places=2, default=D0)
    tax = models.DecimalField(max_digits=10, decimal_places=2, default=D0)
    receipt = models.ForeignKey(StoredFile, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "-pk"]

    def __str__(self):
        return f"{self.supplier or 'Purchase'} · {self.date}"

    @property
    def total(self):
        return sum((ln.total_cost for ln in self.lines.all()), D0)

    @property
    def received(self):
        return self.status == self.Status.RECEIVED

    def save(self, *args, **kwargs):
        """Switching between ordered and received puts the lines on (or takes them off) the shelf, once."""
        old = Purchase.objects.filter(pk=self.pk).values_list("status", flat=True).first() if self.pk else None
        super().save(*args, **kwargs)
        if old is not None and old != self.status:
            sign = +1 if self.status == self.Status.RECEIVED else -1
            for ln in self.lines.select_related("material"):
                ln._stock(sign, force=True)


class PurchaseLine(models.Model):
    purchase = models.ForeignKey(Purchase, on_delete=models.CASCADE, related_name="lines")
    material = models.ForeignKey(Material, on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=12, decimal_places=3)
    unit = models.CharField(max_length=6, choices=UNIT_CHOICES, default="lb")
    total_cost = models.DecimalField(max_digits=10, decimal_places=2,
                                     help_text="Line total incl. its share of shipping/tax if you want it counted")

    def __str__(self):
        return f"{self.quantity} {self.unit} {self.material}"

    @property
    def unit_cost(self):
        return self.total_cost / self.quantity if self.quantity else D0

    def _stock(self, sign, force=False):
        if not force and self.purchase.status != Purchase.Status.RECEIVED:
            return  # still on order: nothing on the shelf yet
        inv, _ = InventoryItem.objects.get_or_create(farm=self.purchase.farm, material=self.material,
                                                     defaults={"unit": self.unit})
        try:
            qty = units.convert(self.quantity, self.unit, inv.unit)
        except ValueError:
            return
        InventoryItem.objects.filter(pk=inv.pk).update(on_hand=models.F("on_hand") + sign * qty)
        inv.refresh_from_db()
        reorder.sync(inv)

    def save(self, *args, **kwargs):
        if self.pk:
            old = PurchaseLine.objects.get(pk=self.pk)
            old._stock(-1)
        super().save(*args, **kwargs)
        self._stock(+1)

    def delete(self, *args, **kwargs):
        self._stock(-1)
        return super().delete(*args, **kwargs)


class InventoryItem(FarmScoped):
    """What's on the shelf. Purchases add to it; batches and applications draw from it."""
    material = models.ForeignKey(Material, on_delete=models.PROTECT, related_name="+")
    on_hand = models.DecimalField(max_digits=12, decimal_places=3, default=D0)
    unit = models.CharField(max_length=6, choices=UNIT_CHOICES, default="lb")
    reorder_at = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True)
    location = models.CharField(max_length=80, blank=True)
    notes = models.CharField(max_length=300, blank=True)
    reorder_alerted = models.BooleanField(default=False, editable=False,
                                          help_text="A reorder alert went out for the current dip")

    class Meta:
        ordering = ["material__name"]
        unique_together = [("farm", "material")]

    def __str__(self):
        return f"{self.material}: {self.on_hand} {self.unit}"

    @property
    def low(self):
        return self.reorder_at is not None and self.on_hand <= self.reorder_at

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        reorder.sync(self)


class Applicator(CoreOrFarm):
    """The sprayer or can a mix goes on with. Core lists typical ones; copy one to your farm and calibrate it."""
    class Kind(models.TextChoices):
        BACKPACK = "backpack", "Backpack sprayer"
        HAND = "hand", "Hand-pump sprayer"
        ATV = "atv", "ATV / UTV sprayer"
        BOOM = "boom", "Tractor boom"
        HOSE_END = "hose_end", "Hose-end sprayer"
        INJECTOR = "injector", "Injector (drip / fertigation)"
        CAN = "can", "Watering can"
        OTHER = "other", "Other"

    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.BACKPACK)
    tank_gal = models.DecimalField("Tank (gal)", max_digits=7, decimal_places=2, default=Decimal("4"),
                                   help_text="Usable tank volume in gallons")
    gal_per_100ft = models.DecimalField("Output (gal per 100 bed-ft)", max_digits=6, decimal_places=2,
                                        default=Decimal("1"),
                                        help_text="Spray put down per 100 bed-feet at your pace and pressure. "
                                                  "Or fill the three calibration numbers below.")
    agitation = models.BooleanField(default=False, help_text="Keeps wettable powders / dry products suspended")
    calibrated_on = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True, help_text="Nozzle, pressure, cleaning, quirks (Markdown)")
    copied_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="copies")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({units.plain(self.tank_gal)} gal)"

    @staticmethod
    def calibrate(seconds_per_100ft, oz_caught, seconds_caught) -> Decimal | None:
        """Walk 100 bed-feet and time it; spray into a jug for N seconds and measure the fl oz.
        Output per 100 ft = (oz per second × seconds per 100 ft) ÷ 128."""
        try:
            sp, oz, sc = (Decimal(str(x)) for x in (seconds_per_100ft, oz_caught, seconds_caught))
        except Exception:
            return None
        if sp <= 0 or oz <= 0 or sc <= 0:
            return None
        return (oz / sc * sp / 128).quantize(Decimal("0.01"))


class Application(FarmScoped):
    class Method(models.TextChoices):
        FOLIAR = "foliar", "Foliar spray"
        DRENCH = "drench", "Soil drench"
        FERTIGATION = "fertigation", "Fertigation (drip)"
        BROADCAST = "broadcast", "Broadcast / top-dress"
        INCORPORATE = "incorporate", "Incorporated"
        SEED = "seed", "Seed / transplant treatment"

    date = models.DateField(default=timezone.localdate)
    time = models.TimeField(null=True, blank=True)
    beds = models.ManyToManyField("garden.Bed", related_name="applications")
    method = models.CharField(max_length=12, choices=Method.choices, default=Method.FOLIAR)
    tank_mix = models.ForeignKey(TankMix, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    batch = models.ForeignKey(RecipeBatch, null=True, blank=True, on_delete=models.SET_NULL, related_name="applications")
    material = models.ForeignKey(Material, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    quantity = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True,
                                   help_text="Amount of the batch/material used")
    unit = models.CharField(max_length=6, choices=UNIT_CHOICES, default="ml")
    spray_volume_gal = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True,
                                           help_text="Total finished spray/drench applied")
    rate_note = models.CharField(max_length=200, blank=True, help_text="e.g. 22 ppm Cu, 3% Humicarb")
    cost = models.DecimalField(max_digits=10, decimal_places=2, default=D0, editable=False)
    justified_by = models.ForeignKey("garden.LabTest", null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="+", help_text="Test showing the need (required for synthetic "
                                                                 "micronutrients under organic rules)")
    weather = models.CharField(max_length=200, blank=True, help_text="Temp, humidity, wind, sky")
    brix_before = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    brix_after = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    notes = models.TextField(blank=True)
    applied_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    extra_cost = models.DecimalField(max_digits=10, decimal_places=2, default=D0,
                                     help_text="Other inputs in the tank not tracked as a batch/material")
    applicator = models.ForeignKey(Applicator, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-date", "-pk"]

    def __str__(self):
        what = self.batch or self.material or self.tank_mix or "Application"
        return f"{what} · {self.date}"

    def compute_cost(self) -> Decimal:
        cost = D0
        if self.quantity:
            if self.batch_id:
                cost = self.batch.cost_per_ml * units.to_base(self.quantity, self.unit)
            elif self.material_id:
                p = self.material.price_per_base(self.farm)
                if p is not None:
                    cost = p * units.to_base(self.quantity, self.unit)
        if self.pk:
            cost += sum((ln.cost for ln in self.lines.all()), D0)
        return (cost + (self.extra_cost or D0)).quantize(Decimal("0.01"))

    def refresh_cost(self):
        """After lines change: store the new total."""
        self.cost = self.compute_cost()
        Application.objects.filter(pk=self.pk).update(cost=self.cost)

    def _batch_use_ml(self) -> Decimal:
        if self.batch_id and self.quantity and units.kind(self.unit) == "volume":
            return units.to_base(self.quantity, self.unit)
        return D0

    def _draw_material(self, sign):
        """Applying a material straight from the shelf uses it up (batches drew theirs when made)."""
        if self.material_id and not self.batch_id and self.quantity:
            reorder.adjust(self.farm, self.material, self.quantity, self.unit, sign)

    def save(self, *args, **kwargs):
        self.cost = self.compute_cost()
        old = Application.objects.filter(pk=self.pk).first() if self.pk else None
        super().save(*args, **kwargs)
        if old:
            old._draw_material(+1)
        self._draw_material(-1)
        # Keep the batch's remaining volume in step (handles edits and switching batches).
        if old and old.batch_id:
            RecipeBatch.objects.filter(pk=old.batch_id).update(remaining_ml=models.F("remaining_ml") + old._batch_use_ml())
        if self.batch_id:
            RecipeBatch.objects.filter(pk=self.batch_id).update(remaining_ml=models.F("remaining_ml") - self._batch_use_ml())

    def delete(self, *args, **kwargs):
        if self.batch_id:
            RecipeBatch.objects.filter(pk=self.batch_id).update(remaining_ml=models.F("remaining_ml") + self._batch_use_ml())
        self._draw_material(+1)
        for ln in self.lines.all():
            ln.delete()  # each line puts its stock back
        return super().delete(*args, **kwargs)

    def bed_feet(self) -> Decimal:
        return sum((b.length_ft for b in self.beds.all()), D0)

    def cost_per_100ft(self):
        ft = self.bed_feet()
        return (self.cost / ft * 100).quantize(Decimal("0.01")) if ft else None


class ApplicationLine(models.Model):
    """One product in an application of a tank mix: a stock solution from a batch, or a material from the shelf.
    Saving a line draws its amount from inventory (or the batch); deleting it puts it back."""
    application = models.ForeignKey(Application, on_delete=models.CASCADE, related_name="lines")
    order = models.PositiveSmallIntegerField(default=0)
    material = models.ForeignKey(Material, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    batch = models.ForeignKey(RecipeBatch, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    recipe = models.ForeignKey(Recipe, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                               help_text="The stock recipe (kept even if no batch was chosen)")
    quantity = models.DecimalField(max_digits=12, decimal_places=3)
    unit = models.CharField(max_length=6, choices=UNIT_CHOICES, default="ml")
    cost = models.DecimalField(max_digits=10, decimal_places=2, default=D0, editable=False)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["order", "pk"]

    def __str__(self):
        return f"{units.plain(self.quantity)} {self.unit} {self.material or self.batch or self.recipe or ''}"

    @property
    def name(self):
        return str(self.material or (self.batch.recipe if self.batch_id else None) or self.recipe or "")

    def compute_cost(self) -> Decimal:
        if not self.quantity:
            return D0
        base = units.to_base(self.quantity, self.unit)
        if self.batch_id:
            return (self.batch.cost_per_ml * base).quantize(Decimal("0.01"))
        if self.material_id:
            p = self.material.price_per_base(self.application.farm)
            return (p * base).quantize(Decimal("0.01")) if p is not None else D0
        return D0

    def _batch_ml(self) -> Decimal:
        if self.batch_id and self.quantity and units.kind(self.unit) == "volume":
            return units.to_base(self.quantity, self.unit)
        return D0

    def _draw(self, sign):
        if self.batch_id:
            RecipeBatch.objects.filter(pk=self.batch_id).update(
                remaining_ml=models.F("remaining_ml") + sign * self._batch_ml())
        elif self.material_id and self.quantity:
            reorder.adjust(self.application.farm, self.material, self.quantity, self.unit, sign)

    def save(self, *args, **kwargs):
        self.cost = self.compute_cost()
        old = ApplicationLine.objects.filter(pk=self.pk).first() if self.pk else None
        super().save(*args, **kwargs)
        if old:
            old._draw(+1)
        self._draw(-1)

    def delete(self, *args, **kwargs):
        self._draw(+1)
        return super().delete(*args, **kwargs)


class SprayProgram(FarmScoped):
    """A planned series of sprays or drenches: one tank mix on chosen beds / blocks / crops, on a repeat.
    Each occurrence is a SprayEvent with its own reminder, so the whole season shows on the calendar."""
    class Water(models.TextChoices):
        PER_100FT = "per_100ft", "By area — gallons per 100 bed-feet"
        FIXED = "fixed", "Fixed volume each time"

    name = models.CharField(max_length=150)
    tank_mix = models.ForeignKey(TankMix, on_delete=models.PROTECT, related_name="programs")
    applicator = models.ForeignKey(Applicator, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    method = models.CharField(max_length=12, choices=Application.Method.choices, default=Application.Method.FOLIAR)
    beds = models.ManyToManyField("garden.Bed", blank=True, related_name="spray_programs")
    blocks = models.ManyToManyField("garden.Block", blank=True, related_name="+",
                                    help_text="Every active bed in the block")
    crops = models.ManyToManyField("garden.Crop", blank=True, related_name="+",
                                   help_text="Beds where the crop is planted that year (worked out on each spray date)")
    water_mode = models.CharField(max_length=10, choices=Water.choices, default=Water.PER_100FT)
    gal_per_100ft = models.DecimalField("Gal per 100 bed-ft", max_digits=6, decimal_places=2, null=True, blank=True,
                                        help_text="Blank = the applicator's calibrated output")
    fixed_gal = models.DecimalField("Fixed gallons", max_digits=8, decimal_places=2, null=True, blank=True)
    start_date = models.DateField(default=timezone.localdate)
    due_time = models.TimeField(null=True, blank=True, help_text="Early morning or evening is best for foliars")
    repeat = models.CharField(max_length=32, choices=REPEAT_CHOICES, default="weekly")
    until = models.DateField(null=True, blank=True, help_text="Last date of the series")
    until_first_frost = models.BooleanField(default=False, help_text="Stop at the farm's average first fall frost")
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="+")
    justified_by = models.ForeignKey("garden.LabTest", null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="+", help_text="Copied to each application (organic records)")
    notes = models.TextField(blank=True)
    active = models.BooleanField(default=True, help_text="Untick to take its open sprays off the reminder list")

    MAX_EVENTS = 120

    class Meta:
        ordering = ["-active", "start_date", "name"]

    def __str__(self):
        return self.name

    def end_date(self):
        """The last day the series may run to (the start date for a one-off)."""
        from datetime import date
        if self.repeat == "none":
            return self.start_date
        ends = [self.until] if self.until else []
        if self.until_first_frost:
            _, ff = self.farm.frost_dates_for(self.start_date.year)
            if ff and ff >= self.start_date:
                ends.append(ff)
        return min(ends) if ends else date(self.start_date.year, 12, 31)

    def water_rate(self) -> Decimal:
        if self.gal_per_100ft:
            return self.gal_per_100ft
        if self.applicator_id:
            return self.applicator.gal_per_100ft
        return Decimal("1")

    def targets_label(self) -> str:
        parts = [b.name for b in self.blocks.all()] + [c.name for c in self.crops.all()] + \
                [b.name for b in self.beds.all()]
        if len(parts) > 4:
            return ", ".join(parts[:4]) + f" +{len(parts) - 4}"
        return ", ".join(parts) or "no beds chosen"

    def delete(self, *args, **kwargs):
        for ev in self.events.all():
            ev.delete()
        return super().delete(*args, **kwargs)


class SprayEvent(FarmScoped):
    """One dated spray of a program. It is the source of a reminder (planner Task): ticking the reminder records
    the application (and draws the stock); dragging it on the calendar moves the spray."""
    class Status(models.TextChoices):
        PLANNED = "planned", "Planned"
        DONE = "done", "Done"
        SKIPPED = "skipped", "Skipped"

    program = models.ForeignKey(SprayProgram, on_delete=models.CASCADE, related_name="events")
    date = models.DateField()
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PLANNED)
    application = models.OneToOneField(Application, null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name="spray_event")
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["date", "pk"]

    def __str__(self):
        return f"{self.program.name} · {self.date:%b %-d}"

    @property
    def is_open(self):
        return self.status == self.Status.PLANNED

    def is_overdue(self, today=None):
        return self.is_open and self.date < (today or timezone.localdate())

    # planner hooks (see planner.services) ---------------------------------------------------------------
    def on_task_completed(self, task, done, user):
        from . import spraying
        if done and self.status == self.Status.PLANNED:
            spraying.record(self, user, complete_task=False)  # ticked on the reminder list / board: planned amounts
        elif not done and self.status == self.Status.DONE:
            spraying.unrecord(self, reopen_task=False)
        elif not done and self.status == self.Status.SKIPPED:
            SprayEvent.objects.filter(pk=self.pk).update(status=self.Status.PLANNED)

    def on_task_moved(self, task):
        if task.due_date and task.due_date != self.date and self.is_open:
            SprayEvent.objects.filter(pk=self.pk).update(date=task.due_date)
            self.date = task.due_date

    def delete(self, *args, **kwargs):
        from planner.models import Task
        from django.contrib.contenttypes.models import ContentType
        Task.objects.filter(farm=self.farm, source_type=ContentType.objects.get_for_model(self), source_id=self.pk,
                            completed=False).delete()
        return super().delete(*args, **kwargs)
