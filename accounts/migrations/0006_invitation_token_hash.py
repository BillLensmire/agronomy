import hashlib

from django.db import migrations, models


def hash_existing(apps, schema_editor):
    """Open invitations keep working: their emailed token becomes its own hash, and the raw value is dropped."""
    Invitation = apps.get_model("accounts", "Invitation")
    for inv in Invitation.objects.all():
        inv.token_hash = hashlib.sha256(inv.token.encode()).hexdigest()
        inv.save(update_fields=["token_hash"])


class Migration(migrations.Migration):
    dependencies = [("accounts", "0005_loginfailure")]

    operations = [
        migrations.AddField("invitation", "token_hash", models.CharField(max_length=64, null=True, editable=False)),
        migrations.RunPython(hash_existing, migrations.RunPython.noop),
        migrations.RemoveField("invitation", "token"),
        migrations.AlterField("invitation", "token_hash",
                              models.CharField(max_length=64, unique=True, editable=False)),
    ]
