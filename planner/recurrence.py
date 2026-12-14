"""Repeat rules — the same choices as U-Pick Manager's RepeatOptions, computed with relativedelta
(so e.g. 'monthly' from Jan 31 lands on Feb 28, and nth-weekday rules are exact)."""
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

_ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4}
_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

_choices = [
    ("none", "None"), ("daily", "Daily"), ("every_other_day", "Every Other Day"),
    ("every_third_day", "Every Third Day"), ("every_tenth_day", "Every Tenth Day"), ("weekly", "Weekly"),
    ("bi_weekly", "Bi-Weekly"), ("weekdays", "Weekdays"), ("weekends", "Weekends"), ("monthly", "Monthly"),
    ("yearly", "Yearly"),
]
for o in _ORD:
    for d in ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"):
        _choices.append((f"{o}_{d}_of_month", f"{o.title()} {d.title()} of Month"))

REPEAT_CHOICES = list(_choices)


def nth_weekday(year: int, month: int, n: int, weekday: int) -> date:
    first = date(year, month, 1)
    d = first + timedelta(days=(weekday - first.weekday()) % 7) + timedelta(weeks=n - 1)
    if d.month != month:  # (n never exceeds 4, but stay safe)
        d -= timedelta(weeks=1)
    return d


def next_date(current: date, rule: str) -> date | None:
    """The next due date after `current` for `rule`, or None for no repeat."""
    if not current or not rule or rule == "none":
        return None
    simple = {"daily": 1, "every_other_day": 2, "every_third_day": 3, "every_tenth_day": 10,
              "weekly": 7, "bi_weekly": 14}
    if rule in simple:
        return current + timedelta(days=simple[rule])
    if rule == "monthly":
        return current + relativedelta(months=1)
    if rule == "yearly":
        return current + relativedelta(years=1)
    if rule == "weekdays":
        d = current + timedelta(days=1)
        while d.weekday() >= 5:
            d += timedelta(days=1)
        return d
    if rule == "weekends":
        d = current + timedelta(days=1)
        while d.weekday() < 5:
            d += timedelta(days=1)
        return d
    parts = rule.split("_")
    if len(parts) == 4 and parts[2] == "of" and parts[0] in _ORD and parts[1] in _DAYS:
        n, wd = _ORD[parts[0]], _DAYS.index(parts[1])
        this_month = nth_weekday(current.year, current.month, n, wd)
        if this_month > current:
            return this_month
        nxt = current.replace(day=1) + relativedelta(months=1)
        return nth_weekday(nxt.year, nxt.month, n, wd)
    return None


def label(rule: str) -> str:
    return dict(_choices).get(rule, "")



def occurrences(start: date, rule: str, until: date, since: date, limit: int = 400) -> list[date]:
    """Dates after `start` (the task's own date) that the rule lands on up to `until`, from `since` on."""
    out, d = [], start
    for _ in range(limit * 4):
        d = next_date(d, rule)
        if d is None or d > until or len(out) >= limit:
            break
        if d >= since:
            out.append(d)
    return out
