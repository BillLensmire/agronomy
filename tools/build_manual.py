"""Build the RegenAgro instruction manual (PDF) from docs/*.md.

Usage: python tools/build_manual.py [output.pdf]     (needs `markdown` and the wkhtmltopdf binary)
Chapter order and grouping are defined in PARTS below; a docs page not listed there is a build error,
so new pages cannot be forgotten.
"""
import re
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "RegenAgro-Manual.pdf"

PARTS = [
    ("Part 1: Getting started", ["index", "roles", "app"]),
    ("Part 2: Daily work", ["reminders", "planner", "garden", "inputs", "environment"]),
    ("Part 3: Knowledge and decisions", ["library", "knowledge", "trials", "alerts", "agronomist"]),
    ("Part 4: Administration", ["core", "admin", "deploy"]),
]

listed = {s for _, slugs in PARTS for s in slugs}
missing = {p.stem for p in DOCS.glob("*.md")} - listed
if missing:
    sys.exit(f"docs pages not in the manual: {sorted(missing)}")

CSS = """
@page { size: Letter; }
body { font: 10.5pt/1.5 'Fira Sans','Noto Sans',sans-serif; color:#1f2421; }
h1,h2,h3,h4 { font-family:'Noto Serif','DejaVu Serif',serif; color:#163828; page-break-after:avoid; }
h1 { font-size:24pt; border-bottom:3px solid #2f6f4f; padding-bottom:6px; margin:0 0 14px; }
h2 { font-size:15pt; margin:22px 0 6px; color:#1f4d37; }
h3 { font-size:12pt; margin:16px 0 4px; color:#2f6f4f; }
p, li { orphans:3; widows:3; }
a { color:#2f6f4f; text-decoration:none; }
table { border-collapse:collapse; width:100%; margin:10px 0; font-size:9.5pt; page-break-inside:auto; }
tr { page-break-inside:avoid; }
th { background:#e7f0ea; text-align:left; }
th,td { border:1px solid #dfe5df; padding:4px 7px; vertical-align:top; }
code { font-family:'DejaVu Sans Mono',monospace; font-size:9pt; background:#f3f7f4; padding:0 3px; }
pre { background:#f3f7f4; border:1px solid #dfe5df; padding:8px; white-space:pre-wrap; page-break-inside:avoid; }
pre code { background:none; padding:0; }
blockquote { margin:10px 0; padding:6px 14px; background:#fbf3dc; border-left:4px solid #e0a526; }
.part { page-break-before:always; text-align:center; padding-top:330px; }
div.h3 { font:bold 12pt 'Noto Serif','DejaVu Serif',serif; color:#2f6f4f; margin:16px 0 4px; page-break-after:avoid; }
.part h1 { border:0; font-size:30pt; }
.chapter { page-break-before:always; }
.cover { text-align:center; padding-top:230px; }
.cover h1 { font-size:42pt; border:0; color:#1f4d37; margin-bottom:0; }
.cover .sub { font-size:16pt; color:#2f6f4f; margin:8px 0 40px; font-family:'Noto Serif',serif; }
.cover .meta { color:#5f665f; font-size:10pt; }
"""

HDR = lambda body: f"<!DOCTYPE html><html><head><meta charset='utf-8'><style>{CSS}</style></head><body>{body}</body></html>"


def convert(slug):
    text = (DOCS / f"{slug}.md").read_text(encoding="utf-8")
    # In-app links like (/help/trials/) become links to the chapter in this manual.
    text = re.sub(r"\(/help/([\w-]+)/?\)", lambda m: f"(#ch-{m.group(1)})", text)
    md = markdown.Markdown(extensions=["tables", "fenced_code", "toc", "sane_lists"],
                           extension_configs={"toc": {"slugify": lambda v, s: f"{slug}-" + re.sub(r"[^\w]+", "-", v.lower()).strip("-")}})
    html = md.convert(text)
    # Only chapters (h1) and sections (h2) go in the contents; deeper headings stay plain.
    html = re.sub(r"<(/?)h[3-6]\b([^>]*)>", lambda m: ("</div>" if m.group(1) else '<div class="h3">'), html)
    return f'<div class="chapter" id="ch-{slug}">{html}</div>'


cover = f"""<div class="cover"><h1>RegenAgro</h1><div class="sub">Instruction Manual</div>
<p class="meta">A notebook, record book and planner for regenerative, organic market gardens</p>
<p class="meta">Edition of {date.today():%B %-d, %Y}</p></div>"""
body = []
for title, slugs in PARTS:
    body.append(f'<div class="part"><h1>{title}</h1></div>')
    body += [convert(s) for s in slugs]

tmp = Path(tempfile.mkdtemp())
(tmp / "cover.html").write_text(HDR(cover), encoding="utf-8")
(tmp / "manual.html").write_text(HDR("\n".join(body)), encoding="utf-8")
with (tmp / "toc.xsl").open("w") as f:
    subprocess.run(["wkhtmltopdf", "--dump-default-toc-xsl"], stdout=f, check=True)
xsl = (tmp / "toc.xsl").read_text().replace("<h1>Table of Contents</h1>", '<div class="tochead">Contents</div>')
xsl = xsl.replace("h1 {", ".tochead {font:bold 24pt serif;margin-bottom:12px;color:#163828;} h1 {")
(tmp / "toc.xsl").write_text(xsl)

subprocess.run([
    "wkhtmltopdf", "--quiet", "--disable-smart-shrinking", "--zoom", "1.25", "--enable-local-file-access", "--enable-internal-links",
    "--margin-top", "20mm", "--margin-bottom", "20mm", "--margin-left", "20mm", "--margin-right", "20mm",
    "--footer-center", "RegenAgro Instruction Manual  -  page [page]", "--footer-font-size", "8", "--footer-spacing", "6",
    "--title", "RegenAgro Instruction Manual",
    "cover", str(tmp / "cover.html"),
    "toc", "--toc-level-indentation", "1em", "--xsl-style-sheet", str(tmp / "toc.xsl"),
    str(tmp / "manual.html"), str(OUT),
], check=True)
print("wrote", OUT)
