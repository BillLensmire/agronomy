"""Draw the app icons (PWA install, notifications) into static/app/icons/. Run: python tools/make_icons.py"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "static" / "app" / "icons"
GREEN = (47, 111, 79, 255)
WHITE = (255, 255, 255, 255)
S = 1024  # draw big, scale down


def leaf(draw, cx, cy, size, colour):
    """A leaf: two arcs meeting at the tips, tilted, with a midrib and stem."""
    import math
    w = size * 0.26  # half-width
    h = size * 0.86
    r = (h * h / 4 + w * w) / (2 * w)  # a lens: two circular arcs meeting in points at both tips
    c = r - w
    phi0 = math.asin(h / 2 / r)
    pts = [(-c + r * math.cos(p), r * math.sin(p)) for p in [-phi0 + 2 * phi0 * i / 120 for i in range(121)]]
    pts += [(-x, y) for x, y in reversed(pts)]
    ang = math.radians(35)
    rot = [(cx + x * math.cos(ang) - y * math.sin(ang), cy + x * math.sin(ang) + y * math.cos(ang)) for x, y in pts]
    draw.polygon(rot, fill=colour)
    return ang, h


def icon(px, *, maskable=False, badge=False):
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if badge:
        fg, bg = WHITE, None
    else:
        fg, bg = WHITE, GREEN
        if maskable:
            d.rectangle([0, 0, S, S], fill=bg)
        else:
            d.rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.22), fill=bg)
    scale = 0.58 if maskable else (0.86 if badge else 0.70)
    size = S * scale
    import math
    ang, h = leaf(d, S / 2, S / 2 - size * 0.04, size, fg)
    # midrib in the background colour (or cut-out for the badge)
    rib = bg if bg else (0, 0, 0, 0)
    half = h / 2 * 0.85
    x0, y0 = S / 2 - half * -math.sin(ang), S / 2 - size * 0.04 - half * math.cos(ang)
    x1, y1 = S / 2 + half * -math.sin(ang), S / 2 - size * 0.04 + half * math.cos(ang)
    d.line([(x0, y0), (x1, y1)], fill=rib, width=int(size * 0.045))
    # stem
    sx, sy = S / 2 + (h / 2) * -math.sin(ang), S / 2 - size * 0.04 + (h / 2) * math.cos(ang)
    d.line([(sx, sy), (sx - size * 0.10, sy + size * 0.12)], fill=fg, width=int(size * 0.05))
    return img.resize((px, px), Image.LANCZOS)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for px in (192, 512):
        icon(px).save(OUT / f"icon-{px}.png")
    icon(512, maskable=True).save(OUT / "maskable-512.png")
    icon(180, maskable=True).convert("RGB").save(OUT / "apple-touch-icon.png")
    icon(96, badge=True).save(OUT / "badge-96.png")
    icon(64).save(OUT / "favicon-64.png")
    print("Icons written to", OUT)


if __name__ == "__main__":
    main()
