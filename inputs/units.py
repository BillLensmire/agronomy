"""Unit conversion. Internally: mass in grams, volume in millilitres."""
from decimal import Decimal

GAL_ML = Decimal("3785.4")  # the PDF's (and US) gallon, 3,785.4 mL

MASS = {"g": Decimal(1), "kg": Decimal(1000), "mg": Decimal("0.001"), "oz": Decimal("28.3495"),
        "lb": Decimal("453.592")}
VOLUME = {"ml": Decimal(1), "l": Decimal(1000), "gal": GAL_ML, "qt": GAL_ML / 4, "pt": GAL_ML / 8,
          "fl_oz": GAL_ML / 128, "cup": GAL_ML / 16, "tbsp": GAL_ML / 256, "tsp": GAL_ML / 768}
COUNT = {"each": Decimal(1)}

UNIT_CHOICES = [
    ("g", "g"), ("kg", "kg"), ("mg", "mg"), ("oz", "oz (weight)"), ("lb", "lb"),
    ("ml", "mL"), ("l", "L"), ("gal", "gal"), ("qt", "qt"), ("pt", "pt"), ("fl_oz", "fl oz"),
    ("cup", "cup"), ("tbsp", "tbsp"), ("tsp", "tsp"), ("each", "each"),
]


def kind(unit: str) -> str:
    if unit in MASS:
        return "mass"
    if unit in VOLUME:
        return "volume"
    return "count"


def to_base(qty, unit: str) -> Decimal:
    """Quantity in grams (mass), mL (volume) or count."""
    qty = Decimal(str(qty))
    return qty * (MASS.get(unit) or VOLUME.get(unit) or COUNT.get(unit, Decimal(1)))


def from_base(qty, unit: str) -> Decimal:
    qty = Decimal(str(qty))
    return qty / (MASS.get(unit) or VOLUME.get(unit) or COUNT.get(unit, Decimal(1)))


def base_unit(unit: str) -> str:
    return {"mass": "g", "volume": "ml", "count": "each"}[kind(unit)]


def convert(qty, frm: str, to: str) -> Decimal:
    if kind(frm) != kind(to):
        raise ValueError(f"Cannot convert {frm} to {to}")
    return from_base(to_base(qty, frm), to)


def friendly(qty_base, unit_kind: str) -> str:
    """A measured amount as someone filling a sprayer would say it.
    Mass in grams → 'x g (y oz)' or 'x lb (y kg)'; volume in mL → mL with a spoon/cup measure, or gallons."""
    q = float(qty_base or 0)
    if q <= 0:
        return "—"
    if unit_kind == "mass":
        if q < 1000:
            return f"{q:,.1f} g ({q / float(MASS['oz']):.2f} oz)" if q < 100 else f"{q:,.0f} g ({q / float(MASS['oz']):.1f} oz)"
        return f"{q / float(MASS['lb']):,.2f} lb ({q / 1000:,.2f} kg)"
    if unit_kind == "volume":
        if q < 15:
            return f"{q:.1f} mL ({q / float(VOLUME['tsp']):.1f} tsp)"
        if q < 240:
            return f"{q:.0f} mL ({q / float(VOLUME['tbsp']):.1f} tbsp)"
        if q < float(GAL_ML) / 2:
            return f"{q:,.0f} mL ({q / float(VOLUME['cup']):.1f} cups)"
        return f"{q / float(GAL_ML):,.2f} gal ({q / 1000:,.1f} L)"
    return f"{q:g}"


def plain(d) -> str:
    """A Decimal without trailing zeros or exponent: 10.000 → '10', 0.250 → '0.25'."""
    if d is None:
        return ""
    s = format(Decimal(str(d)).normalize(), "f")
    return s


UNIT_LABELS = dict(UNIT_CHOICES) | {"oz": "oz"}
