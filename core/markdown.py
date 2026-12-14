"""The one way user and AI text becomes HTML (STANDARD.md C.4).

Raw HTML in the text is escaped (Python-Markdown would otherwise pass it through, a stored-XSS hole for any
notes another farm member or Core reader opens), and links/images may only point to http(s), the site or an anchor.
Use `render()` for everything that is marked safe afterwards.
"""
import re

import markdown as _md

HREF = re.compile(r'(href|src)="(?!https?://|/(?!/)|#)[^"]*"', re.I)
EXTENSIONS = ["tables", "fenced_code", "sane_lists"]


def render(text) -> str:
    text = (text or "").replace("&", "&amp;").replace("<", "&lt;")
    return HREF.sub(r'\1="#"', _md.markdown(text, extensions=EXTENSIONS))
