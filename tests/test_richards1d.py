"""Verification of the 1-D Richards solver against exact solutions and published tests.

Produced with AI assistance (Claude Code)."""
import numpy as np
import pytest
from scipy.integrate import solve_ivp

from src.models.richards1d import Gardner, RichardsColumns, VanGenuchten


def grid(L, dz):
    return np.linspace(0.0, L, int(round(L / dz)) + 1)


# ---- 1. Gardner steady infiltration onto a water table: closed form ----------------------------

def gardner_steady(h, q, ks, alpha):
    """psi at height h above a water table (psi = 0) under a steady downward flux q.
    With u = exp(alpha psi): du/dh = alpha (q/Ks - u), u(0) = 1."""
    r = q / ks
    return np.log(r + (1.0 - r) * np.exp(-alpha * h)) / alpha


def test_gardner_steady_state_matches_closed_form():
    L, ks, alpha = 2.0, 1e-5, 1.0
    soil = Gardner(theta_r=0.05, theta_s=0.40, alpha=alpha, Ks=ks)
    col = RichardsColumns(grid(L, 0.01), soil, Ss=0.0, bottom="head", bottom_head=0.0, dt_max=3600.0)
    psi0 = -(L - col.zc)                                   # hydrostatic
    q = 0.3 * ks
    out = col.run(psi0, [0.0, 60 * 86400.0], [q])
    exact = gardner_steady(L - col.zc, q, ks, alpha)
    assert np.abs(out["psi"][-1, 0] - exact).max() < 2e-3
    assert abs(out["drainage"][0, 0] / out["infiltration"][0, 0] - 1.0) < 0.05   # near steady


# ---- 2. Gardner transient between two fixed heads: exact eigenfunction series -------------------

def gardner_transient(z, t, L, ks, alpha, dtheta, psi_a, psi_b, nterms=400):
    """K(z, t) for c K_t = K_zz / alpha + K_z on 0 <= z <= L (z up from the water table),
    K(0) = Ks, K(L) = Ks exp(alpha psi_b), starting from the steady state for top head psi_a.
    Substituting K = steady_b + exp(-alpha z / 2) w removes the advection term; w is a sine
    series with decay rates lambda_n = ((n pi / L)^2 / alpha + alpha / 4) / c."""
    c = dtheta / ks

    def steady(psi_top):
        kt = ks * np.exp(alpha * psi_top)
        B = (ks - kt) / (1.0 - np.exp(-alpha * L))
        return lambda zz: (ks - B) + B * np.exp(-alpha * zz)

    Ka, Kb = steady(psi_a), steady(psi_b)
    zq = np.linspace(0.0, L, 40001)
    w0 = np.exp(alpha * zq / 2.0) * (Ka(zq) - Kb(zq))
    n = np.arange(1, nterms + 1)[:, None]
    bn = 2.0 / L * np.trapezoid(w0[None, :] * np.sin(n * np.pi * zq[None, :] / L), zq, axis=1)
    lam = ((n[:, 0] * np.pi / L) ** 2 / alpha + alpha / 4.0) / c
    w = (bn[:, None] * np.sin(n * np.pi * z[None, :] / L) * np.exp(-lam * t)[:, None]).sum(0)
    K = Kb(z) + np.exp(-alpha * z / 2.0) * w
    return np.log(K / ks) / alpha


def test_gardner_transient_matches_exact_series():
    L, ks, alpha, tr, ts = 1.0, 1e-5, 2.0, 0.05, 0.40
    psi_a, psi_b = -3.0, -0.1
    soil = Gardner(theta_r=tr, theta_s=ts, alpha=alpha, Ks=ks)
    col = RichardsColumns(grid(L, 0.005), soil, Ss=0.0, top="head", top_head=psi_b,
                          bottom="head", bottom_head=0.0, dt_max=5.0)
    h = L - col.zc
    psi0 = gardner_transient(h, 1e9, L, ks, alpha, ts - tr, psi_a, psi_a)   # steady for psi_a
    times = np.array([1800.0, 3600.0, 7200.0])
    out = col.run(psi0, [0.0, times[-1]], [0.0], dt0=1.0, out_times=times)
    for k, t in enumerate(times):
        exact = gardner_transient(h, t, L, ks, alpha, ts - tr, psi_a, psi_b)
        assert np.abs(out["psi"][k, 0] - exact).max() < 5e-3, t


# ---- 3. Celia, Bouloutas & Zarba (1990): mass balance and grid convergence ---------------------

CELIA = dict(theta_r=0.102, theta_s=0.368, alpha=3.35, n=2.0, Ks=9.22e-5)


def celia_front(dz):
    col = RichardsColumns(grid(1.0, dz), VanGenuchten(**CELIA), Ss=0.0, top="head", top_head=-0.75,
                          bottom="head", bottom_head=-10.0, dt_max=600.0)
    out = col.run(np.full(col.nz, -10.0), [0.0, 86400.0], [0.0], dt0=1.0)
    psi = out["psi"][-1, 0]
    i = np.argmax(psi < -5.0)                              # first cell below the front
    front = np.interp(-5.0, [psi[i], psi[i - 1]], [col.zc[i], col.zc[i - 1]])
    return front, out


def test_celia_mass_balance_and_convergence():
    f1, out = celia_front(0.01)
    f2, _ = celia_front(0.005)
    f4, _ = celia_front(0.0025)
    inf = out["infiltration"][0, 0]
    assert inf > 0
    assert abs(out["balance_error"][0, 0]) / inf < 1e-6    # mixed form conserves water
    assert abs(f1 - f4) < 0.01 and abs(f2 - f4) < abs(f1 - f4) + 1e-4
    assert 0.2 < f4 < 0.9


# ---- 4. ponding, runoff and evaporation accounting ----------------------------------------------

LOAM = dict(theta_r=0.078, theta_s=0.43, alpha=3.6, n=1.56, Ks=2.89e-6)    # Carsel & Parrish loam


def test_ponding_runoff_and_balance():
    col = RichardsColumns(grid(2.0, 0.01), VanGenuchten(**LOAM), bottom="free", dt_max=300.0)
    rain = 2.0 * LOAM["Ks"]
    out = col.run(np.full(col.nz, -2.0), [0.0, 7200.0, 14400.0], [rain, -1e-7], dt0=10.0)
    assert out["runoff"][0, 0] > 0.0                        # rain above Ks on a loam ponds
    assert np.isclose(out["infiltration"][0, 0] + out["runoff"][0, 0], rain * 7200.0, rtol=1e-9)
    assert out["psi"][0, 0, 0] <= col.pond_max + 1e-6
    assert out["infiltration"][0, 1] < 0.0                  # evaporation in the second interval
    w = np.abs(out["infiltration"]).sum()
    assert np.abs(out["balance_error"]).max() / w < 1e-6


# ---- 5. layered steady state against an ODE integration -----------------------------------------

SANDY_LOAM = dict(theta_r=0.065, theta_s=0.41, alpha=7.5, n=1.89, Ks=1.228e-5)
SILT_LOAM = dict(theta_r=0.067, theta_s=0.45, alpha=2.0, n=1.41, Ks=1.25e-6)


def test_layered_steady_state():
    L, top_layer = 2.0, 0.5
    z = grid(L, 0.005)
    zc = 0.5 * (z[:-1] + z[1:])
    upper = zc < top_layer
    par = {k: np.where(upper, SANDY_LOAM[k], SILT_LOAM[k]) for k in SANDY_LOAM}
    soil = VanGenuchten(**par)
    q = 0.5 * SILT_LOAM["Ks"]
    col = RichardsColumns(z, soil, Ss=0.0, bottom="head", bottom_head=0.0, dt_max=3600.0)
    out = col.run(-(L - zc), [0.0, 200 * 86400.0], [q])
    lo, hi = VanGenuchten(**SILT_LOAM), VanGenuchten(**SANDY_LOAM)

    def rhs(h, y):                                          # h up from the water table
        s = hi if h > L - top_layer else lo
        return [q / float(s.K(np.array(y[0]))) - 1.0]

    sol = solve_ivp(rhs, [0.0, L], [0.0], dense_output=True, rtol=1e-10, atol=1e-12, max_step=1e-3)
    exact = sol.sol(L - zc)[0]
    assert np.abs(out["psi"][-1, 0] - exact).max() < 0.01


# ---- 6. batching does not change the answer -----------------------------------------------------

def test_batched_columns_match_single_columns():
    z = grid(1.5, 0.01)
    rates = np.array([[1e-6, 0.0], [3e-6, 0.0], [0.0, -5e-8]])
    batch = RichardsColumns(z, VanGenuchten(**LOAM), ncol=3, dt_max=120.0)
    ob = batch.run(np.full(batch.nz, -1.0), [0.0, 3600.0, 7200.0], rates)
    for i in range(3):
        one = RichardsColumns(z, VanGenuchten(**LOAM), ncol=1, dt_max=120.0)
        o1 = one.run(np.full(one.nz, -1.0), [0.0, 3600.0, 7200.0], rates[i:i + 1])
        assert np.abs(ob["psi"][:, i] - o1["psi"][:, 0]).max() < 1e-3


@pytest.mark.parametrize("kmean", ["arithmetic", "geometric", "upstream"])
def test_face_means_conserve_water(kmean):
    col = RichardsColumns(grid(1.0, 0.01), VanGenuchten(**LOAM), kmean=kmean, dt_max=300.0)
    out = col.run(np.full(col.nz, -1.0), [0.0, 3600.0], [1e-6], dt0=10.0)
    assert abs(out["balance_error"][0, 0]) < 1e-9


def test_numba_engine_matches_numpy_engine():
    z = grid(1.5, 0.01)
    rates = np.array([[1e-6, 6e-6, 0.0], [3e-6, 0.0, -5e-8], [0.0, 2.89e-6, 0.0]])
    out = {}
    for eng in ("numpy", "numba"):
        col = RichardsColumns(z, VanGenuchten(**LOAM), ncol=3, dt_max=120.0, engine=eng)
        out[eng] = col.run(np.full(col.nz, -1.0), [0.0, 3600.0, 7200.0, 10800.0], rates)
    assert np.abs(out["numpy"]["psi"] - out["numba"]["psi"]).max() < 1e-9
    for k in ("infiltration", "runoff", "drainage", "balance_error"):
        assert np.allclose(out["numpy"][k], out["numba"][k], rtol=1e-8, atol=1e-13), k


# ---- air entry (Ippisch, Vogel & Bastian 2006) -------------------------------------------------

FINE = dict(theta_r=0.0, theta_s=0.474, alpha=2.18, n=1.188, Ks=2.69e-6)   # column 123441, NE box


def test_air_entry_curves():
    """h_e = 0 is the unmodified model; with h_e < 0 the soil is saturated above h_e, theta and K
    are continuous there, and dK/dpsi stays finite just below it."""
    psi = -np.logspace(-6, 1, 400)
    a, b = VanGenuchten(**FINE), VanGenuchten(**FINE, h_e=0.0)
    assert np.array_equal(a.theta(psi), b.theta(psi)) and np.array_equal(a.K(psi), b.K(psi))
    m = VanGenuchten(**FINE, h_e=-0.02)
    assert np.allclose(m.theta(np.array([-0.019, 0.0, 0.5])), FINE["theta_s"])
    assert np.allclose(m.K(np.array([-0.019, 0.0])), FINE["Ks"])
    below = np.array([-0.02 - 1e-9])
    assert abs(m.theta(below)[0] - FINE["theta_s"]) < 1e-6 and abs(m.K(below)[0] / FINE["Ks"] - 1) < 1e-5
    assert np.isfinite(m.dK(below)).all() and m.dK(below)[0] < 1e3 * FINE["Ks"]
    assert np.all(np.diff(m.theta(psi[::-1])) >= 0) and np.all(np.diff(m.K(psi[::-1])) >= 0)


def test_air_entry_engines_agree_and_fine_soil_front_runs():
    """A sharp wetting front into a fine soil (n = 1.19): both engines agree with h_e = -0.02 m,
    and water balances."""
    z = np.r_[0.0, np.cumsum([0.02] * 10 + [0.05] * 8 + [0.1] * 12 + [0.2] * 6)]
    psi0 = np.full(z.size - 1, -3.7)
    rain = np.array([[2.17e-6, 2.17e-6, 0.0]])          # 7.8 mm/h, about 0.8 Ks
    out = {}
    for eng in ("numpy", "numba"):
        col = RichardsColumns(z, VanGenuchten(**FINE, h_e=-0.02), dt_max=3600.0, engine=eng)
        out[eng] = col.run(psi0, [0.0, 3600.0, 7200.0, 10800.0], rain)
    assert np.abs(out["numpy"]["psi"] - out["numba"]["psi"]).max() < 1e-8
    inf = out["numba"]["infiltration"].sum()
    assert inf > 0 and abs(out["numba"]["balance_error"].sum()) / inf < 1e-6


@pytest.mark.parametrize("engine", ["numba", "numpy"])
def test_air_entry_draining_surface_does_not_stall(engine):
    """A saturated, ponded fine-soil column draining under light rain (column 26159 of the
    Green River box, hour 257 of the December 2025 storm). The surface cell drains to the
    air-entry head, where capacity and dK jump; without a guard on crossings of h_e from above,
    Newton cycled across the kink and the step fell below dt_min."""
    z = np.r_[0.0, np.cumsum(np.r_[np.full(10, 0.02), np.full(8, 0.05), np.full(8, 0.1)])]
    zc = 0.5 * (z[:-1] + z[1:])
    soil = VanGenuchten(theta_r=0.02, theta_s=0.5136, alpha=17.745, n=1.2279, Ks=2.1e-5,
                        h_e=-0.02)
    col = RichardsColumns(z, soil, bottom="free", engine=engine)
    out = col.run(0.01 + zc, [0.0, 28.125], np.array([0.31e-3 / 3600.0]), dt0=28.125)
    assert col.stats["rejected"] <= 2
    assert np.abs(out["balance_error"]).max() < 1e-8
