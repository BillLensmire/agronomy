from decimal import Decimal

from core.markdown import render as render_markdown
from django import template
from django.utils.safestring import mark_safe

register = template.Library()


@register.filter
def get(d, key):
    try:
        return d.get(key)
    except AttributeError:
        return None


@register.filter
def md(text):
    return mark_safe(render_markdown(text))


@register.filter
def money(v):
    if v in (None, ""):
        return "—"
    v = Decimal(str(v))
    return f"${v:,.2f}" if abs(v) >= Decimal("0.1") or v == 0 else f"${v:,.4f}"


@register.filter
def num(v, places=1):
    if v in (None, ""):
        return "—"
    return f"{float(v):,.{int(places)}f}"


@register.filter
def pct_ok(finding):
    return "ok" if finding.ok else "bad"


@register.filter
def field(form, name):
    """form|field:"name" — the bound field, or None if the form has no such field."""
    try:
        return form[name]
    except KeyError:
        return None


# ---- privacy: only a superuser sees everyone's email address and superuser accounts --------------------------
import re as _re

_EMAIL = _re.compile(r"([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")


def mask_emails(text, viewer):
    """Full text for a superuser; otherwise every email address becomes j***@domain."""
    if text is None or getattr(viewer, "is_superuser", False):
        return text
    return _EMAIL.sub(lambda m: f"{m.group(1)}***@{m.group(2)}", str(text))


def person_name(person, viewer):
    """A person's name; superuser accounts show as 'Administrator' to everyone who is not a superuser."""
    if person is None:
        return ""
    if person.is_superuser and not getattr(viewer, "is_superuser", False):
        return "Administrator"
    return person.name


@register.filter
def mask_email(text, viewer):
    return mask_emails(text, viewer)


@register.filter
def person(person_obj, viewer):
    return person_name(person_obj, viewer)
