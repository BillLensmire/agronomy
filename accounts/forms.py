from django import forms

from .models import Farm, Role, User, normalize_username, validate_username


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


def _clean_free_username(value):
    value = normalize_username(value)
    validate_username(value)
    if User.objects.filter(username=value).exists():
        raise forms.ValidationError("That username is taken. Please choose another.")
    return value


class LoginRequestForm(forms.Form):
    username = forms.CharField(max_length=254, label="Username")


class LoginCodeForm(forms.Form):
    username = forms.CharField(max_length=254, label="Username")
    code = forms.CharField(max_length=20, label="Code from the email")


class AcceptInviteForm(forms.Form):
    display_name = forms.CharField(max_length=120, label="Your name")
    username = forms.CharField(max_length=30, label="Choose a username",
                               help_text="3 to 30 letters, digits, dots, dashes or underscores. You sign in with it, "
                                         "and can't change it later.")

    def clean_username(self):
        return _clean_free_username(self.cleaned_data["username"])


class ChooseUsernameForm(forms.Form):
    username = forms.CharField(max_length=30, label="Choose a username",
                               help_text="3 to 30 letters, digits, dots, dashes or underscores. You sign in with it, "
                                         "and can't change it later.")

    def clean_username(self):
        return _clean_free_username(self.cleaned_data["username"])


class EmailChangeForm(forms.Form):
    email = forms.EmailField(label="New email address")

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exclude(pk=self.user.pk).exists():
            raise forms.ValidationError("That address belongs to another account.")
        return email


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["display_name", "alert_push", "alert_email"]
