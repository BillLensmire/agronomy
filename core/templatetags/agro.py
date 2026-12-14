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
