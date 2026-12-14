"""A day of the year with no year ("Jun 10"), for things that repeat every season such as a perennial's harvest
window. Stored as a small integer MMDD (610 = June 10) so it sorts and compares naturally."""
import calendar
import re
from datetime import date

from django import forms
from django.core.exceptions import ValidationError
from django.db import models

MONTHS = [(i, calendar.month_abbr[i]) for i in range(1, 13)]
_NAMES = {calendar.month_name[i].lower(): i for i in range(1, 13)} | {calendar.month_abbr[i].lower(): i for i in range(1, 13)}


def is_valid(month: int, day: int) -> bool:
    return 1 <= month <= 12 and 1 <= day <= calendar.monthrange(2024, month)[1]  # 2024: allow Feb 29


def split(value: int) -> tuple[int, int]:
    return divmod(int(value), 100)


def fmt(value) -> str:
    """610 → 'Jun 10' ('' for None)."""
    if value is None:
        return ""
    m, d = split(value)
    return f"{calendar.month_abbr[m]} {d}"


def fmt_range(start, end) -> str:
    return f"{fmt(start)} – {fmt(end)}" if start is not None and end is not None else ""


def parse(text) -> int | None:
    """'Jun 10', 'June 10', '6/10', '06-10' → 610. None/'' → None. Raises ValueError otherwise."""
    if text is None or str(text).strip() == "":
        return None
    s = str(text).strip().lower()
    m = re.fullmatch(r"([a-z]+)\.?\s+(\d{1,2})", s)
    if m and m.group(1) in _NAMES:
        month, day = _NAMES[m.group(1)], int(m.group(2))
    else:
        m = re.fullmatch(r"(\d{1,2})\s*[/-]\s*(\d{1,2})", s)
        if not m:
            raise ValueError(f"Not a month and day: {text!r}")
        month, day = int(m.group(1)), int(m.group(2))
    if not is_valid(month, day):
        raise ValueError(f"No such day: {text!r}")
    return month * 100 + day


def on(value: int, year: int) -> date:
    """The date in `year` (Feb 29 becomes Feb 28 outside leap years)."""
    m, d = split(value)
    return date(year, m, min(d, calendar.monthrange(year, m)[1]))


def _validate(value):
    if value is not None and not is_valid(*split(value)):
        raise ValidationError("Not a valid month and day.")


class MonthDayWidget(forms.MultiWidget):
    template_name = "core/widgets/monthday.html"

    def __init__(self, attrs=None):
        super().__init__([forms.Select(choices=[("", "Month")] + MONTHS),
                          forms.NumberInput(attrs={"min": 1, "max": 31, "placeholder": "Day", "inputmode": "numeric"})],
                         attrs)

    def decompress(self, value):
        if value in (None, ""):
            return [None, None]
        if isinstance(value, str):
            value = parse(value)
        return list(split(value))


class MonthDayFormField(forms.MultiValueField):
    widget = MonthDayWidget

    def __init__(self, *, required=False, **kwargs):
        for k in ("max_length", "min_value", "max_value", "step_size"):
            kwargs.pop(k, None)
        fields = (forms.TypedChoiceField(choices=MONTHS, coerce=int, required=False),
                  forms.IntegerField(min_value=1, max_value=31, required=False))
        super().__init__(fields, required=required, require_all_fields=False, **kwargs)

    def compress(self, data_list):
        if not data_list or all(v in (None, "") for v in data_list):
            return None
        month, day = (list(data_list) + [None, None])[:2]
        if month in (None, "") or day in (None, ""):
            raise ValidationError("Give both a month and a day.")
        month, day = int(month), int(day)
        if not is_valid(month, day):
            raise ValidationError(f"{calendar.month_name[month]} has no day {day}.")
        return month * 100 + day


class MonthDayField(models.PositiveSmallIntegerField):
    description = "Month and day (no year)"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.validators.append(_validate)

    def formfield(self, **kwargs):
        return models.Field.formfield(self, **{"form_class": MonthDayFormField, **kwargs})
