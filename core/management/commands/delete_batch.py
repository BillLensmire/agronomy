"""Remove every row tagged with an import batch (seeded or imported content you don't want)."""
from django.apps import apps
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import ProtectedError

# Delete dependants first so PROTECT foreign keys don't block.
ORDER = ["inputs.Application", "inputs.RecipeBatch", "inputs.TankMix", "inputs.Recipe", "inputs.Material",
         "inputs.Supplier", "garden.Variety", "garden.Crop", "library.Item", "planner.Task"]


def batch_models():
    found = [m for m in apps.get_models() if any(f.name == "import_batch" for f in m._meta.fields)]
    ordered = [apps.get_model(n) for n in ORDER]
    return ordered + [m for m in found if m not in ordered]


def list_batches():
    out = {}
    for m in batch_models():
        for b in m.objects.exclude(import_batch="").values_list("import_batch", flat=True).distinct():
            out.setdefault(b, {})[m._meta.label] = m.objects.filter(import_batch=b).count()
    return out


def delete_batch(batch: str) -> tuple[dict, list]:
    deleted, blocked = {}, []
    for m in batch_models():
        for obj in m.objects.filter(import_batch=batch):
            try:
                with transaction.atomic():
                    obj.delete()
                deleted[m._meta.label] = deleted.get(m._meta.label, 0) + 1
            except ProtectedError:
                blocked.append(f"{m._meta.label}: {obj} (still used by farm records)")
    return deleted, blocked


class Command(BaseCommand):
    help = "Delete all rows from one seed/import batch. Without a batch name, lists the batches."

    def add_arguments(self, parser):
        parser.add_argument("batch", nargs="?")
        parser.add_argument("--yes", action="store_true", help="Don't ask for confirmation")

    def handle(self, *args, batch=None, yes=False, **opts):
        batches = list_batches()
        if not batch:
            for b, counts in batches.items():
                self.stdout.write(f"{b}: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
            if not batches:
                self.stdout.write("No batches.")
            return
        if batch not in batches:
            self.stdout.write(f"No rows with batch '{batch}'.")
            return
        self.stdout.write(f"{batch}: " + ", ".join(f"{k} {v}" for k, v in batches[batch].items()))
        if not yes and input("Delete all of these? [y/N] ").lower() != "y":
            return
        deleted, blocked = delete_batch(batch)
        for k, v in deleted.items():
            self.stdout.write(f"  deleted {v} {k}")
        for b in blocked:
            self.stdout.write(self.style.WARNING(f"  kept {b}"))
