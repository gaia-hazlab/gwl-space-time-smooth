"""Checks of the evapotranspiration sinks (src/models/root_uptake.py) and their use in the
Richards columns. Formulations from Cristea & Burges (revised VZJ manuscript): Kristensen &
Jensen (1975), MODFLOW EVT and ETS1 (Banta 2000); plus Feddes et al. (1978).

Produced with AI assistance (Claude Code)."""
import numpy as np
import pytest

from src.models.richards1d import RichardsColumns, VanGenuchten
from src.models.root_uptake import (BAR_TO_M, ETModel, alpha_star, et_column, et_rates,
                                    evaporation_weights, evt_fraction, f1_lai, f2_kj,
                                    feddes_alpha, root_weights)

LOAM = dict(theta_r=0.078, theta_s=0.43, alpha=3.6, n=1.56, Ks=2.89e-6)
# Cristea & Burges A/B horizons (Mirus et al. 2009); alpha in 1/m, beta = n
TARRA_AB = dict(theta_r=0.1, theta_s=0.48, alpha=1.42, n=5.01, Ks=1.44e-6)
PET = 4e-3 / 86400.0                       # 4 mm/day in m/s


# ---- the published functions ------------------------------------------------------------------

def test_f1_values_and_limits():
    assert np.isclose(f1_lai(1.7), 0.2 + 0.3 * 1.7)              # manuscript base case: 0.71
    assert f1_lai(10.0) == 1.0 and f1_lai(-5.0) == 0.0


def test_f2_limits_and_shape():
    fc, wp = 0.35, 0.15
    th = np.array([0.10, 0.15, 0.25, 0.35, 0.40])
    f = f2_kj(th, fc, wp, 1.16e-6, PET)
    assert f[0] == 0.0 and f[1] == 0.0 and f[3] == 1.0 and f[4] == 1.0
    assert np.isclose(f[2], 1.0 - 0.5 ** (1.16e-6 / PET))
    # a larger C3/ETmax keeps uptake near potential further into the drydown
    assert f2_kj(0.2, fc, wp, 1e-5, PET) > f2_kj(0.2, fc, wp, 1e-7, PET)


def test_alpha_star_and_feddes():
    assert np.allclose(alpha_star([0.1, 0.2, 0.3, 0.4], 0.3, 0.1), [0.0, 0.5, 1.0, 1.0])
    a = feddes_alpha(np.array([0.0, -0.1, -0.175, -1.0, -77.0, -200.0]))
    assert np.allclose(a, [0.0, 0.0, 0.5, 1.0, 0.5, 0.0])


def test_evt_linear_and_segmented():
    de = 5.05
    D = np.array([-1.0, 0.0, 1.0, 2.5, 5.05, 7.0])
    assert np.allclose(evt_fraction(D, de), np.clip(1.0 - D / de, 0.0, 1.0))
    # the manuscript's three-segment ETS1 curve; checked against Banta (2000) eq. at each node
    px, pm = (0.0, 0.75, 0.93, 1.0), (1.0, 0.93, 0.75, 0.0)
    nodes = np.array(px) * de
    assert np.allclose(evt_fraction(nodes, de, px, pm), pm)
    d = 0.5 * (nodes[1] + nodes[2])                               # middle of segment 2
    banta = pm[1] - (pm[1] - pm[2]) * (d - px[1] * de) / ((px[2] - px[1]) * de)
    assert np.isclose(evt_fraction(d, de, px, pm), banta)


def test_root_weights_integrate_the_profiles():
    z = np.linspace(0.0, 2.0, 201)
    w = root_weights(z, 1.07, "exponential")
    assert np.isclose(w.sum(), 1.0) and (w[z[1:] > 1.07 + 0.01] == 0).all()
    exact = (np.exp(-3.68 * 0.0) - np.exp(-3.68 * 0.01)) / (1.0 - np.exp(-3.68 * 1.07))
    assert np.isclose(w[0], exact, rtol=1e-12)
    wl = root_weights(z, 1.07, "linear")
    zc = 0.5 * (z[:-1] + z[1:])
    assert np.isclose(wl.sum(), 1.0) and (wl >= 0).all()
    assert (wl[zc > 0.085 / 0.1245 + 0.01] == 0).all()           # clipped where r_f < 0
    # mean uptake depth against closed forms: the clipped linear profile is a triangle on
    # [0, d0], mean d0/3; the exponential cut at L has mean 1/b - L e^{-bL} / (1 - e^{-bL}).
    # (So, as written in the manuscript, the linear profile is the shallower of the two.)
    fine = np.linspace(0.0, 2.0, 20001)
    zf = 0.5 * (fine[:-1] + fine[1:])
    d0, b, L = 0.085 / 0.1245, 3.68, 1.07
    assert np.isclose((root_weights(fine, L, "linear") * zf).sum(), d0 / 3, rtol=1e-6)
    mexp = 1 / b - L * np.exp(-b * L) / (1 - np.exp(-b * L))
    assert np.isclose((root_weights(fine, L, "exponential") * zf).sum(), mexp, rtol=1e-6)


def test_evaporation_weights():
    z = np.linspace(0.0, 1.0, 101)
    s, w = evaporation_weights(z, depth=0.2, surface=0.6)
    assert s == 0.6 and np.isclose(w.sum(), 0.4)
    assert (w[20:] == 0).all() and (np.diff(w[:20]) < 0).all()


# ---- in a column ------------------------------------------------------------------------------

def column(engine="numba", ncol=1, bottom="free", soil=LOAM, **kw):
    z = np.linspace(0.0, 2.0, 101)
    return RichardsColumns(z, VanGenuchten(**soil), ncol=ncol, bottom=bottom, engine=engine, **kw)


def test_wet_column_loses_exactly_pet():
    """Above field capacity everywhere, f2 = alpha* = 1, RDF and EDF each sum to one, so actual
    ET equals potential ET: Tp = f1 PET, subsurface E = 0.4 (1 - f1) PET, surface 0.6 (1 - f1)."""
    col = column(bottom="noflow")
    et = ETModel(kind="kj")
    psi0 = np.full(col.nz, -0.5)                                   # wetter than 0.2 bar
    out = col.run(psi0, [0.0, 3600.0], [0.0], et=et, pet=[PET])
    f1 = f1_lai(1.7)
    assert np.isclose(out["transpiration"][0, 0], f1 * PET * 3600, rtol=1e-12)
    assert np.isclose(out["soil_evaporation"][0, 0], 0.4 * (1 - f1) * PET * 3600, rtol=1e-12)
    assert np.isclose(out["surface_evaporation"][0, 0], 0.6 * (1 - f1) * PET * 3600, rtol=1e-9)
    tot = out["transpiration"] + out["soil_evaporation"] + out["surface_evaporation"]
    assert np.isclose(tot[0, 0], PET * 3600, rtol=1e-9)
    assert abs(out["balance_error"][0, 0]) < 1e-6 * PET * 3600     # Newton tolerance


@pytest.mark.parametrize("kind", ["kj", "feddes", "evt"])
def test_drydown_closes_balance_and_declines(kind):
    """Twenty days without rain: water balance closes, ET falls as the soil dries."""
    bottom = "head" if kind == "evt" else "noflow"
    col = column(bottom=bottom, bottom_head=1.0, dt_max=3600.0)
    psi0 = col.zc - 1.0 if kind == "evt" else np.full(col.nz, -0.3)     # WT at 1 m
    days = 20
    t = np.arange(days + 1) * 86400.0
    out = col.run(psi0, t, np.zeros(days), et=ETModel(kind=kind, de=2.0), pet=np.full(days, PET))
    et_day = out["transpiration"] + out["soil_evaporation"] + out["surface_evaporation"]
    assert np.abs(out["balance_error"]).max() < 1e-5 * PET * 86400  # Newton tolerance
    assert (et_day[0] > 0).all() and (et_day[0] <= PET * 86400 * (1 + 1e-9)).all()
    if kind != "evt":
        assert et_day[0, -1] < 0.8 * et_day[0, 0]                     # stress reduces ET
        dS = out["storage_change"][0].sum()
        assert np.isclose(-dS, et_day[0].sum(), rtol=1e-6)            # closed column


def test_evt_takes_water_from_the_water_table():
    col = column(bottom="head", bottom_head=1.0)
    psi0 = col.zc - 1.0                                             # water table at 1 m
    out = col.run(psi0, [0.0, 86400.0], [0.0], et=ETModel(kind="evt", de=2.0), pet=[PET])
    assert np.isclose(out["transpiration"][0, 0], PET * 86400 * (1 - 1.0 / 2.0), rtol=0.05)


def test_dry_soil_has_no_transpiration():
    col = column(bottom="noflow")
    out = col.run(np.full(col.nz, -300.0), [0.0, 86400.0], [0.0], et=ETModel(), pet=[PET])
    assert out["transpiration"][0, 0] == 0.0 and out["soil_evaporation"][0, 0] == 0.0


@pytest.mark.parametrize("kind", ["kj", "feddes", "evt"])
def test_numba_matches_numpy_with_et(kind):
    t = np.arange(5) * 21600.0
    rain = np.array([[0.0, 2e-6, 0.0, 0.0], [0.0, 0.0, 0.0, 5e-7], [1e-6, 0.0, 0.0, 0.0]])
    pet = np.array([[PET, PET, 2 * PET, 0.0], [PET, 0.5 * PET, PET, PET], [0, PET, PET, PET]])
    out = {}
    for eng in ("numpy", "numba"):
        col = column(engine=eng, ncol=3, bottom="head", bottom_head=0.5, dt_max=900.0)
        psi0 = col.zc - 1.5                                         # water table at 1.5 m
        out[eng] = col.run(psi0, t, rain, et=ETModel(kind=kind, de=2.0), pet=pet)
    assert np.abs(out["numpy"]["psi"] - out["numba"]["psi"]).max() < 1e-9
    for k in ("infiltration", "runoff", "sink", "transpiration", "soil_evaporation",
              "surface_evaporation", "balance_error"):
        assert np.allclose(out["numpy"][k], out["numba"][k], rtol=1e-8, atol=1e-13), k


def test_explicit_sink_converges_with_step_length():
    """The sink is held fixed through each step; halving dt_max should change the 10-day
    ET by an amount that shrinks roughly in proportion (first order)."""
    days = 10
    t = np.arange(days + 1) * 86400.0
    res = []
    for dtm in (3600.0, 900.0, 225.0):
        col = column(bottom="noflow", soil=TARRA_AB, dt_max=dtm)
        out = col.run(np.full(col.nz, -1.0), t, np.zeros(days), et=ETModel(), pet=np.full(days, PET))
        res.append((out["transpiration"] + out["soil_evaporation"]
                    + out["surface_evaporation"]).sum())
    e1, e2 = abs(res[0] - res[2]), abs(res[1] - res[2])
    assert e2 < 0.5 * e1 + 1e-9
    assert e1 / res[2] < 1e-3                                       # hourly steps already fine


def test_et_column_matches_vectorised():
    rng = np.random.default_rng(3)
    col = column(ncol=4)
    psi = -10 ** rng.uniform(-1.5, 2.3, (4, col.nz))
    th = col.soil.theta(psi)
    for kind in ("kj", "feddes", "evt"):
        prep = ETModel(kind=kind, de=2.0).prepare(col)
        sk, es, tp, ev = et_rates(prep, th, psi, np.full(4, PET), np.full(4, 600.0))
        for j in range(4):
            out = np.empty(col.nz)
            r = et_column(prep["kind"], th[j], psi[j], PET, 600.0, prep["E"][:, j],
                          prep["ec"][j], prep["par"], out)
            assert np.allclose(out, sk[j], rtol=1e-12, atol=1e-20)
            assert np.allclose(r, (es[j], tp[j], ev[j]), rtol=1e-12, atol=1e-20)


def test_field_capacity_and_wilting_heads():
    assert np.isclose(-0.2 * BAR_TO_M, -2.039, atol=1e-3)
    assert np.isclose(-15.0 * BAR_TO_M, -152.9, atol=0.1)
