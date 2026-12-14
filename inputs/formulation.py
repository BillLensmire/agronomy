"""Stoichiometry for DIY mineral stocks (amino/organic-acid complexed minerals) and tank mixes.

Pure functions on plain numbers — easy to test and reuse. Conventions:
  * masses in grams, volumes in mL;
  * stock ppm is on the FINAL volume (dissolve, then top up to the batch volume) — mg per litre;
  * dilution: mL of stock in a spray tank of V mL to reach target ppm = target × V / stock_ppm.
"""
from dataclasses import dataclass, field

ATOMIC_MASS = {
    "N": 14.007, "P": 30.974, "K": 39.098, "Ca": 40.078, "Mg": 24.305, "S": 32.06, "Si": 28.085,
    "Fe": 55.845, "Mn": 54.938, "Zn": 65.38, "Cu": 63.546, "B": 10.81, "Mo": 95.95, "Co": 58.933,
    "Ni": 58.693, "Na": 22.990, "Cl": 35.45, "Se": 78.971,
}

GALLON_ML = 3785.4


def element_pct(element: str, molecular_weight: float, atoms: int = 1) -> float:
    """Percent by weight of `element` in a compound (e.g. Ca in calcium acetate monohydrate = 22.75%)."""
    return 100.0 * ATOMIC_MASS[element] * atoms / molecular_weight


@dataclass
class Component:
    name: str
    grams: float
    role: str                       # "mineral", "ligand", "acidifier", "carrier", "other"
    molecular_weight: float | None = None
    elements: dict = field(default_factory=dict)   # {"Cu": 25.45} percent by weight
    purity: float = 100.0           # % — technical grades are often 98–99%
    price_per_kg: float | None = None

    @property
    def moles(self) -> float:
        return self.grams * (self.purity / 100) / self.molecular_weight if self.molecular_weight else 0.0

    def element_grams(self, element: str) -> float:
        return self.grams * (self.purity / 100) * self.elements.get(element, 0.0) / 100

    @property
    def cost(self) -> float:
        return self.grams / 1000 * self.price_per_kg if self.price_per_kg is not None else 0.0


@dataclass
class StockResult:
    element: str
    volume_ml: float
    element_g: float
    metal_mol: float
    ligand_mol: float
    molar_ratio: float              # ligand : metal
    stock_ppm: float                # mg/L of the target element, final-volume basis
    batch_cost: float
    mineral_cost: float
    ligand_cost: float
    other_elements_ppm: dict


def analyze_stock(components: list[Component], element: str, volume_ml: float) -> StockResult:
    element_g = sum(c.element_grams(element) for c in components)
    metal_mol = element_g / ATOMIC_MASS[element] if element in ATOMIC_MASS else 0.0
    ligand_mol = sum(c.moles for c in components if c.role in ("ligand", "acidifier"))
    others = {}
    for c in components:
        for el in c.elements:
            if el != element:
                others[el] = others.get(el, 0.0) + c.element_grams(el) * 1e6 / volume_ml
    mineral_cost = sum(c.cost for c in components if c.role == "mineral")
    ligand_cost = sum(c.cost for c in components if c.role in ("ligand", "acidifier"))
    return StockResult(
        element=element, volume_ml=volume_ml, element_g=element_g, metal_mol=metal_mol, ligand_mol=ligand_mol,
        molar_ratio=(ligand_mol / metal_mol) if metal_mol else 0.0,
        stock_ppm=element_g * 1e6 / volume_ml if volume_ml else 0.0,   # g → mg (×1000) per L (÷ mL/1000)
        batch_cost=sum(c.cost for c in components), mineral_cost=mineral_cost, ligand_cost=ligand_cost,
        other_elements_ppm=others)


@dataclass
class DilutionRow:
    label: str
    target_ppm: float
    stock_ml: float                 # stock per tank
    tank_ml: float
    passes_per_batch: float
    cost_per_pass: float
    recommended: bool = False


def dilution(stock_ppm: float, target_ppm: float, tank_ml: float = GALLON_ML) -> float:
    """mL of stock in a tank of `tank_ml` (final volume) to reach `target_ppm`."""
    return target_ppm * tank_ml / stock_ppm if stock_ppm else 0.0


def dilution_table(stock: StockResult, targets, tank_ml: float = GALLON_ML) -> list[DilutionRow]:
    """targets: iterable of (label, ppm, recommended)."""
    rows = []
    for label, ppm, rec in targets:
        ml = dilution(stock.stock_ppm, ppm, tank_ml)
        passes = stock.volume_ml / ml if ml else 0.0
        rows.append(DilutionRow(label, ppm, ml, tank_ml, passes, stock.batch_cost / passes if passes else 0.0, rec))
    return rows


def scale(components: list[Component], factor: float) -> list[Component]:
    return [Component(c.name, c.grams * factor, c.role, c.molecular_weight, dict(c.elements), c.purity,
                      c.price_per_kg) for c in components]


def solve_weights(element: str, element_g: float, salt: Component, ligands: list[tuple[Component, float]],
                  ratio: float) -> list[Component]:
    """Grams of salt and ligands for a target element mass and ligand:metal molar ratio.

    ligands: [(component template, molar share)], shares summing to 1 (e.g. citric 0.49, glycine 0.51).
    """
    pct = salt.elements[element] * salt.purity / 100
    salt_g = element_g / (pct / 100)
    metal_mol = element_g / ATOMIC_MASS[element]
    out = [Component(salt.name, salt_g, "mineral", salt.molecular_weight, dict(salt.elements), salt.purity,
                     salt.price_per_kg)]
    for lig, share in ligands:
        mol = metal_mol * ratio * share
        grams = mol * lig.molecular_weight / (lig.purity / 100)
        out.append(Component(lig.name, grams, lig.role, lig.molecular_weight, dict(lig.elements), lig.purity,
                             lig.price_per_kg))
    return out


# ------------------------------------------------------------------------------------------- audit
@dataclass
class AuditFinding:
    field: str
    stated: float
    computed: float

    @property
    def diff_pct(self) -> float:
        return 100.0 * abs(self.computed - self.stated) / abs(self.stated) if self.stated else 0.0

    @property
    def ok(self) -> bool:
        return self.diff_pct <= 2.0


def audit(stock: StockResult, stated: dict) -> list[AuditFinding]:
    """Compare figures a recipe claims (stock_ppm, element_g, molar_ratio, batch_cost) with the math."""
    computed = {"stock_ppm": stock.stock_ppm, "element_g": stock.element_g, "molar_ratio": stock.molar_ratio,
                "batch_cost": stock.batch_cost}
    return [AuditFinding(k, float(v), computed[k]) for k, v in stated.items() if k in computed and v not in (None, "")]


# ------------------------------------------------------------------------------------------- tank mix
@dataclass
class TankLine:
    name: str
    stock_ml: float = 0.0           # for stock solutions
    stock_ppm_by_element: dict = field(default_factory=dict)  # {"Cu": 6723}
    cost_per_ml: float = 0.0
    is_calcium: bool = False
    has_sulfate: bool = False
    has_phosphate: bool = False
    order: int = 0


@dataclass
class TankResult:
    tank_ml: float
    element_ppm: dict
    cost: float
    warnings: list


def tank_mix(lines: list[TankLine], tank_ml: float) -> TankResult:
    ppm, cost, warnings = {}, 0.0, []
    for ln in lines:
        for el, sp in ln.stock_ppm_by_element.items():
            ppm[el] = ppm.get(el, 0.0) + sp * ln.stock_ml / tank_ml
        cost += ln.cost_per_ml * ln.stock_ml
    if ppm.get("Cu", 0) > 50:
        warnings.append("Copper above 50 ppm risks leaf-margin burn — keep foliar Cu within 15–30 ppm.")
    if ppm.get("B", 0) > 300:
        warnings.append("Boron is toxic at high rates — check the dose.")
    if any(ln.is_calcium for ln in lines) and any(ln.has_sulfate or ln.has_phosphate for ln in lines):
        warnings.append("Calcium with sulfate/phosphate stocks: add each stock separately to the FULL tank of water "
                        "(never combine concentrates) — gypsum or calcium phosphate can precipitate. Jar-test first.")
    total_ppm = sum(ppm.values())
    if total_ppm > 1500:
        warnings.append(f"Total mineral load is high (~{total_ppm:,.0f} ppm). Consider splitting into two passes "
                        "and adding a carbon buffer (humic/fulvic).")
    return TankResult(tank_ml, ppm, cost, warnings)
