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


NO_PARAMS = dict(theta_fc_sigma=0.0, drain_tau_log_sigma=0.0, sy_log_sigma=0.0)


def _twin(assimilate, seed=7, n_days=90, pet_mm=1.5, precip_mean_mm=5.0, params=False):
    """Truth = one perturbed run; observations from it; score the filter on UNobserved cells.

    ``params=False`` turns the parameter perturbations off in truth and ensemble, so the only
    differences are forcing and the initial water table."""
    pk = {} if params else NO_PARAMS
    rng = np.random.default_rng(seed)
    shape, res = (30, 30), 1000.0
    wp, fc, sat = _envelope(shape, rng)
    hand = 3 + 15 * rng.random(shape)
    c = budget_constants(wp, fc, sat, 3.0, shape, root_depth_m=1.0, dt_days=1.0, hand_m=hand,
                         slope_tan=0.1)
    precip = rng.gamma(0.5, 2 * precip_mean_mm, (n_days, 1, 1)) * np.ones(shape)
    tmean = 8 + 3 * rng.standard_normal((n_days, 1, 1)) * np.ones(shape)
    pet = pet_mm * np.ones((n_days, *shape))
    spec = PerturbationSpec(coarse_m=8000.0, seed=seed, **pk)
    truth = SoilStateEnKF(c, np.ones(shape, bool), res, 0.0, 0.0,
                          FilterConfig(n_members=1), PerturbationSpec(coarse_m=8000.0, seed=99, **pk))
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


def test_parameter_spread_lets_theta_observations_act():
    # With per-member field capacity, drainage time and specific yield (truth drawn from the same
    # distribution), the in-situ theta observations cut the theta error on unobserved cells.
    # Known limit, recorded here so it is not rediscovered: pulling S above a member's own field
    # capacity drains into that member's water table, so with S-only theta updates the water-table
    # error does NOT fall in this twin (0.43 m open loop, 0.53 m analysis on 2026-12-03).
    ol = _twin(assimilate=False, params=True)
    da = _twin(assimilate=True, params=True)
    assert da[0] < 0.8 * ol[0], (ol, da)


def test_single_observation_equals_kalman():
    # One scalar observation, localization effectively off (rho = 1 to 1e-12), no RTPS, state far
    # from the clip bounds: the EnSRF posterior mean and covariance must be the Kalman values,
    # for every state variable, with a point operator and with a block-mean operator.
    rng = np.random.default_rng(11)
    shape, n = (5, 6), 12
    wp, fc, sat = np.full(shape, 0.1), np.full(shape, 0.25), np.full(shape, 0.45)
    c = budget_constants(wp, fc, sat, 50.0, shape, root_depth_m=1.0, dt_days=1.0)
    cfg = FilterConfig(n_members=n, rtps_alpha=0.0, gross_error_k=0.0,
                       loc_c_m={"insitu": 1e12, "smap": 1e12, "well": 1e12},
                       update_vars={"insitu": ("S", "h"), "smap": ("S", "h"), "well": ("S", "h")})
    for cells in (np.array([7]), np.array([7, 8, 13, 14])):
        f = SoilStateEnKF(c, np.ones(shape, bool), 1000.0, 0.0, 0.0, cfg, PerturbationSpec())
        f.S = 250.0 + 30.0 * rng.standard_normal((n, *shape))
        f.h = 2.0 * rng.standard_normal((n, *shape))
        X = np.concatenate([f.S.reshape(n, -1), f.h.reshape(n, -1)], axis=1)
        H = np.zeros(X.shape[1])
        H[cells] = 1.0 / (len(cells) * 1000.0)                # theta = S / z, z = 1000 mm
        P = np.cov(X, rowvar=False)
        R, y = 0.02 ** 2, 0.27
        K = P @ H / (H @ P @ H + R)
        mean_a = X.mean(0) + K * (y - X.mean(0) @ H)
        P_a = P - np.outer(K, H @ P)
        f.assimilate([Obs("insitu", "theta", y, 0.02, cells, 2000.0, -1000.0)])
        Xa = np.concatenate([f.S.reshape(n, -1), f.h.reshape(n, -1)], axis=1)
        np.testing.assert_allclose(Xa.mean(0), mean_a, rtol=1e-9, atol=1e-9)
        np.testing.assert_allclose(np.cov(Xa, rowvar=False), P_a, rtol=1e-7, atol=1e-7)


def test_parameter_perturbations_off_reproduce_shared_constants():
    rng = np.random.default_rng(5)
    shape = (8, 9)
    wp, fc, sat = _envelope(shape, rng)
    c = budget_constants(wp, fc, sat, 3.0, shape, root_depth_m=1.0, dt_days=1.0,
                         hand_m=5 + 10 * rng.random(shape), slope_tan=0.1)
    f = SoilStateEnKF(c, np.ones(shape, bool), 1000.0, 0.0, 0.0, FilterConfig(n_members=4),
                      PerturbationSpec(coarse_m=5000.0, **NO_PARAMS))
    np.testing.assert_array_equal(f.S[0], c.Sfc)
    for k in ("Sfc", "drain_step", "gw_recess"):
        np.testing.assert_allclose(f.params[k][2], np.broadcast_to(getattr(c, k), shape))
    assert np.all(f.params["specific_yield"] == c.specific_yield)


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
