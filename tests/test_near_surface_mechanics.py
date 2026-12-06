"""Checks on the near-surface mechanics column (src/models/near_surface_mechanics.py)."""
import numpy as np
import pytest

from src.models.near_surface_mechanics import (
    LITHO_MATERIAL, ColumnStatic, anchor, brie_k_fluid, column_properties, gassmann_k_sat,
    parameter_table, properties_chunked,
)


def _static(n=4, litho=None):
    litho = np.arange(n) % 4 if litho is None else np.asarray(litho)
    f = lambda v: np.full(len(litho), v)
    return ColumnStatic.from_solus(litho, f(1.2), f(0.45), f(0.08), f(40.0), f(15.0))


def test_gassmann_limits():
    k_dry, k_min, phi = 1e8, 37e9, 0.3
    # air-filled pores: almost no stiffening
    assert gassmann_k_sat(k_dry, k_min, brie_k_fluid(0.0), phi) == pytest.approx(k_dry, rel=1e-2)
    # water-filled: approaches the Reuss bound of a loose suspension, Vp ~ 1.5-1.8 km/s
    k_sat = gassmann_k_sat(k_dry, k_min, brie_k_fluid(1.0), phi)
    assert 3e9 < k_sat < 8e9


def test_uniform_column_vs30_is_layer_vs():
    st = _static(1, [3])
    r = column_properties([0.05], [100.0], st, profiles=True)
    h = r["h"]
    assert h.sum() == pytest.approx(30.0)
    assert r["vs30"][0] == pytest.approx(30.0 / (h / r["vs"][0]).sum())
    assert r["vs30"][0] <= r["vs"][0].mean() + 1e-9          # harmonic <= arithmetic


def test_wetting_softens_and_raising_table_lifts_vp():
    st = _static()
    dry = column_properties(np.full(4, 0.12), np.full(4, 10.0), st)
    wet = column_properties(np.full(4, 0.40), np.full(4, 10.0), st)
    high = column_properties(np.full(4, 0.40), np.full(4, 1.0), st)
    assert np.all(wet["vs30"] < dry["vs30"])                  # less suction, more weight in pores
    assert np.all(high["vs30"] < wet["vs30"])                 # pore pressure below the table
    assert np.all(high["vp30"] > wet["vp30"] + 300)           # saturated pores stiffen P waves
    assert np.all(wet["rho30"] > dry["rho30"])


def test_sediment_more_sensitive_than_basalt():
    st = _static()
    a = column_properties(np.full(4, 0.12), np.full(4, 20.0), st)["vs30"]
    b = column_properties(np.full(4, 0.42), np.full(4, 1.0), st)["vs30"]
    d = 1 - b / a
    assert d[0] > d[3] > 0                                    # unconsolidated > CRBG


def test_anchor_reproduces_static_and_keeps_relative_change_bounded():
    st = _static()
    vs_static = np.array([300.0, 700.0, 500.0, 900.0])
    th, wt = np.full(4, 0.25), np.full(4, 5.0)
    anchor(st, vs_static, th, wt)
    assert column_properties(th, wt, st)["vs30"] == pytest.approx(vs_static, rel=1e-9)
    r = column_properties(np.full(4, 0.40), np.full(4, 2.0), st)["vs30"]
    assert np.all((r / vs_static - 1) < 0) and np.all((r / vs_static - 1) > -0.2)


def test_anchor_skips_missing_static():
    st = _static(2, [0, 1])
    anchor(st, np.array([np.nan, 600.0]), np.full(2, 0.25), np.full(2, 5.0))
    assert st.g_scale[0] == 1.0


def test_chunked_matches_direct():
    st = _static(10, np.arange(10) % 4)
    th, wt = np.linspace(0.1, 0.4, 10), np.linspace(0.5, 25, 10)
    a = column_properties(th, wt, st)
    b = properties_chunked(th, wt, st, chunk=3)
    for k in a:
        np.testing.assert_allclose(a[k], b[k])


def test_parameter_table_covers_every_class():
    rows = parameter_table()
    assert {r["lithology_code"] for r in rows} == {None, *LITHO_MATERIAL}
