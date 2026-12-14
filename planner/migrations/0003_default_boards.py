"""Give every existing farm its default boards (new farms get them when they are created)."""
from django.db import migrations

DEFAULT_BOARDS = [("Soil", "soil", "#8d5a2b"), ("Crops", "crops", "#2f8f4f"), ("Pest & Weed", "pest", "#c0392b"),
                  ("General", "general", "#5b6b78")]


def forwards(apps, schema_editor):
    Farm = apps.get_model("accounts", "Farm")
    Board = apps.get_model("planner", "Board")
    for farm in Farm.objects.all():
        for i, (name, area, color) in enumerate(DEFAULT_BOARDS):
            Board.objects.get_or_create(farm=farm, area=area, defaults={"name": name, "sort": i, "color": color})


class Migration(migrations.Migration):
    dependencies = [("planner", "0002_task_repeat_until_tasktemplate_digestlog_and_more"),
                    ("accounts", "0002_membership_daily_digest")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
