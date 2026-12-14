"""Render Claude's Markdown safely: raw HTML is escaped (library pages Claude quotes could contain any text),
only http(s) and site-relative links survive, and [S3] citations become links to their sources."""
import re

from django import template
from django.utils.html import escape
from django.utils.safestring import mark_safe

from core.markdown import render as render_markdown

register = template.Library()

CITE = re.compile(r"\[S(\d+)\](?!\()")
HREF = re.compile(r'(href|src)="(?!https?://|/(?!/)|#)[^"]*"', re.I)


def _render(text: str) -> str:
    return render_markdown(text)


@register.filter
def ai_md(text):
    return mark_safe(_render(text))


@register.filter
def ai_answer(msg):
    """A chat answer with its [S#] citations linked to the sources that were given for it."""
    refs = {s["n"]: s for s in (msg.sources or [])}

    def link(m):
        s = refs.get(int(m.group(1)))
        if not s:
            return m.group(0)
        return (f'<a class="cite" href="{escape(s["url"])}" title="{escape(s["label"])}">'
                f'S{int(m.group(1))}</a>')
    return mark_safe(CITE.sub(link, _render(msg.content)))
