import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

import accounts.models


def clear_usernames(apps, schema_editor):
    """Until now `username` just repeated the email. Each person chooses a real one at their first link sign-in."""
    apps.get_model("accounts", "User").objects.update(username=None)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0006_invitation_token_hash")]

    operations = [
        migrations.AlterField("user", "username", models.CharField(max_length=150, unique=True, null=True, blank=True)),
        migrations.RunPython(clear_usernames, migrations.RunPython.noop),
        migrations.AlterField("user", "username", models.CharField(
            blank=True, null=True, max_length=30, unique=True, validators=[accounts.models.validate_username],
            help_text="3 to 30 letters, digits, dots, dashes or underscores. Cannot be changed later.")),
        migrations.CreateModel("LoginLink", [
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("token_hash", models.CharField(editable=False, max_length=64, unique=True)),
            ("created", models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
            ("expires", models.DateTimeField(default=accounts.models._link_expiry)),
            ("used_at", models.DateTimeField(blank=True, null=True)),
            ("ip", models.GenericIPAddressField(blank=True, null=True)),
            ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="login_links",
                                       to=settings.AUTH_USER_MODEL)),
        ]),
    ]
