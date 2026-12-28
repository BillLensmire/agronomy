"""Reminder sequences: build them (managers), use them on a start date with a live preview (helpers+)."""
from datetime import date

from django import forms
from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone

from accounts.models import Role
from accounts.permissions import farm_role
from core.crud import FarmModelForm, style_widgets

from . import sequences
from .models import ReminderSequence, SequenceStep, Task, area_choices


class SequenceForm(FarmModelForm):
    class Meta:
        model = ReminderSequence
        fields = ["name", "area", "assignee", "lead_title", "bed", "block", "lead_time", "lead_sunrise", "notify_2h", "notify_1h", "notify_15m", "notes"]
        labels = {"lead_title": "Lead reminder", "lead_time": "Lead time", "area": "Board"}
        widgets = {"notes": forms.Textarea(attrs={"rows": 3}), "lead_sunrise": forms.HiddenInput()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["lead_time"].required = False
        self.fields["lead_time"].widget.attrs["class"] = "js-timepick"
        if self.farm:
            self.fields["area"].widget = forms.Select(choices=area_choices(self.farm))
            self.fields["area"].widget.attrs.update(self.fields["name"].widget.attrs)
        style_widgets(self)

    def clean(self):
        data = super().clean()
        if data.get("bed") and data.get("block"):
            self.add_error("block", "Pick a bed or a block, not both.")
        if data.get("lead_sunrise"):
            data["lead_time"] = None
        elif not data.get("lead_time") and "lead_time" not in self.errors:
            self.add_error("lead_time", "Pick a time.")
        return data

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        dup = ReminderSequence.objects.for_farm(self.farm).filter(name__iexact=name).exclude(pk=self.instance.pk)
        if dup.exists():
            raise forms.ValidationError("You already have a sequence with this name.")
        return name


class StepForm(forms.ModelForm):
    class Meta:
        model = SequenceStep
        fields = ["position", "title", "delta_value", "delta_unit", "start_time", "sunrise", "notify_2h", "notify_1h",
                  "notify_15m"]
        widgets = {"delta_value": forms.NumberInput(attrs={"min": 1, "step": 1}),
                   "start_time": forms.TimeInput(attrs={"type": "time", "class": "js-timepick"}, format="%H:%M"),
                   "sunrise": forms.HiddenInput(), "position": forms.HiddenInput()}
        labels = {"delta_value": "How many", "delta_unit": "Unit", "start_time": "Time"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["position"].required = False  # set by the page from the row order

    def clean_delta_value(self):
        v = self.cleaned_data["delta_value"]
        if v is None or v < 1:
            raise forms.ValidationError("Must be 1 or more.")
        return v


StepFormSet = forms.inlineformset_factory(ReminderSequence, SequenceStep, form=StepForm, extra=0, min_num=1,
                                          validate_min=True, can_delete=True)


def _seq(request, pk) -> ReminderSequence:
    s = ReminderSequence.objects.for_farm(request.farm).filter(pk=pk).prefetch_related("followers").first()
    if s is None:
        raise Http404
    return s


@farm_role(Role.VIEWER)
def sequence_list(request, farm):
    rows = ReminderSequence.objects.for_farm(request.farm).prefetch_related("followers")
    return render(request, "planner/sequences.html", {"rows": rows})


@farm_role(Role.MANAGER)
def sequence_edit(request, farm, pk=None):
    seq = _seq(request, pk) if pk else None
    form = SequenceForm(request.POST or None, instance=seq, farm=request.farm)
    formset = StepFormSet(request.POST or None, instance=seq, prefix="steps")
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            obj = form.save(commit=False)
            obj.farm = request.farm
            obj.save()
            formset.instance = obj
            formset.save()
        messages.success(request, "Sequence saved.")
        return redirect(f"{request.farm.base_url}planner/sequences/")
    return render(request, "planner/sequence_form.html", {
        "form": form, "formset": formset, "seq": seq, "located": sequences.has_location(request.farm)})


@farm_role(Role.MANAGER)
def sequence_delete(request, farm, pk):
    seq = _seq(request, pk)
    if request.method == "POST":
        seq.delete()
        messages.success(request, "Sequence deleted. Reminders already created from it are kept.")
        return redirect(f"{request.farm.base_url}planner/sequences/")
    return render(request, "core/confirm_delete.html", {"obj": seq, "what": "Sequence",
                                                        "cancel": f"{request.farm.base_url}planner/sequences/"})


def _sun_note(seq):
    """True when the sequence uses sunrise but the farm has no location, so the times are a 6:00 stand-in."""
    return {"no_location": sequences.uses_sunrise(seq) and not sequences.has_location(seq.farm)}


def _parse_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


@farm_role(Role.HELPER)
def sequence_preview(request, farm, pk):
    seq = _seq(request, pk)
    base = _parse_date(request.GET.get("base_date"))
    return render(request, "planner/_sequence_preview.html", {
        "steps": sequences.resolve(seq, base) if base else None, "seq": seq, **_sun_note(seq)})


class UseForm(forms.Form):
    base_date = forms.DateField(label="Start date", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    area = forms.ChoiceField(label="Board")
    visibility = forms.ChoiceField(choices=Task.Visibility.choices, label="Visible to")
    assignee = forms.ModelChoiceField(None, required=False, label="Assign to")

    def __init__(self, *args, farm, **kwargs):
        super().__init__(*args, **kwargs)
        from accounts.models import User
        self.fields["area"].choices = area_choices(farm)
        self.fields["assignee"].queryset = User.objects.filter(memberships__farm=farm, is_superuser=False)
        style_widgets(self)


@farm_role(Role.HELPER)
def sequence_use(request, farm, pk):
    seq = _seq(request, pk)
    initial = {"base_date": timezone.localdate(), "area": seq.area, "assignee": seq.assignee_id,
               "visibility": Task.Visibility.PRIVATE if seq.area == "personal" else Task.Visibility.FARM}
    form = UseForm(request.POST or None, farm=request.farm, initial=initial)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        made = sequences.instantiate(seq, d["base_date"], request.user, area=d["area"],
                                     visibility=d["visibility"], assignee=d["assignee"])
        messages.success(request, f"{len(made)} reminders created from “{seq.name}”.")
        return redirect(f"{request.farm.base_url}reminders/")
    base = form["base_date"].value() if request.method == "POST" else initial["base_date"]
    base = base if isinstance(base, date) else _parse_date(base)
    return render(request, "planner/sequence_use.html", {
        "seq": seq, "form": form, "steps": sequences.resolve(seq, base) if base else None, **_sun_note(seq)})
