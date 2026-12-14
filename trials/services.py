"""Trial-end reminders on the planner: one open task on the end date until the trial is concluded."""
from django.contrib.contenttypes.models import ContentType

from planner.models import Area, Task
from planner.services import _upsert_auto


def sync_trial(trial) -> None:
    due = trial.end_date if (trial.end_date and not trial.outcome) else None
    _upsert_auto(trial, "end", trial.farm, f"Trial ends: {trial.name} — review the results and conclude", due, Area.CROPS,
                 notes="Open the trial, check the numbers against the control beds, and record what worked.")


def drop_trial_tasks(trial) -> None:
    Task.objects.filter(farm=trial.farm, source_type=ContentType.objects.get_for_model(trial), source_id=trial.pk).delete()
