from django import forms
from django.utils import timezone
from django.forms import inlineformset_factory

from core.crud import FarmModelForm, scope_form_fields, style_widgets

from .models import (Application, Applicator, DilutionTarget, Purchase, PurchaseLine, Recipe, RecipeBatch,
                     RecipeComponent, SprayProgram, TankMix, TankMixLine)


class RecipeForm(FarmModelForm):
    class Meta:
        model = Recipe
        fields = ["name", "kind", "summary", "tradition", "batch_volume", "batch_unit", "target_element",
                  "stabilization_hours", "ferment_days", "shelf_life_days", "default_area", "steps", "uses",
                  "safety_notes", "notes", "source_item"]
        widgets = {"steps": forms.Textarea(attrs={"rows": 8}), "notes": forms.Textarea(attrs={"rows": 5}),
                   "default_area": forms.Select(choices=[("soil", "Soil"), ("crops", "Crops"), ("pest", "Pest & Weed"),
                                                         ("general", "General")])}


class _ScopedInline(forms.ModelForm):
    def __init__(self, *args, farm=None, **kwargs):
        super().__init__(*args, **kwargs)
        scope_form_fields(self, farm)
        style_widgets(self)


ComponentFormSet = inlineformset_factory(
    Recipe, RecipeComponent, form=_ScopedInline, fields=["order", "material", "amount", "unit", "role", "note"],
    extra=2, can_delete=True)
TargetFormSet = inlineformset_factory(
    Recipe, DilutionTarget, form=_ScopedInline, fields=["label", "ppm", "recommended", "note"], extra=1, can_delete=True)
TankLineFormSet = inlineformset_factory(
    TankMix, TankMixLine, form=_ScopedInline,
    fields=["order", "recipe", "target_ppm", "material", "rate_per_gal", "rate_percent", "rate_per_acre", "rate_unit",
            "note"], extra=2, can_delete=True)
PurchaseLineFormSet = inlineformset_factory(
    Purchase, PurchaseLine, form=_ScopedInline, fields=["material", "quantity", "unit", "total_cost"], extra=3,
    can_delete=True)


class TankMixForm(FarmModelForm):
    class Meta:
        model = TankMix
        fields = ["name", "purpose", "method", "tank_volume", "tank_unit", "mixing_notes"]


class PurchaseForm(FarmModelForm):
    receipt_upload = forms.FileField(required=False, label="Receipt (photo or PDF)")

    class Meta:
        model = Purchase
        fields = ["supplier", "status", "date", "expected_on", "invoice_no", "shipping", "tax", "receipt_upload", "notes"]


class BatchForm(FarmModelForm):
    class Meta:
        model = RecipeBatch
        fields = ["recipe", "made_on", "volume", "unit", "label", "ph", "ec_us_cm", "notes"]


class ApplicationForm(FarmModelForm):
    class Meta:
        model = Application
        fields = ["date", "time", "beds", "method", "tank_mix", "batch", "material", "quantity", "unit",
                  "spray_volume_gal", "rate_note", "extra_cost", "justified_by", "weather", "brix_before",
                  "brix_after", "notes"]
        widgets = {"beds": forms.CheckboxSelectMultiple}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "batch" in self.fields:
            self.fields["batch"].queryset = self.fields["batch"].queryset.filter(remaining_ml__gt=0) | \
                (RecipeBatch.objects.filter(pk=self.instance.batch_id) if self.instance.batch_id else RecipeBatch.objects.none())
        self.fields["weather"].help_text = ("Filled in from the farm's weather (Weather page). Edit it to match what you "
                                            "see. Foliar sprays work best under 80 °F, with low wind and humidity above 50%.")
        self.fields["quantity"].help_text = "How much of the batch (mL of stock) or material you used — sets the cost."


class ApplicatorForm(FarmModelForm):
    """Applicator, with an optional calibration: fill the three numbers and the output is worked out."""
    cal_seconds_100ft = forms.DecimalField(required=False, min_value=0, label="Seconds to walk 100 bed-ft",
                                           help_text="Spray water at your normal pace and pressure; time 100 ft.")
    cal_oz = forms.DecimalField(required=False, min_value=0, label="Fl oz caught")
    cal_seconds = forms.DecimalField(required=False, min_value=0, label="…in this many seconds",
                                     help_text="Spray into a measuring jug for e.g. 20 seconds and read the fl oz.")

    class Meta:
        model = Applicator
        fields = ["name", "kind", "tank_gal", "gal_per_100ft", "agitation", "calibrated_on", "notes"]

    def clean(self):
        data = super().clean()
        cal = [data.get(k) for k in ("cal_seconds_100ft", "cal_oz", "cal_seconds")]
        if any(cal):
            out = Applicator.calibrate(*cal) if all(cal) else None
            if out is None:
                raise forms.ValidationError("For a calibration, fill all three numbers (each above zero).")
            data["gal_per_100ft"] = out
            self.instance.calibrated_on = data["calibrated_on"] = data.get("calibrated_on") or timezone.localdate()
        return data

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.gal_per_100ft = self.cleaned_data["gal_per_100ft"]
        obj.calibrated_on = self.cleaned_data.get("calibrated_on")
        if commit:
            obj.save()
        return obj


class SprayProgramForm(FarmModelForm):
    class Meta:
        model = SprayProgram
        fields = ["name", "tank_mix", "method", "applicator", "blocks", "beds", "crops", "water_mode",
                  "gal_per_100ft", "fixed_gal", "start_date", "due_time", "repeat", "until", "until_first_frost",
                  "assignee", "justified_by", "notes", "active"]
        widgets = {"blocks": forms.CheckboxSelectMultiple, "beds": forms.CheckboxSelectMultiple,
                   "crops": forms.CheckboxSelectMultiple, "water_mode": forms.RadioSelect,
                   "notes": forms.Textarea(attrs={"rows": 3})}

    SCHEDULE_FIELDS = {"start_date", "repeat", "until", "until_first_frost", "active"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.farm is not None:
            from garden.models import Planting
            self.fields["beds"].queryset = self.fields["beds"].queryset.filter(active=True)
            # crops this farm grows (any year), not the whole Core list
            planted = Planting.objects.for_farm(self.farm).values_list("crop_id", flat=True)
            self.fields["crops"].queryset = self.fields["crops"].queryset.filter(pk__in=planted)
        self.fields["crops"].help_text = ("Beds where the crop is planted that year — worked out on each spray date. "
                                          "Only crops with a planting on this farm are listed.")

    def clean(self):
        data = super().clean()
        if not (data.get("beds") or data.get("blocks") or data.get("crops")):
            raise forms.ValidationError("Choose what to spray: beds, blocks and/or crops.")
        if data.get("water_mode") == SprayProgram.Water.FIXED and not data.get("fixed_gal"):
            self.add_error("fixed_gal", "How many gallons each time?")
        until, start = data.get("until"), data.get("start_date")
        if until and start and until < start:
            self.add_error("until", "The series can't end before it starts.")
        return data


class RecordSprayForm(forms.Form):
    """What was actually applied: prefilled with the plan, one amount per tank-mix line (g or mL)."""
    date = forms.DateField()
    gallons = forms.DecimalField(min_value=0, decimal_places=2, label="Gallons of spray applied")
    weather = forms.CharField(required=False, max_length=200,
                              help_text="Foliar sprays work best under 80 °F, with low wind and humidity above 50%.")
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))

    def __init__(self, *args, plan=None, farm=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.plan_lines = list(plan.lines) if plan else []
        for ln in self.plan_lines:
            unit = "g" if ln.unit_kind == "mass" else "mL"
            self.fields[f"line_{ln.index}"] = forms.DecimalField(
                required=False, min_value=0, decimal_places=3, label=f"{ln.name} ({unit})",
                initial=round(ln.total, 1), help_text=f"Plan: {ln.total_text()} at {ln.rate}")
            if ln.kind == "stock":
                from django.db.models import Q
                qs = (RecipeBatch.objects.for_farm(farm)
                      .filter(Q(recipe=ln.recipe) | Q(recipe__copied_from=ln.recipe) |
                              Q(recipe=ln.recipe.copied_from_id or 0), remaining_ml__gt=0).order_by("made_on"))
                self.fields[f"batch_{ln.index}"] = forms.ModelChoiceField(
                    qs, required=False, label=f"…from batch", empty_label="Oldest ready batch with enough left")
        style_widgets(self)

    def actuals(self):
        return {ln.index: self.cleaned_data.get(f"line_{ln.index}") or 0 for ln in self.plan_lines}

    def batches(self):
        return {ln.index: self.cleaned_data[f"batch_{ln.index}"] for ln in self.plan_lines
                if self.cleaned_data.get(f"batch_{ln.index}")}
