"""Tests for the water table's linear-reservoir drainage law (water_budget drainage="linear") and
the baseline starting water table (soil_state_inputs.wt0_from_zarr).

The law: q = S_y * max(H, 0) / tau, H the height of the table above a drainage base Delta =
R_ref * tau / S_y below its long-term level. With no forcing H(t) = H0 * exp(-t / tau) exactly,
the step being an exact exponential integrator, so the tests ask for round-off agreement at
dt = 1 day and dt = 1 hour."""
import numpy as np
import pytest

from src.models.soil_state_enkf import FilterConfig, PerturbationSpec, SoilStateEnKF
from src.models.water_budget import (budget_constants, coupled_water_budget, linear_reservoir_step,
                                     water_budget_step)

TAU = 27.5
WP, FC, SAT = 0.10, 0.30, 0.45


def _phi(x):
    return -np.expm1(-x) / x


def test_reservoir_step_closed_form_no_recharge():
    H0 = np.array([0.0, 0.3, 2.0, 7.5])
    for dt in (1.0, 1.0 / 24.0):
        a = dt / TAU
        H = H0.copy()
        n = int(round(60.0 / dt))
        for _ in range(n):
            H = linear_reservoir_step(H, 0.0, a)
        np.testing.assert_allclose(H, H0 * np.exp(-60.0 / TAU), rtol=1e-12, atol=1e-15)


def test_reservoir_step_constant_recharge_and_steady_state():
    a, r, H0 = 0.4, 0.05, 1.3
    # exact solution of dH/dt = r/dt - H/tau over one step
    expect = H0 * np.exp(-a) + r * _phi(a)
    np.testing.assert_allclose(linear_reservoir_step(H0, r, a), expect, rtol=1e-14)
    # H = r / a (= R tau / S_y) is the steady state for any step length
    for aa in (1e-3, 0.04, 1.0, 30.0):
        Hs = 0.02 / aa
        np.testing.assert_allclose(linear_reservoir_step(Hs, 0.02, aa), Hs, rtol=1e-12)
    # tau -> infinity: no outflow, the table only gains the recharge
    np.testing.assert_allclose(linear_reservoir_step(1.0, 0.2, 0.0), 1.2, rtol=1e-14)


def test_reservoir_step_below_base_and_crossing():
    # stays below the base: no outflow
    np.testing.assert_allclose(linear_reservoir_step(-0.5, 0.2, 0.3), -0.3, rtol=1e-14)
    np.testing.assert_allclose(linear_reservoir_step(-0.5, 0.0, 0.3), -0.5, rtol=1e-14)
    # crosses the base inside the step: compare with a fine explicit integration
    H0, r, a = -0.1, 0.3, 0.5
    n = 200_000
    H, dt = H0, 1.0 / n
    for _ in range(n):
        H += r * dt - max(H, 0.0) * a * dt
    np.testing.assert_allclose(linear_reservoir_step(H0, r, a), H, rtol=1e-4)


def _one_cell(dt, wt0=10.0, sy=0.3, tau=TAU, **kw):
    return budget_constants(WP, FC, SAT, wt0, (1,), root_depth_m=1.0, dt_days=dt,
                            specific_yield=sy, drainage="linear", gw_tau_days=tau, **kw)


@pytest.mark.parametrize("dt", [1.0, 1.0 / 24.0])
def test_unforced_table_follows_closed_form_recession(dt):
    """No rain, no ET, root zone at field capacity (no recharge), table too deep for capillary
    rise: the head above the base decays as exp(-t / tau) at both step lengths."""
    c = _one_cell(dt)
    delta = float(c.gw_delta_m)
    h0 = 1.5                                         # table starts 1.5 m above its long-term level
    S, h = c.Sfc * np.ones(1), np.array([h0])
    n = int(round(90.0 / dt))
    t = np.arange(1, n + 1) * dt
    wt = np.empty(n)
    bf = 0.0
    for k in range(n):
        S, h, f = water_budget_step(S, h, np.zeros(1), np.zeros(1), c)
        wt[k] = (c.wt0 - h)[0]
        bf += f["baseflow"][0]
        assert f["recharge"][0] == 0.0
    H = (h0 + delta) * np.exp(-t / TAU)
    np.testing.assert_allclose(c.wt0[0] - (H - delta), wt, rtol=0, atol=1e-12)
    # the water released is S_y times the head lost
    np.testing.assert_allclose(bf, 0.3 * 1000.0 * (h0 - h[0]), rtol=1e-12)


def test_steady_at_reference_recharge():
    """At recharge = R_ref every step, a table that starts at wt0 stays there."""
    from src.models.water_budget import RECHARGE_REF_MM_DAY
    for dt in (1.0, 1.0 / 24.0):
        c = _one_cell(dt)
        r = RECHARGE_REF_MM_DAY * dt / 1000.0 / 0.3
        H = linear_reservoir_step(float(c.gw_delta_m), r, float(c.gw_a))
        np.testing.assert_allclose(H, float(c.gw_delta_m), rtol=1e-12)


@pytest.mark.parametrize("dt", [1.0, 1.0 / 24.0])
def test_water_balance_closes(dt):
    """Root zone + water table: storage change = liquid - AET - runoff - interflow - baseflow,
    every step, to round-off. Cells cover a deep table, a shallow table with capillary rise, a
    table at the surface (exfiltration) and a table below its drainage base."""
    rng = np.random.default_rng(3)
    shape = (6,)
    wt0 = np.array([12.0, 1.2, 0.3, 0.05, 4.0, 2.0])
    c = budget_constants(WP, FC, SAT, wt0, shape, root_depth_m=1.0, dt_days=dt, specific_yield=0.2,
                         slope_tan=np.linspace(0, 0.6, 6), drainage="linear", gw_tau_days=TAU)
    S = c.Sfc * np.ones(shape)
    h = np.array([0.0, 0.5, 0.2, 0.0, -2.0, 0.0])
    n = int(round(200 / dt))
    liquid = rng.gamma(0.4, 30.0 * dt, (n, *shape))
    pet = 3.0 * dt * rng.random((n, *shape))
    sy = 0.2
    caps = 0.0
    for k in range(n):
        store0 = S + sy * 1000.0 * h
        S, h, f = water_budget_step(S, h, liquid[k], pet[k], c)
        d_store = (S + sy * 1000.0 * h) - store0
        net = liquid[k] - f["aet"] - f["runoff"] - f["interflow"] - f["baseflow"]
        np.testing.assert_allclose(d_store, net, rtol=0, atol=1e-9)
        assert np.all(f["baseflow"] >= -1e-12)
        assert np.all(c.wt0 - h >= -1e-12)           # never above the land surface
        caps += f["cap_rise"].sum()
    assert caps > 0                                  # the shallow cells exercised capillary rise


def test_old_law_creates_capillary_water_and_the_debit_removes_it():
    """The hand_anchored law adds capillary rise to the root zone without taking it from the
    table; cap_debit=True closes the balance under the same law."""
    shape = (1,)
    kw = dict(root_depth_m=1.0, dt_days=1.0, specific_yield=0.3, hand_m=np.array([5.0]))
    for debit in (False, True):
        c = budget_constants(WP, FC, SAT, 1.0, shape, cap_debit=debit, **kw)
        S, h = c.Swp * np.ones(shape), np.zeros(shape)       # dry root zone, shallow table
        store0 = S + 300.0 * h
        S, h, f = water_budget_step(S, h, np.zeros(shape), np.zeros(shape), c)
        gap = (S + 300.0 * h) - store0 + f["baseflow"]
        assert f["cap_rise"][0] > 0
        np.testing.assert_allclose(gap, f["cap_rise"] if not debit else 0.0, atol=1e-9)


def test_default_law_is_unchanged():
    c = budget_constants(WP, FC, SAT, 3.0, (2,), dt_days=1.0, hand_m=np.array([1.0, 9.0]))
    assert c.drainage == "hand_anchored" and c.cap_debit is False
    with pytest.raises(ValueError):
        budget_constants(WP, FC, SAT, 3.0, (2,), dt_days=1.0, drainage="bogus")


def test_whole_series_runner_passes_the_law():
    rng = np.random.default_rng(0)
    nt, shape = 40, (3,)
    liq, pet = rng.gamma(0.5, 10.0, (nt, *shape)), np.full((nt, *shape), 1.0)
    wb = coupled_water_budget(liq, pet, WP, FC, SAT, wt_depth0_m=5.0, dt_days=1.0,
                              drainage="linear", gw_tau_days=TAU)
    c = budget_constants(WP, FC, SAT, 5.0, shape, dt_days=1.0, drainage="linear", gw_tau_days=TAU)
    S, h = c.Sfc * np.ones(shape), np.zeros(shape)
    for t in range(nt):
        S, h, f = water_budget_step(S, h, liq[t], pet[t], c)
        np.testing.assert_array_equal((c.wt0 - h).astype("float32"), wb.wt_depth_m[t])
        np.testing.assert_array_equal(f["baseflow"].astype("float32"), wb.baseflow_mm[t])


def _filter(sigma, n=6, shape=(5, 4)):
    c = budget_constants(np.full(shape, WP), np.full(shape, FC), np.full(shape, SAT), 20.0, shape,
                         dt_days=1.0, drainage="linear", gw_tau_days=TAU)
    spec = PerturbationSpec(coarse_m=3000.0, seed=11, gw_tau_log_sigma=sigma)
    return c, SoilStateEnKF(c, np.ones(shape, bool), 1000.0, 0.0, 0.0, FilterConfig(n_members=n), spec)


def test_filter_members_recede_to_their_own_level():
    """With zero forcing every member's table relaxes exponentially, with its own tau, to its own
    long-term level wt0 - h_eq (the initial offset it was drawn with), not to the shared wt0."""
    c, f = _filter(0.95)
    h_eq = f.params["gw_h_eq"]
    a, delta = f.params["gw_a"], f.params["gw_delta_m"]
    np.testing.assert_allclose(f.h, np.broadcast_to(h_eq, f.h.shape))
    assert np.ptp(a) > 0                                      # tau differs between members
    z = np.zeros(f.shape)
    f.h = f.h + 0.8                                            # push every table up by 0.8 m
    for d in range(30):
        f.forecast(z, np.full(f.shape, 10.0), z)
    expect = h_eq + (0.8 + delta) * np.exp(-30 * a) - delta
    np.testing.assert_allclose(f.h, expect, rtol=0, atol=1e-10)


def test_tau_spread_does_not_change_the_other_member_fields():
    _, f0 = _filter(0.0)
    _, f1 = _filter(0.95)
    for k in ("Sfc", "drain_step", "specific_yield"):
        np.testing.assert_array_equal(f0.params[k], f1.params[k])
    np.testing.assert_array_equal(f0.h, f1.h)
    np.testing.assert_allclose(f0.params["gw_a"], 1.0 / TAU)


def _zarr(tmp_path, xs, ys, vals, epsg=5070, name="m.zarr"):
    import rioxarray  # noqa: F401
    import xarray as xr
    da = xr.DataArray(vals.astype("float32"), coords={"y": ys, "x": xs}, dims=("y", "x"))
    ds = xr.Dataset({"dtw_m": da}).rio.write_crs(f"EPSG:{epsg}")
    p = tmp_path / name
    ds.to_zarr(p, mode="w", consolidated=False)
    return p


def test_wt0_from_zarr_checks_grid_and_crs(tmp_path):
    from scripts.soil_state_inputs import wt0_from_zarr
    xs = -2_000_000.0 + 90.0 * np.arange(4)
    ys = 2_990_000.0 - 90.0 * np.arange(3)
    vals = np.arange(12.0).reshape(3, 4)
    vals[1, 2] = np.nan
    wt0, info = wt0_from_zarr(_zarr(tmp_path, xs, ys, vals), "dtw_m", xs, ys, None)
    np.testing.assert_array_equal(wt0, vals)
    assert info["crs"] == "EPSG:5070"
    with pytest.raises(ValueError, match="does not match"):
        wt0_from_zarr(_zarr(tmp_path, xs + 45.0, ys, vals, name="shift.zarr"), "dtw_m", xs, ys, None)
    with pytest.raises(ValueError, match="CRS"):
        wt0_from_zarr(_zarr(tmp_path, xs, ys, vals, epsg=32610, name="utm.zarr"), "dtw_m", xs, ys,
                      None)
    with pytest.raises(KeyError):
        wt0_from_zarr(_zarr(tmp_path, xs, ys, vals, name="v.zarr"), "nope", xs, ys, None)
