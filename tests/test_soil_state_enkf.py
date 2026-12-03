"""Tests for the cycling soil-state filter: the stepped model is the same model, and the filter
beats the open loop on a synthetic twin experiment where the truth is known."""
import numpy as np

from src.models.forecast import liquid_input
from src.models.soil_state_enkf import (FilterConfig, Obs, PerturbationSpec, SoilStateEnKF,
                                        gaspari_cohn, rescale_to_model)
from src.models.water_budget import budget_constants, coupled_water_budget, water_budget_step


def _envelope(shape, rng):
    wp = 0.08 + 0.04 * rng.random(shape)
    return wp, wp + 0.18, wp + 0.38


def test_stepped_budget_equals_whole_series():
    rng = np.random.default_rng(1)
    shape, nt = (6, 7), 60
    wp, fc, sat = _envelope(shape, rng)
    liquid = rng.gamma(0.6, 8.0, (nt, *shape))
    pet = 2.0 + rng.random((nt, *shape))
    hand = 5 + 20 * rng.random(shape)
    kw = dict(root_depth_m=1.0, wt_depth0_m=4.0, dt_days=1.0, hand_m=hand, slope_tan=0.2)
    ref = coupled_water_budget(liquid, pet, wp, fc, sat, **kw)
    c = budget_constants(wp, fc, sat, 4.0, shape, root_depth_m=1.0, dt_days=1.0, hand_m=hand,
                         slope_tan=0.2)
    S, h = c.Sfc.copy(), np.zeros(shape)
    for t in range(nt):
        S, h, f = water_budget_step(S, h, liquid[t], pet[t], c)
        np.testing.assert_array_equal(f["theta"].astype("float32"), ref.theta[t])
        np.testing.assert_array_equal((c.wt0 - h).astype("float32"), ref.wt_depth_m[t])


def test_snow_step_matches_liquid_input():
    from types import SimpleNamespace
    rng = np.random.default_rng(2)
    p = rng.gamma(0.7, 6.0, (90, 4))
    t = rng.normal(1.0, 4.0, (90, 4))
    ref = liquid_input(SimpleNamespace(precip_mm=p, tmean_c=t, dt_days=1.0))
    from src.models.forecast import snow_step
    swe, out = np.zeros(4), []
    for i in range(90):
        liq, swe = snow_step(swe, p[i], t[i], 1.0)
        out.append(liq)
    np.testing.assert_array_equal(np.array(out), ref)


def test_gaspari_cohn_shape():
    w = gaspari_cohn(np.array([0.0, 1.0, 2.0, 3.0]))
    assert w[0] == 1.0 and 0 < w[1] < 1 and w[2] == 0 and w[3] == 0


def test_rescale_to_model_matches_moments():
    rng = np.random.default_rng(3)
    m = 0.3 + 0.05 * rng.standard_normal(200)
    o = 0.1 + 0.2 * (m - 0.3) + 0.01 * rng.standard_normal(200)
    r, k = rescale_to_model(o, m)
    assert abs(r.mean() - m.mean()) < 1e-12 and abs(r.std() - m.std()) < 1e-12 and k > 0


def _twin(assimilate, seed=7, n_days=90, pet_mm=1.5, precip_mean_mm=5.0):
    """Truth = one perturbed run; observations from it; score the filter on UNobserved cells."""
    rng = np.random.default_rng(seed)
    shape, res = (30, 30), 1000.0
    wp, fc, sat = _envelope(shape, rng)
    hand = 3 + 15 * rng.random(shape)
    c = budget_constants(wp, fc, sat, 3.0, shape, root_depth_m=1.0, dt_days=1.0, hand_m=hand,
                         slope_tan=0.1)
    precip = rng.gamma(0.5, 2 * precip_mean_mm, (n_days, 1, 1)) * np.ones(shape)
    tmean = 8 + 3 * rng.standard_normal((n_days, 1, 1)) * np.ones(shape)
    pet = pet_mm * np.ones((n_days, *shape))
    spec = PerturbationSpec(coarse_m=8000.0, seed=seed)
    truth = SoilStateEnKF(c, np.ones(shape, bool), res, 0.0, 0.0,
                          FilterConfig(n_members=1), PerturbationSpec(coarse_m=8000.0, seed=99))
    cfg = FilterConfig(n_members=24, loc_c_m={"insitu": 6000.0, "smap": 6000.0, "well": 6000.0})
    ens = SoilStateEnKF(c, np.ones(shape, bool), res, 0.0, 0.0, cfg, spec)
    obs_rc = [(r, q) for r in range(2, 30, 7) for q in range(2, 30, 7)]
    obs_mask = np.zeros(shape, bool)
    for r, q in obs_rc:
        obs_mask[r, q] = True
    err = []
    orng = np.random.default_rng(seed + 1)
    for d in range(n_days):
        truth.forecast(precip[d], tmean[d], pet[d])
        ens.forecast(precip[d], tmean[d], pet[d])
        if assimilate and d % 2 == 0:
            obs = []
            for r, q in obs_rc:
                cell = np.array([r * shape[1] + q])
                th = truth.theta[0, r, q] + 0.01 * orng.standard_normal()
                wd = truth.wt_depth[0, r, q] + 0.05 * orng.standard_normal()
                obs.append(Obs("insitu", "theta", th, 0.01, cell, q * res, -r * res))
                obs.append(Obs("well", "wt_depth", wd, 0.05, cell, q * res, -r * res))
            ens.assimilate(obs)
        if d >= n_days // 2:
            e_th = (ens.theta.mean(0) - truth.theta[0])[~obs_mask]
            e_wt = (ens.wt_depth.mean(0) - truth.wt_depth[0])[~obs_mask]
            err.append((np.sqrt(np.mean(e_th ** 2)), np.sqrt(np.mean(e_wt ** 2))))
    return np.mean(err, axis=0)


def test_filter_beats_open_loop_on_unobserved_cells():
    # Wet regime: the water table carries the forecast error, and the wells correct it.
    ol = _twin(assimilate=False)
    da = _twin(assimilate=True)
    assert da[1] < 0.5 * ol[1], (ol, da)
    assert da[0] <= 1.05 * ol[0], (ol, da)      # theta sits near field capacity: little to fix
    # Dry regime: theta varies with the forcing, and the soil-moisture sensors correct it.
    ol = _twin(assimilate=False, pet_mm=4.0, precip_mean_mm=2.0)
    da = _twin(assimilate=True, pet_mm=4.0, precip_mean_mm=2.0)
    assert da[0] < 0.85 * ol[0], (ol, da)


def test_state_stays_physical():
    rng = np.random.default_rng(4)
    shape = (10, 10)
    wp, fc, sat = _envelope(shape, rng)
    c = budget_constants(wp, fc, sat, 2.0, shape, root_depth_m=1.0, dt_days=1.0)
    f = SoilStateEnKF(c, np.ones(shape, bool), 1000.0, 0.0, 0.0, FilterConfig(n_members=8),
                      PerturbationSpec(coarse_m=5000.0))
    f.forecast(np.full(shape, 20.0), np.full(shape, 10.0), np.full(shape, 1.0))
    # an absurd observation is rejected as a gross error, and nothing leaves its physical bounds
    diag = f.assimilate([Obs("insitu", "theta", 5.0, 0.01, np.array([55]), 5000.0, -5000.0)])
    assert not diag[0]["used"]
    diag = f.assimilate([Obs("well", "wt_depth", -3.0, 5.0, np.array([55]), 5000.0, -5000.0)])
    assert np.all(f.wt_depth >= -1e-12)
    assert np.all(f.S >= c.Swp[None] - 1e-9) and np.all(f.S <= c.Ssat[None] + 1e-9)
