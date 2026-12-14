"""Small server-rendered SVG charts (no JavaScript library). Every mark carries data-tip for the hover/tap
tooltip in app.js, and each chart template offers a table view of the same numbers.

Style: 2px lines, 8px markers with a surface ring, bars ≤ 24px with a 4px rounded end, hairline grid, text in the
text colours (never the series colour). Series colours are assigned in a fixed order.
"""
import math
from datetime import date
from html import escape

from django.utils.safestring import mark_safe

SERIES = ["#257de0", "#f47230"]  # categorical slots 1–2 (validated pair)
TEXT = "#1f2421"
MUTED = "#6b716d"
GRID = "#e6e6e1"
SURFACE = "#ffffff"
BAND = "#2f8f4f"
W = 480  # viewBox width; scales to the container


def nice_ticks(lo: float, hi: float, n: int = 4) -> list[float]:
    if hi <= lo:
        hi = lo + 1
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    start = math.floor(lo / step) * step
    ticks, t = [], start
    while t <= hi + step * 0.001:
        ticks.append(round(t, 6))
        t += step
    if ticks[-1] < hi:
        ticks.append(round(ticks[-1] + step, 6))
    return ticks


def fmt(v: float, digits: int = 1) -> str:
    if abs(v) >= 10000:
        return f"{v / 1000:.0f}K"
    if float(v).is_integer():
        return f"{int(v):,}"
    return f"{v:,.{digits}f}"


def num(d) -> str:
    """A Decimal without trailing zeros: 4.0 → '4', 12.5 → '12.5'."""
    return format(d.normalize(), "f") if d is not None else ""


def _a(s) -> str:
    return escape(str(s), quote=True)


def _svg(h: int, body: list[str], label: str) -> str:
    return mark_safe(f'<svg class="chart" viewBox="0 0 {W} {h}" role="img" aria-label="{_a(label)}" '
                     f'font-family="system-ui, sans-serif" font-size="12">' + "".join(body) + "</svg>")


def line_chart(series: list[dict], *, label: str, y_label: str = "", band: tuple | None = None,
               x_kind: str = "date", height: int = 220, y_min: float | None = None) -> str:
    """series: [{"name": str, "points": [(x, y, tip)]}] — x a date (x_kind="date") or a number (x_kind="num",
    e.g. week of year). band: (low, high, text) shaded as the target range."""
    pts = [p for s in series for p in s["points"]]
    if not pts:
        return ""
    xnum = (lambda x: x.toordinal()) if x_kind == "date" else float  # noqa: E731
    xs = [xnum(p[0]) for p in pts]
    ys = [float(p[1]) for p in pts]
    lo = min(ys + ([float(band[0])] if band else []))
    hi = max(ys + ([float(band[1])] if band else []))
    if y_min is not None:
        lo = min(lo, y_min)
    ticks = nice_ticks(lo if y_min is not None else max(0.0, lo - (hi - lo) * 0.15), hi)
    y0, y1 = ticks[0], ticks[-1]
    x0, x1 = min(xs), max(xs)
    if x1 == x0:
        x0, x1 = x0 - 1, x1 + 1
    left, right, top, bottom = 38, 64 if len(series) > 1 else 18, 26 if (y_label or band) else 12, 26
    pw, ph = W - left - right, height - top - bottom
    X = lambda x: left + (xnum(x) - x0) / (x1 - x0) * pw  # noqa: E731
    Y = lambda y: top + ph - (float(y) - y0) / (y1 - y0) * ph  # noqa: E731
    out = []
    for t in ticks:
        out.append(f'<line x1="{left}" x2="{W - right}" y1="{Y(t):.1f}" y2="{Y(t):.1f}" stroke="{GRID}" stroke-width="1"/>'
                   f'<text x="{left - 6}" y="{Y(t) + 4:.1f}" text-anchor="end" fill="{MUTED}">{fmt(t)}</text>')
    if y_label:
        out.append(f'<text x="4" y="11" fill="{MUTED}" font-size="11">{_a(y_label)}</text>')
    if band:
        b0, b1 = max(float(band[0]), y0), min(float(band[1]), y1)
        if b1 > b0:
            out.append(f'<rect x="{left}" y="{Y(b1):.1f}" width="{pw}" height="{Y(b0) - Y(b1):.1f}" fill="{BAND}" '
                       f'fill-opacity="0.08"/><rect x="{W - right - len(str(band[2])) * 6.2 - 16:.0f}" y="3" width="10" height="10" rx="2" '
                       f'fill="{BAND}" fill-opacity="0.18"/><text x="{W - right}" y="12" text-anchor="end" '
                       f'fill="{MUTED}" font-size="11">{_a(band[2])}</text>')
    # x axis labels: first, last and a few between
    if x_kind == "date":
        xt = sorted({p[0] for p in pts})
        months = sorted({date(d.year, d.month, 1) for d in xt})
        if len(months) > 1:
            step = max(1, math.ceil(len(months) / 6))
            same_year = len({m.year for m in months}) == 1
            for m in months[::step]:
                if x0 <= m.toordinal() <= x1:
                    out.append(f'<text x="{X(m):.1f}" y="{height - 8}" text-anchor="middle" fill="{MUTED}">'
                               f'{m:%b}{"" if same_year else m.strftime(" ’%y")}</text>')
        else:
            for d in (xt[0], xt[-1]) if len(xt) > 1 else (xt[0],):
                out.append(f'<text x="{X(d):.1f}" y="{height - 8}" text-anchor="middle" fill="{MUTED}">{d:%b %-d}</text>')
    else:
        for t in nice_ticks(x0, x1, 6):
            if x0 <= t <= x1:
                out.append(f'<text x="{X(t):.1f}" y="{height - 8}" text-anchor="middle" fill="{MUTED}">{fmt(t)}</text>')
    out.append(f'<line x1="{left}" x2="{W - right}" y1="{top + ph}" y2="{top + ph}" stroke="{MUTED}" stroke-width="1"/>')
    for i, s in enumerate(series):
        c = SERIES[i % len(SERIES)]
        sp = sorted(s["points"], key=lambda p: xnum(p[0]))
        if not sp:
            continue
        if len(sp) > 1:
            # break the line over long gaps (a winter between seasons) instead of inventing a trend across them
            gap = 60 if x_kind == "date" else 8
            d = " ".join(f"{'M' if j == 0 or xnum(p[0]) - xnum(sp[j - 1][0]) > gap else 'L'}{X(p[0]):.1f},{Y(p[1]):.1f}"
                         for j, p in enumerate(sp))
            out.append(f'<path d="{d}" fill="none" stroke="{c}" stroke-width="2" stroke-linejoin="round" '
                       f'stroke-linecap="round"/>')
        for p in sp:
            tip = _a(p[2]) if len(p) > 2 else _a(f"{p[0]}: {p[1]}")
            out.append(f'<g class="pt" data-tip="{tip}" tabindex="0"><circle cx="{X(p[0]):.1f}" cy="{Y(p[1]):.1f}" '
                       f'r="11" fill="transparent"/><circle cx="{X(p[0]):.1f}" cy="{Y(p[1]):.1f}" r="4" fill="{c}" '
                       f'stroke="{SURFACE}" stroke-width="2"/></g>')
        if len(series) > 1:  # direct label at the line's end, in text colour
            last = sp[-1]
            out.append(f'<text x="{X(last[0]) + 8:.1f}" y="{Y(last[1]) + 4:.1f}" fill="{TEXT}" font-size="11">'
                       f'{_a(s["name"])}</text>')
    return _svg(height, out, label)


def hbar_chart(rows: list[dict], *, label: str, unit: str = "", target_label: str = "", digits: int = 1) -> str:
    """rows: [{"label": str, "value": float, "tip": str, "target": float|None, "href": str}] drawn top to bottom.
    A target is a short dark tick across the bar's track (e.g. the crop's 'excellent' Brix)."""
    if not rows:
        return ""
    has_target = bool(target_label and any(r.get("target") for r in rows))
    bar, gap, left, right, top = 16, 8, 92, 52, 26 if has_target else 8
    height = top + len(rows) * (bar + gap) + 22
    hi = max([float(r["value"]) for r in rows] + [float(r["target"]) for r in rows if r.get("target")])
    ticks = nice_ticks(0, hi or 1)
    x1 = ticks[-1]
    pw = W - left - right
    X = lambda v: left + float(v) / x1 * pw  # noqa: E731
    out = []
    for t in ticks:
        out.append(f'<line x1="{X(t):.1f}" x2="{X(t):.1f}" y1="{top}" y2="{height - 20}" stroke="{GRID}" stroke-width="1"/>'
                   f'<text x="{X(t):.1f}" y="{height - 6}" text-anchor="middle" fill="{MUTED}">{fmt(t)}</text>')
    for i, r in enumerate(rows):
        y = top + i * (bar + gap)
        v = float(r["value"])
        w = max(X(v) - left, 1)
        rad = min(4, w / 2)
        # square at the baseline, 4px rounded at the data end
        d = (f"M{left},{y} H{left + w - rad:.1f} Q{left + w:.1f},{y} {left + w:.1f},{y + rad:.1f} "
             f"V{y + bar - rad:.1f} Q{left + w:.1f},{y + bar} {left + w - rad:.1f},{y + bar} H{left} Z")
        name = _a(r["label"])
        if r.get("href"):
            name = f'<a href="{_a(r["href"])}">{name}</a>'
        out.append(f'<text x="{left - 8}" y="{y + bar - 4}" text-anchor="end" fill="{TEXT}">{name}</text>'
                   f'<g class="pt" data-tip="{_a(r.get("tip", ""))}" tabindex="0">'
                   f'<rect x="{left}" y="{y - gap / 2}" width="{pw}" height="{bar + gap}" fill="transparent"/>'
                   f'<path d="{d}" fill="{SERIES[0]}"/></g>')
        text = f"{fmt(v, digits)}{unit}"
        tx_label = left + w + 5
        if r.get("target"):  # keep the number clear of the target tick, but next to its bar when there's room
            tick = X(r["target"])
            if tx_label - 4 <= tick <= tx_label + 7 * len(text) + 2:
                tx_label = tick + 6
        out.append(f'<text x="{tx_label:.1f}" y="{y + bar - 4}" fill="{TEXT}">{_a(text)}</text>')
        if r.get("target"):
            tx = X(r["target"])
            out.append(f'<line x1="{tx:.1f}" x2="{tx:.1f}" y1="{y - 2}" y2="{y + bar + 2}" stroke="{TEXT}" '
                       f'stroke-width="2"/>')
    if has_target:
        out.append(f'<line x1="{left}" x2="{left}" y1="4" y2="16" stroke="{TEXT}" stroke-width="2"/>'
                   f'<text x="{left + 6}" y="14" fill="{MUTED}" font-size="11">{_a(target_label)}</text>')
    return _svg(height, out, label)


def column_chart(cols: list[dict], *, label: str, unit: str = "", height: int = 200) -> str:
    """cols: [{"label": str, "value": float, "tip": str}] left to right."""
    if not cols:
        return ""
    left, right, top, bottom = 38, 10, 18, 26
    pw, ph = W - left - right, height - top - bottom
    hi = max(float(c["value"]) for c in cols)
    ticks = nice_ticks(0, hi or 1)
    y1 = ticks[-1]
    Y = lambda v: top + ph - float(v) / y1 * ph  # noqa: E731
    slot = pw / len(cols)
    bw = min(24, slot * 0.6)
    out = []
    for t in ticks:
        out.append(f'<line x1="{left}" x2="{W - right}" y1="{Y(t):.1f}" y2="{Y(t):.1f}" stroke="{GRID}" stroke-width="1"/>'
                   f'<text x="{left - 6}" y="{Y(t) + 4:.1f}" text-anchor="end" fill="{MUTED}">{fmt(t)}</text>')
    every = max(1, math.ceil(len(cols) / 12))
    for i, c in enumerate(cols):
        cx = left + slot * (i + 0.5)
        v = float(c["value"])
        yv = Y(v)
        h = top + ph - yv
        if h > 0:
            rad = min(4, h / 2, bw / 2)
            x = cx - bw / 2
            d = (f"M{x:.1f},{top + ph} V{yv + rad:.1f} Q{x:.1f},{yv:.1f} {x + rad:.1f},{yv:.1f} "
                 f"H{x + bw - rad:.1f} Q{x + bw:.1f},{yv:.1f} {x + bw:.1f},{yv + rad:.1f} V{top + ph} Z")
            out.append(f'<g class="pt" data-tip="{_a(c.get("tip", ""))}" tabindex="0">'
                       f'<rect x="{cx - slot / 2:.1f}" y="{top}" width="{slot:.1f}" height="{ph}" fill="transparent"/>'
                       f'<path d="{d}" fill="{SERIES[0]}"/></g>')
            if len(cols) <= 8:
                out.append(f'<text x="{cx:.1f}" y="{yv - 5:.1f}" text-anchor="middle" fill="{TEXT}" font-size="11">'
                           f'{fmt(v)}{_a(unit)}</text>')
        if i % every == 0:
            out.append(f'<text x="{cx:.1f}" y="{height - 8}" text-anchor="middle" fill="{MUTED}">{_a(c["label"])}</text>')
    out.append(f'<line x1="{left}" x2="{W - right}" y1="{top + ph}" y2="{top + ph}" stroke="{MUTED}" stroke-width="1"/>')
    return _svg(height, out, label)
