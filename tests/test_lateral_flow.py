"""Checks of lateral saturated flow between Richards columns (src/models/lateral_flow.py).

Produced with AI assistance (Claude Code)."""
import numpy as np
import pytest

from src.models.lateral_flow import LateralFlow, d8_routing, run_coupled
from src.models.richards1d import RichardsColumns, VanGenuchten

SAND = dict(theta_r=0.045, theta_s=0.43, alpha=14.5, n=2.68, Ks=1e-4)


def make(ncol, depth=1.0, dz=0.02):
    z = np.linspace(0.0, depth, int(round(depth / dz)) + 1)
    nz = z.size - 1
    par = {k: np.full((ncol, nz), v) for k, v in SAND.items()}
    col = RichardsColumns(z, VanGenuchten(**par), ncol=ncol, bottom="noflow", dt_max=900.0)
    return z, par, np.ones((ncol, nz), bool), col


def test_planar_hillslope_reaches_kinematic_steady_state():
    """Ten 10 m cells in a row on a 0.5 gradient, uniform recharge R below Ks, tight base.
    Steady state: what leaves cell i is R (i+1) L, so h_i = R x_i / (K tan beta)."""
    n, L, tanb, R = 10, 10.0, 0.5, 2e-7
    z, par, soil, col = make(n)
    rec = np.r_[np.arange(1, n), -1]
    lat = LateralFlow(receiver=rec, tan_slope=np.full(n, tanb), width=L, area=L * L,
                      soil_depth=np.full(n, 1.0))
    hours = 24 * 25
    rain = np.full((n, hours), R)
    psi0 = np.full((n, col.nz), -0.5)
    psi, tot = run_coupled(col, lat, par, soil, psi0, rain)
    theta = VanGenuchten(**par).theta(psi)
    _, fl = lat.exchange(psi, theta, par, soil, z, 3600.0)
    x = (np.arange(n) + 1) * L
    exact = R * x / (SAND["Ks"] * tanb)
    assert np.allclose(fl["h"], exact, rtol=0.03, atol=0.01), (fl["h"], exact)
    # the slope exports what falls on it once steady
    assert np.isclose(fl["export"].sum() / 3600.0, R * n, rtol=0.03)


@pytest.mark.parametrize("frozen", [False, True])
def test_water_is_conserved_with_export_and_return_flow(frozen):
    rng = np.random.default_rng(1)
    ny, nx, cell = 6, 7, 30.0
    dem = 100.0 - 3.0 * np.arange(ny)[:, None] - 1.0 * np.abs(np.arange(nx) - 3)[None, :] \
        + rng.uniform(0, 0.5, (ny, nx))
    channel = np.zeros((ny, nx), bool)
    channel[-1, 3] = True
    rec, tan = d8_routing(dem, cell, channel)
    n = ny * nx
    z, par, soil, col = make(n, depth=0.6)
    soil[:, -5:] = False                                 # a tight lower layer: 'bedrock'
    for k in par:
        par[k][:, -5:] = {"theta_r": 0.01, "theta_s": 0.1, "alpha": 1.0, "n": 1.5, "Ks": 1e-9}[k]
    col = RichardsColumns(z, VanGenuchten(**par), ncol=n, bottom="free", dt_max=900.0)
    lat = LateralFlow(receiver=rec, tan_slope=tan, width=cell, area=cell * cell,
                      soil_depth=np.full(n, z[-6]))
    if frozen:                                           # exchange off in a mid-slope column
        lat.frozen = np.zeros(n, bool)
        lat.frozen[[17, 24]] = True
    rain = np.zeros((n, 48))
    rain[:, 2:20] = 3e-5                                 # a hard storm, near Ks
    psi, tot = run_coupled(col, lat, par, soil, np.full((n, col.nz), -0.3), rain)
    lhs = tot["storage_change"].sum()
    rhs = (tot["infiltration"] - tot["drainage"] - tot["export"] - tot["return_flow"]).sum()
    assert abs(lhs - rhs) < 1e-6 * tot["rain"].sum()
    assert np.isclose(tot["inflow"].sum(), tot["outflow"].sum() - tot["export"].sum())
    assert tot["export"].sum() > 0 and tot["outflow"].sum() > 0


def test_d8_routing_on_a_plane():
    dem = 10.0 - np.arange(4)[:, None] * 1.0 + 0.0 * np.arange(3)[None, :]
    rec, tan = d8_routing(dem, 1.0)
    assert (rec.reshape(4, 3)[:3] == (np.arange(12).reshape(4, 3)[1:])).all()
    assert (rec.reshape(4, 3)[3] == -1).all() and np.allclose(tan.reshape(4, 3)[:3], 1.0)
