import json
import re
from decimal import Decimal, InvalidOperation

from django import forms

from core.crud import FarmModelForm

from .models import Crop, LabTest, Observation, Planting, Variety


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput(attrs={"accept": "image/*", "capture": "environment"}))
        kwargs.setdefault("required", False)
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single = super().clean
        if isinstance(data, (list, tuple)):
            return [single(d, initial) for d in data]
        return [single(data, initial)] if data else []


class ObservationForm(FarmModelForm):
    new_photos = MultipleFileField(label="Photos", help_text="Take or choose photos (optional)")

    class Meta:
        model = Observation
        fields = ["bed", "planting", "date", "pyramid_level", "vigor", "pest_pressure", "disease_pressure",
                  "weed_pressure", "pests_seen", "diseases_seen", "notes", "new_photos"]


def parse_values(text: str) -> dict:
    """Accept JSON, or simple lines like 'pH: 6.4' / 'Ca ppm = 1800'."""
    text = (text or "").strip()
    if not text:
        return {}
    if text.startswith("{"):
        return json.loads(text)
    out = {}
    for line in text.splitlines():
        m = re.match(r"\s*([^:=]+?)\s*[:=]\s*(.+?)\s*$", line)
        if not m:
            continue
        key, val = m.group(1), m.group(2)
        try:
            out[key] = float(Decimal(val.replace(",", "")))
        except InvalidOperation:
            out[key] = val
    return out


class LabTestForm(FarmModelForm):
    values_text = forms.CharField(
        label="Results", required=False, widget=forms.Textarea(attrs={"rows": 10}),
        help_text="One per line, e.g. <code>pH: 6.4</code>, <code>CEC: 12.1</code>, <code>Ca ppm: 1800</code>, "
                  "<code>Ca sat %: 68</code>, <code>Brix: 8</code>. Or attach the lab's PDF and press <b>Interpret with AI</b> after saving: the agronomist reads the values for you.")
    report_upload = forms.FileField(label="Lab report (PDF/photo)", required=False)

    class Meta:
        model = LabTest
        fields = ["type", "lab", "sample_date", "beds", "planting", "leaf", "values_text", "report_upload",
                  "interpretation"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.values:
            self.fields["values_text"].initial = "\n".join(f"{k}: {v}" for k, v in self.instance.values.items())

    def clean_values_text(self):
        try:
            return parse_values(self.cleaned_data["values_text"])
        except (ValueError, json.JSONDecodeError) as exc:
            raise forms.ValidationError(f"Could not read the results: {exc}")

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.values = self.cleaned_data.get("values_text") or {}
        if commit:
            obj.save()
            self.save_m2m()
        return obj


class CropForm(FarmModelForm):
    """Annual-only and perennial-only fields show or hide with the life cycle."""
    class Meta:
        model = Crop
        fields = ["name", "category", "family", "life_cycle", "life_years", "years_to_first_harvest",
                  "harvest_start", "harvest_end", "harvest2_start", "harvest2_end",
                  "start_indoors_wk", "transplant_wk", "direct_sow_wk", "last_sow_wk_before_fall_frost",
                  "days_to_maturity", "rows_per_bed", "in_row_spacing_in", "succession_days", "frost_tolerant",
                  "brix_poor", "brix_excellent", "notes"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in Crop.PERENNIAL_ONLY:
            self.fields[name].show_if = f"life_cycle={Crop.LifeCycle.PERENNIAL}"
        for name in Crop.ANNUAL_ONLY:
            self.fields[name].show_if = f"life_cycle!={Crop.LifeCycle.PERENNIAL}"


class VarietyForm(FarmModelForm):
    """Days to maturity for annual crops; life and harvest windows for perennial ones."""
    class Meta:
        model = Variety
        fields = ["crop", "name", "days_to_maturity", "life_years", "harvest_start", "harvest_end",
                  "harvest2_start", "harvest2_end", "supplier", "notes"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        crops = self.fields["crop"].queryset
        ids = ",".join(str(pk) for pk in crops.filter(life_cycle=Crop.LifeCycle.PERENNIAL).values_list("pk", flat=True))
        ids = ids or "none"
        self.fields["days_to_maturity"].show_if = f"crop!={ids}"
        for name in ("life_years",) + Variety.WINDOW_FIELDS:
            self.fields[name].show_if = f"crop={ids}"
        self.fields["harvest_start"].help_text = "Blank = the crop's harvest window"


class PlantingForm(FarmModelForm):
    fill_dates = forms.BooleanField(required=False, initial=True,
                                    label="Fill empty dates from the crop calendar and this farm's frost dates")

    class Meta:
        model = Planting
        fields = ["bed", "crop", "variety", "year", "status", "start_indoors_date", "sow_date", "transplant_date",
                  "first_harvest_date", "end_date", "bed_feet", "rows", "spacing_in", "make_reminders", "notes",
                  "fill_dates"]

    def save(self, commit=True):
        obj = super().save(commit=False)
        if self.cleaned_data.get("fill_dates") and obj.crop_id and self.farm:
            w = obj.crop.windows(self.farm, obj.year)
            if obj.crop.start_indoors_wk is not None and not obj.start_indoors_date:
                obj.start_indoors_date = w.get("start_indoors")
            if obj.crop.transplant_wk is not None and not obj.transplant_date:
                obj.transplant_date = w.get("transplant")
            if obj.crop.direct_sow_wk is not None and not obj.sow_date and obj.crop.transplant_wk is None:
                obj.sow_date = w.get("direct_sow")
            if obj.crop.is_perennial:
                # First harvest = the window opening in the first harvest year (not days to maturity).
                if not obj.first_harvest_date:
                    dates = obj.harvest_dates(obj.first_harvest_year)
                    if dates:
                        obj.first_harvest_date = dates[0][0]
            else:
                start = obj.transplant_date or obj.sow_date
                dtm = (obj.variety.days_to_maturity if obj.variety_id and obj.variety.days_to_maturity
                       else obj.crop.days_to_maturity)
                if start and dtm and not obj.first_harvest_date:
                    from datetime import timedelta
                    obj.first_harvest_date = start + timedelta(days=dtm)
            if not obj.rows and obj.crop.rows_per_bed:
                obj.rows = obj.crop.rows_per_bed
            if not obj.spacing_in and obj.crop.in_row_spacing_in:
                obj.spacing_in = obj.crop.in_row_spacing_in
        if commit:
            obj.save()
            self.save_m2m()
        return obj


class BulkBedsForm(forms.Form):
    block = forms.ModelChoiceField(queryset=None, required=False)
    prefix = forms.CharField(max_length=10, initial="A-", help_text="Names become A-01, A-02, …")
    start = forms.IntegerField(min_value=0, initial=1)
    count = forms.IntegerField(min_value=1, max_value=200, initial=10)
    length_ft = forms.DecimalField(max_digits=6, decimal_places=1, initial=Decimal("50"))
    width_in = forms.IntegerField(min_value=6, max_value=120, initial=30)

    def __init__(self, *args, farm=None, **kwargs):
        super().__init__(*args, **kwargs)
        from .models import Block
        self.fields["block"].queryset = Block.objects.for_farm(farm)

