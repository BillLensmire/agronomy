"""Stock movements and reorder alerts.

Purchases add to inventory; applications of a material and batches made from a recipe draw it down. When an item
falls to its reorder level a reminder ("Reorder …") lands on the General board and the farm's owners and managers
get a phone/email alert. The alert fires once per dip: restocking above the level clears it (and completes the
reminder), so the next dip alerts again. An hourly sweep catches changes made outside these paths.
"""
import logging
from decimal import Decimal

from django.db import models, transaction
from django.utils import timezone

from core.jobs import periodic

from . import units

log = logging.getLogger("inputs.reorder")


def adjust(farm, material, qty, unit, sign: int) -> None:
    """Add (sign=+1) or remove (−1) stock of a material the farm tracks. Untracked materials are ignored:
    nothing is created, because a farm that never bought something has nothing to run out of."""
    from .models import InventoryItem
    if not qty or material is None:
        return
    inv = InventoryItem.objects.filter(farm=farm, material=material).first()
    if inv is None:
        return
    try:
        q = units.convert(Decimal(str(qty)), unit, inv.unit)
    except ValueError:
        log.info("Cannot convert %s %s to %s for %s; stock not adjusted", qty, unit, inv.unit, material)
        return
    InventoryItem.objects.filter(pk=inv.pk).update(on_hand=models.F("on_hand") + sign * q)
    inv.refresh_from_db()
    sync(inv)


def _staff(farm):
    from accounts.models import Membership, Role
    return [m.user for m in Membership.objects.filter(farm=farm, role__in=[Role.OWNER, Role.MANAGER],
                                                      user__is_active=True).select_related("user")]


def last_purchase(item):
    from .models import PurchaseLine
    return (PurchaseLine.objects.filter(purchase__farm=item.farm, material=item.material)
            .select_related("purchase__supplier").order_by("-purchase__date", "-pk").first())


def _open_tasks(item):
    from django.contrib.contenttypes.models import ContentType

    from planner.models import Task
    return Task.objects.filter(farm=item.farm, source_type=ContentType.objects.get_for_model(item),
                               source_id=item.pk, source_key="reorder", completed=False)


def sync(item, notify: bool = True) -> str:
    """Raise or clear the item's reorder alert. Returns 'alerted', 'cleared' or ''."""
    from planner.models import Area, Task
    from .models import InventoryItem
    if item.low and not item.reorder_alerted:
        with transaction.atomic():
            if InventoryItem.objects.filter(pk=item.pk, reorder_alerted=False).update(reorder_alerted=True) == 0:
                return ""  # someone else just did it
            item.reorder_alerted = True
            left = f"{item.on_hand.normalize():f} {item.unit}"
            notes = [f"On hand: **{left}** (reorder at {item.reorder_at.normalize():f} {item.unit})."]
            lp = last_purchase(item)
            if lp:
                notes.append(f"Last bought {lp.purchase.date:%b %-d, %Y}"
                             + (f" from {lp.purchase.supplier}" if lp.purchase.supplier_id else "")
                             + f": {lp.quantity.normalize():f} {lp.unit} for ${lp.total_cost}.")
            Task.objects.create(farm=item.farm, title=f"Reorder {item.material.name}", notes="\n\n".join(notes),
                                area=Area.GENERAL, due_date=timezone.localdate(), priority=Task.Priority.HIGH,
                                source=item, source_key="reorder")
        if notify:
            from core.notify import notify_later
            url = f"{item.farm.base_url}inputs/inventory/"
            for user in _staff(item.farm):
                transaction.on_commit(lambda u=user: notify_later(
                    u, f"📦 Low: {item.material.name}", f"{left} left · {item.farm.name}", url,
                    tag=f"reorder-{item.pk}"))
        return "alerted"
    if not item.low and item.reorder_alerted:
        InventoryItem.objects.filter(pk=item.pk).update(reorder_alerted=False)
        item.reorder_alerted = False
        _open_tasks(item).update(completed=True, completed_at=timezone.now(), status=Task.Status.DONE)
        return "cleared"
    return ""


@periodic(3600)
def sweep() -> int:
    """Backstop for stock changed by hand in the admin or by bulk tools."""
    from .models import InventoryItem
    n = 0
    for item in InventoryItem.objects.filter(reorder_at__isnull=False).select_related("material", "farm"):
        n += bool(sync(item))
    for item in InventoryItem.objects.filter(reorder_at__isnull=True, reorder_alerted=True).select_related("farm"):
        n += bool(sync(item))
    return n
