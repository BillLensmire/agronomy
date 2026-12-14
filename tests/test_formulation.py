"""The calculator must reproduce the chelate master-reference PDF — and catch its mistakes."""
import pytest

from inputs import formulation as fm

GAL = fm.GALLON_ML if hasattr(fm, "GALLON_ML") else 3785.4


def comp(name, g, role, mw, el=None, pct=None, price=None):
    elements = {el: fm.element_pct(el, mw)} if el else {}
    return fm.Component(name, g, role, mw, elements, 100.0, price)


def ca(g=219.80):
    return [comp("CaAc", g, "mineral", 176.18, "Ca", price=15.56), comp("Gly", 187.30, "ligand", 75.07, price=27.98)]


def test_element_percent():
    assert fm.element_pct("Ca", 176.18) == pytest.approx(22.75, abs=0.01)
    assert fm.element_pct("Cu", 249.68) == pytest.approx(25.45, abs=0.01)


def test_calcium_stock_matches_pdf():
    r = fm.analyze_stock(ca(), "Ca", GAL)
    assert r.stock_ppm == pytest.approx(13208.6, rel=0.001)
    assert r.molar_ratio == pytest.approx(2.00, abs=0.01)
    assert r.batch_cost == pytest.approx(8.66, abs=0.01)


def test_audit_catches_50g_calcium_error():
    r = fm.analyze_stock(ca(50), "Ca", GAL)
    finding = fm.audit(r, {"stock_ppm": 13208.61})[0]
    assert not finding.ok
    assert finding.diff_pct == pytest.approx(77.3, abs=0.5)


def test_audit_passes_correct_recipe():
    r = fm.analyze_stock(ca(), "Ca", GAL)
    assert all(f.ok for f in fm.audit(r, {"stock_ppm": 13208.61, "molar_ratio": 2.0, "batch_cost": 8.66}))


def test_copper_stock_and_dilution():
    cu = [comp("CuSO4", 100, "mineral", 249.68, "Cu"), comp("Citric", 55.55, "acidifier", 210.14),
          comp("Gly", 20.44, "ligand", 75.07)]
    r = fm.analyze_stock(cu, "Cu", GAL)
    assert r.stock_ppm == pytest.approx(6723.2, rel=0.001)
    # PDF said 12.7 mL/gal for 22 ppm; the correct figure is 12.4 mL.
    assert fm.dilution(r.stock_ppm, 22) == pytest.approx(12.39, abs=0.02)


def test_scaling_is_linear():
    one = fm.analyze_stock(ca(), "Ca", GAL)
    five = fm.analyze_stock(fm.scale(ca(), 5), "Ca", GAL * 5)
    assert five.stock_ppm == pytest.approx(one.stock_ppm)
    assert five.batch_cost == pytest.approx(one.batch_cost * 5)


def test_tank_mix_copper_warning():
    res = fm.tank_mix([fm.TankLine("Cu", stock_ml=40, stock_ppm_by_element={"Cu": 6723})], GAL)
    assert res.element_ppm["Cu"] > 50
    assert any("Copper" in w for w in res.warnings)
