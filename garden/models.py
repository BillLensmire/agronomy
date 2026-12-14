"""Garden records: Farm → Block → Bed → Planting, plus everything measured or observed in a bed."""
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from core import monthday
from core.models import CoreOrFarm, FarmScoped, StoredFile
from core.monthday import MonthDayField


class Block(FarmScoped):
    name = models.CharField(max_length=80)
    description = models.TextField(blank=True)
    irrigation_zone = models.CharField(max_length=60, blank=True)
    rotation_group = models.CharField(max_length=60, blank=True)
    sort = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort", "name"]
        unique_together = [("farm", "name")]

    def __str__(self):
        return self.name


class Bed(FarmScoped):
    block = models.ForeignKey(Block, null=True, blank=True, on_delete=models.SET_NULL, related_name="beds")
    name = models.CharField(max_length=40, help_text="e.g. A-01")
    length_ft = models.DecimalField(max_digits=6, decimal_places=1, default=Decimal("50"))
    width_in = models.PositiveSmallIntegerField(default=30)
    perennial = models.BooleanField(default=False, help_text="Berries, asparagus, perennial herbs…")
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    sort = models.PositiveIntegerField(default=0)
    # Where the bed sits on the farm map, in feet from the map's top-left corner (blank = not placed yet).
    map_x = models.DecimalField(max_digits=7, decimal_places=1, null=True, blank=True, editable=False)
    map_y = models.DecimalField(max_digits=7, decimal_places=1, null=True, blank=True, editable=False)
    map_vertical = models.BooleanField(default=False, editable=False, help_text="Runs up-down on the map")

    class Meta:
        ordering = ["block__sort", "block__name", "sort", "name"]
        unique_together = [("farm", "name")]

    def __str__(self):
        return self.name

    @property
    def area_sqft(self):
        return (self.length_ft * Decimal(self.width_in) / Decimal(12)).quantize(Decimal("0.1"))

    @property
    def hundred_ft_equiv(self):
        """Bed length in units of 100 bed-feet (how market gardeners scale rates)."""
        return self.length_ft / Decimal(100)

    def current_plantings(self):
        return self.plantings.exclude(status__in=[Planting.Status.DONE, Planting.Status.FAILED])


class HarvestWindows(models.Model):
    """Up to two calendar harvest windows (a main crop and an optional second flush), e.g. everbearing
    strawberries or a fall crop of primocane raspberries."""
    harvest_start = MonthDayField(null=True, blank=True, verbose_name="Harvest starts")
    harvest_end = MonthDayField(null=True, blank=True, verbose_name="Harvest ends")
    harvest2_start = MonthDayField(null=True, blank=True, verbose_name="Second harvest starts",
                                   help_text="Optional: everbearers, fall-bearing raspberries…")
    harvest2_end = MonthDayField(null=True, blank=True, verbose_name="Second harvest ends")

    WINDOW_FIELDS = ("harvest_start", "harvest_end", "harvest2_start", "harvest2_end")

    class Meta:
        abstract = True

    def own_harvest_windows(self) -> list[tuple[int, int]]:
        return [(s, e) for s, e in ((self.harvest_start, self.harvest_end), (self.harvest2_start, self.harvest2_end))
                if s is not None and e is not None]

    def clear_harvest_windows(self):
        for f in self.WINDOW_FIELDS:
            setattr(self, f, None)

    def clean_harvest_windows(self):
        errors = {}
        for s, e in (("harvest_start", "harvest_end"), ("harvest2_start", "harvest2_end")):
            a, b = getattr(self, s), getattr(self, e)
            if (a is None) != (b is None):
                errors[e if a is not None else s] = "Give both the start and the end of the window."
            elif a is not None and b < a:
                errors[e] = "The window must end after it starts."
        if self.harvest2_start is not None and self.harvest_start is None and "harvest_start" not in errors:
            errors["harvest_start"] = "Fill in the first window before the second one."
        if (not errors and self.harvest2_start is not None and self.harvest_end is not None
                and self.harvest2_start <= self.harvest_end):
            errors["harvest2_start"] = "The second window must start after the first one ends."
        if errors:
            raise ValidationError(errors)


class Crop(CoreOrFarm, HarvestWindows):
    """Crop with its zone-5 style calendar expressed relative to frost dates (Core, or farm-added)."""
    class Category(models.TextChoices):
        VEG = "veg", "Vegetable"
        FLOWER = "flower", "Cut flower"
        FRUIT = "fruit", "Berry / fruit"
        HERB = "herb", "Herb / medicinal"
        COVER = "cover", "Cover crop"

    class LifeCycle(models.TextChoices):
        ANNUAL = "annual", "Annual"
        PERENNIAL = "perennial", "Perennial"
        TENDER = "tender", "Perennial grown as annual"

    # Only annuals (and perennials grown as annuals) are sown in successions and timed by days to maturity.
    ANNUAL_ONLY = ("last_sow_wk_before_fall_frost", "days_to_maturity", "succession_days")
    PERENNIAL_ONLY = ("life_years", "years_to_first_harvest") + HarvestWindows.WINDOW_FIELDS

    name = models.CharField(max_length=80)
    category = models.CharField(max_length=10, choices=Category.choices, default=Category.VEG)
    family = models.CharField(max_length=60, blank=True, help_text="For rotation, e.g. Solanaceae")
    life_cycle = models.CharField(
        max_length=10, choices=LifeCycle.choices, default=LifeCycle.ANNUAL,
        help_text="'Grown as annual': tender perennials such as dahlias that are lifted each fall in zone 5 "
                  "and planned like an annual")
    life_years = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name="Expected life (years)",
        help_text="Productive years before the planting is usually renewed (varieties can override)")
    years_to_first_harvest = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Seasons after planting: 0 = the planting year, 1 = the next year "
                                         "(June strawberries), 2 = asparagus")
    # Calendar, in weeks relative to the average LAST spring frost (negative = before).
    start_indoors_wk = models.SmallIntegerField(null=True, blank=True, help_text="Weeks vs last frost to seed indoors")
    transplant_wk = models.SmallIntegerField(null=True, blank=True, help_text="Weeks vs last frost to transplant")
    direct_sow_wk = models.SmallIntegerField(null=True, blank=True, help_text="Weeks vs last frost to direct sow")
    last_sow_wk_before_fall_frost = models.SmallIntegerField(
        null=True, blank=True, help_text="Last succession: weeks BEFORE first fall frost")
    days_to_maturity = models.PositiveSmallIntegerField(null=True, blank=True)
    rows_per_bed = models.PositiveSmallIntegerField(null=True, blank=True, help_text="In a 30\" bed")
    in_row_spacing_in = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    succession_days = models.PositiveSmallIntegerField(null=True, blank=True)
    frost_tolerant = models.BooleanField(default=False)
    notes = models.TextField(blank=True, help_text="Markdown: regen notes, nutrition priorities, Brix targets…")
    brix_poor = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    brix_excellent = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    copied_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="copies")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def is_perennial(self) -> bool:
        return self.life_cycle == self.LifeCycle.PERENNIAL

    def clean(self):
        super().clean()
        # Drop values that don't apply to this life cycle (the form hides them, but they may still be posted).
        for f in (self.ANNUAL_ONLY if self.is_perennial else self.PERENNIAL_ONLY):
            setattr(self, f, None)
        self.clean_harvest_windows()

    def harvest_windows(self) -> list[tuple[int, int]]:
        return self.own_harvest_windows() if self.is_perennial else []

    def harvest_label(self) -> str:
        return " · ".join(monthday.fmt_range(s, e) for s, e in self.harvest_windows())

    def life_label(self) -> str:
        if not self.is_perennial:
            return self.get_life_cycle_display()
        return "Perennial" + (f" · {self.life_years} yr" if self.life_years else "")

    def windows(self, farm, year):
        """Dated windows for a farm/year: {'start_indoors': date, 'transplant': date, ...}."""
        lf, ff = farm.frost_dates_for(year)
        out = {}
        if lf:
            for key, wk in (("start_indoors", self.start_indoors_wk), ("transplant", self.transplant_wk),
                            ("direct_sow", self.direct_sow_wk)):
                if wk is not None:
                    out[key] = lf + timedelta(weeks=wk)
        if ff and self.last_sow_wk_before_fall_frost is not None and not self.is_perennial:
            out["last_sow"] = ff - timedelta(weeks=self.last_sow_wk_before_fall_frost)
        return out


class Variety(CoreOrFarm, HarvestWindows):
    """For perennial crops a variety may set its own life and harvest windows; blank = the crop's."""
    crop = models.ForeignKey(Crop, on_delete=models.CASCADE, related_name="varieties")
    name = models.CharField(max_length=100)
    days_to_maturity = models.PositiveSmallIntegerField(null=True, blank=True)
    life_years = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Expected life (years)",
                                                  help_text="Blank = the crop's")
    supplier = models.CharField(max_length=100, blank=True)
    notes = models.TextField(blank=True)
    copied_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="copies")

    class Meta:
        ordering = ["crop__name", "name"]
        verbose_name_plural = "varieties"

    def __str__(self):
        return f"{self.crop.name} – {self.name}"

    def clean(self):
        super().clean()
        if self.crop_id:
            if self.crop.is_perennial:
                self.days_to_maturity = None
            else:
                self.life_years = None
                self.clear_harvest_windows()
        self.clean_harvest_windows()

    def effective_life_years(self):
        return self.life_years or self.crop.life_years

    def harvest_windows(self) -> list[tuple[int, int]]:
        """The variety's own windows when it has any, otherwise the crop's."""
        if not self.crop.is_perennial:
            return []
        return self.own_harvest_windows() or self.crop.harvest_windows()

    def harvest_label(self) -> str:
        return " · ".join(monthday.fmt_range(s, e) for s, e in self.harvest_windows())


class Planting(FarmScoped):
    class Status(models.TextChoices):
        PLANNED = "planned", "Planned"
        STARTED = "started", "Started indoors"
        GROWING = "growing", "In the bed"
        HARVESTING = "harvesting", "Harvesting"
        DONE = "done", "Finished"
        FAILED = "failed", "Failed"

    bed = models.ForeignKey(Bed, on_delete=models.CASCADE, related_name="plantings")
    crop = models.ForeignKey(Crop, on_delete=models.PROTECT, related_name="+")
    variety = models.ForeignKey(Variety, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    year = models.PositiveSmallIntegerField(help_text="Perennials: the year it was planted (it stays current "
                                                      "until marked finished)")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PLANNED)
    start_indoors_date = models.DateField(null=True, blank=True)
    sow_date = models.DateField(null=True, blank=True, help_text="Direct sow")
    transplant_date = models.DateField(null=True, blank=True)
    first_harvest_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    bed_feet = models.DecimalField(max_digits=6, decimal_places=1, null=True, blank=True,
                                   help_text="Blank = whole bed")
    rows = models.PositiveSmallIntegerField(null=True, blank=True)
    spacing_in = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    notes = models.TextField(blank=True)
    make_reminders = models.BooleanField(default=True, help_text="Put the dates on the reminder list")

    class Meta:
        ordering = ["-year", "bed__name"]

    def __str__(self):
        v = f" ({self.variety.name})" if self.variety_id else ""
        return f"{self.crop.name}{v} in {self.bed.name}, {self.year}"

    @staticmethod
    def in_year(year) -> models.Q:
        """Plantings growing in `year`: planted that year, or a perennial planted earlier (it stays until it is
        marked finished or failed — callers that care exclude those statuses)."""
        return models.Q(year=year) | models.Q(year__lt=year, crop__life_cycle=Crop.LifeCycle.PERENNIAL)

    @property
    def is_perennial(self) -> bool:
        return self.crop.is_perennial

    @property
    def life_years(self):
        if not self.is_perennial:
            return None
        return (self.variety.life_years if self.variety_id and self.variety.life_years else None) or self.crop.life_years

    @property
    def last_year(self):
        """The last season the planting is expected to produce (planted in `year`, lasting life_years)."""
        return self.year + self.life_years - 1 if self.life_years else None

    @property
    def first_harvest_year(self):
        return self.year + (self.crop.years_to_first_harvest or 0) if self.is_perennial else self.year

    def harvest_windows(self) -> list[tuple[int, int]]:
        if not self.is_perennial:
            return []
        return self.variety.harvest_windows() if self.variety_id else self.crop.harvest_windows()

    def harvest_dates(self, year) -> list[tuple["date", "date"]]:
        """This planting's harvest windows as dates in `year` ([] when it won't be harvested that year)."""
        if not self.is_perennial or year < self.first_harvest_year or (self.last_year and year > self.last_year):
            return []
        return [(monthday.on(s, year), monthday.on(e, year)) for s, e in self.harvest_windows()]


class PyramidLevel(models.IntegerChoices):
    """John Kempf's Plant Health Pyramid."""
    UNKNOWN = 0, "Not assessed"
    L1 = 1, "1 · Complete photosynthesis (resists soil-borne fungi)"
    L2 = 2, "2 · Complete proteins (resists larval/sucking insects)"
    L3 = 3, "3 · Lipids / energy storage (resists airborne pathogens)"
    L4 = 4, "4 · Plant secondary metabolites (resists beetles, herbivores)"


class Observation(FarmScoped):
    bed = models.ForeignKey(Bed, on_delete=models.CASCADE, related_name="observations")
    planting = models.ForeignKey(Planting, null=True, blank=True, on_delete=models.SET_NULL, related_name="observations")
    date = models.DateField()
    pyramid_level = models.PositiveSmallIntegerField(choices=PyramidLevel.choices, default=PyramidLevel.UNKNOWN)
    vigor = models.PositiveSmallIntegerField(null=True, blank=True, help_text="1 (poor) – 5 (excellent)")
    pest_pressure = models.PositiveSmallIntegerField(null=True, blank=True, help_text="0 none – 5 severe")
    disease_pressure = models.PositiveSmallIntegerField(null=True, blank=True, help_text="0 none – 5 severe")
    weed_pressure = models.PositiveSmallIntegerField(null=True, blank=True, help_text="0 none – 5 severe")
    pests_seen = models.CharField(max_length=200, blank=True)
    diseases_seen = models.CharField(max_length=200, blank=True)
    notes = models.TextField(blank=True)
    photos = models.ManyToManyField(StoredFile, blank=True, related_name="+")
    observer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-date", "-created"]

    def __str__(self):
        return f"Observation {self.bed.name} {self.date}"


class BrixReading(FarmScoped):
    bed = models.ForeignKey(Bed, on_delete=models.CASCADE, related_name="brix_readings")
    planting = models.ForeignKey(Planting, null=True, blank=True, on_delete=models.SET_NULL, related_name="brix_readings")
    date = models.DateField()
    time = models.TimeField(null=True, blank=True, help_text="Brix varies through the day — record the time")
    brix = models.DecimalField(max_digits=4, decimal_places=1)
    tissue = models.CharField(max_length=60, blank=True, help_text="e.g. new leaf, petiole, fruit")
    notes = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-date", "-created"]

    def __str__(self):
        return f"{self.brix}° Brix · {self.bed.name} {self.date}"


class LabTest(FarmScoped):
    class Type(models.TextChoices):
        SOIL = "soil", "Soil test"
        SAP = "sap", "Plant sap analysis"
        TISSUE = "tissue", "Tissue test"
        WATER = "water", "Water test"
        BIOLOGY = "biology", "Soil biology (PLFA/Haney/microscope)"
        NUTRIENT = "nutrient", "Produce nutrient density"

    type = models.CharField(max_length=10, choices=Type.choices, default=Type.SOIL)
    lab = models.CharField(max_length=100, blank=True, help_text="e.g. Logan Labs, Ward, NewAge/Apical")
    sample_date = models.DateField()
    beds = models.ManyToManyField(Bed, blank=True, related_name="lab_tests")
    planting = models.ForeignKey(Planting, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    leaf = models.CharField(max_length=10, blank=True, choices=[("", "—"), ("new", "New leaf"), ("old", "Old leaf")],
                            help_text="Sap analysis: new vs old leaf")
    values = models.JSONField(default=dict, blank=True,
                              help_text='Results, e.g. {"pH": 6.4, "CEC": 12.1, "Ca_ppm": 1800, "Ca_sat_pct": 68}')
    report = models.ForeignKey(StoredFile, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    interpretation = models.TextField(blank=True, help_text="Your notes / agronomist's interpretation (Markdown)")

    class Meta:
        ordering = ["-sample_date"]

    def __str__(self):
        return f"{self.get_type_display()} {self.sample_date}"


class FieldTest(FarmScoped):
    bed = models.ForeignKey(Bed, on_delete=models.CASCADE, related_name="field_tests")
    date = models.DateField()
    ph = models.DecimalField("pH", max_digits=4, decimal_places=2, null=True, blank=True)
    ec_us_cm = models.DecimalField("EC (µS/cm)", max_digits=7, decimal_places=1, null=True, blank=True)
    soil_temp_f = models.DecimalField("Soil temp (°F)", max_digits=5, decimal_places=1, null=True, blank=True)
    moisture_pct = models.DecimalField("Moisture %", max_digits=5, decimal_places=1, null=True, blank=True)
    compaction_psi = models.DecimalField("Penetrometer (psi)", max_digits=6, decimal_places=1, null=True, blank=True)
    compaction_depth_in = models.DecimalField("Depth to 300 psi (in)", max_digits=5, decimal_places=1, null=True, blank=True)
    infiltration_min_per_in = models.DecimalField("Infiltration (min/inch)", max_digits=6, decimal_places=1, null=True, blank=True)
    slake_score = models.PositiveSmallIntegerField("Slake test (0 falls apart – 5 holds)", null=True, blank=True)
    worms_per_sqft = models.PositiveSmallIntegerField("Earthworms / ft² (1 shovel)", null=True, blank=True)
    smell = models.CharField(max_length=100, blank=True, help_text="Earthy, sour, none…")
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return f"Field test {self.bed.name} {self.date}"


class Harvest(FarmScoped):
    class Unit(models.TextChoices):
        LB = "lb", "lb"
        OZ = "oz", "oz"
        KG = "kg", "kg"
        EACH = "each", "each"
        BUNCH = "bunch", "bunch"
        STEM = "stem", "stem"
        PINT = "pint", "pint"
        QUART = "quart", "quart"

    planting = models.ForeignKey(Planting, null=True, blank=True, on_delete=models.SET_NULL, related_name="harvests")
    bed = models.ForeignKey(Bed, on_delete=models.CASCADE, related_name="harvests")
    date = models.DateField()
    quantity = models.DecimalField(max_digits=9, decimal_places=2)
    unit = models.CharField(max_length=6, choices=Unit.choices, default=Unit.LB)
    brix = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    quality = models.PositiveSmallIntegerField(null=True, blank=True, help_text="1–5: flavour, appearance")
    shelf_life_days = models.PositiveSmallIntegerField(null=True, blank=True)
    notes = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return f"{self.quantity} {self.unit} from {self.bed.name} {self.date}"
