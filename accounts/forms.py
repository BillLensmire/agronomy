from django import forms
from django.contrib.auth.password_validation import validate_password

from .models import Farm, Role, User


class FarmForm(forms.ModelForm):
    anthropic_key = forms.CharField(
        required=False, widget=forms.PasswordInput(render_value=False),
        help_text="Your farm's own Anthropic API key (starts with sk-ant-). Stored encrypted. "
                  "Leave blank to keep the current key.")
    clear_anthropic_key = forms.BooleanField(required=False, label="Remove the stored key")

    class Meta:
        model = Farm
        fields = ["name", "color", "zip_code", "latitude", "longitude", "timezone", "hardiness_zone",
                  "last_frost", "first_frost", "default_bed_width_in", "notes"]
        widgets = {"last_frost": forms.DateInput(attrs={"type": "date"}),
                   "first_frost": forms.DateInput(attrs={"type": "date"}),
                   "color": forms.TextInput(attrs={"type": "color"}),
                   "notes": forms.Textarea(attrs={"rows": 3})}

    def save(self, commit=True):
        farm = super().save(commit=False)
        if self.cleaned_data.get("clear_anthropic_key"):
            farm.anthropic_key_enc = ""
        elif self.cleaned_data.get("anthropic_key"):
            farm.set_anthropic_key(self.cleaned_data["anthropic_key"])
        if commit:
            farm.save()
        return farm


class NewFarmForm(forms.ModelForm):
    """Creates the farm only. Its owner is invited afterwards from the farm's Users page."""

    class Meta:
        model = Farm
        fields = ["name", "zip_code", "hardiness_zone", "last_frost", "first_frost"]
        widgets = {"last_frost": forms.DateInput(attrs={"type": "date"}),
                   "first_frost": forms.DateInput(attrs={"type": "date"})}


class InviteForm(forms.Form):
    email = forms.EmailField()
    role = forms.ChoiceField(choices=Role.choices, initial=Role.HELPER)
    send_now = forms.BooleanField(required=False, initial=True, label="Email the invitation now",
                                  help_text="Untick to only create the link; you can send it (or copy it) later.")


class AcceptInviteForm(forms.Form):
    display_name = forms.CharField(max_length=120, label="Your name")
    password1 = forms.CharField(widget=forms.PasswordInput, label="Password")
    password2 = forms.CharField(widget=forms.PasswordInput, label="Password again")

    def clean(self):
        data = super().clean()
        if data.get("password1") != data.get("password2"):
            raise forms.ValidationError("The two passwords differ.")
        if data.get("password1"):
            validate_password(data["password1"])
        return data


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["display_name", "email", "alert_push", "alert_email"]
