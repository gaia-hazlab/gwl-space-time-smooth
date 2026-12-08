"""Tests for the dv/v stream of the soil-state filter (Stage 2 of the dv/v assimilation design).

  1. dv/v off reproduces the filter of main (29ab772) bit for bit on a small synthetic domain. The
     reference is a frozen copy of main's analysis code (``_MainAnalysis`` below), so the test needs
     no checkout of main.
  2. A linear-Gaussian case: one cell, a linear operator, the offset in the state, a fixed gain.
     The EnSRF posterior equals the Kalman posterior computed from the ensemble's own prior
     covariance, and approaches the analytic posterior for a large ensemble.
  3. A known gain and offset are recovered when the state is well known.
  4. A thinned series with errors correlated over 3 days gives a normalised innovation variance
     near 1.
  5. (added after the pre-PR review) The 3-day stack the filter predicts is the trailing mean of the
     operator on each member's footprint-mean water table, across days with well and dv/v analyses
     and RTPS; ``reference="member_window"`` ignores a constant level error that the fixed
     reference state turns into increments; bad dv/v input raises.

Written with AI assistance (Claude Code), task C of the overnight run of 2026-12-07.
"""
from __future__ import annotations

import numpy as np
import pytest

from src.models.soil_state_enkf import (DvvConfig, FilterConfig, Obs, PerturbationSpec,
                                        SoilStateEnKF)
from src.models.water_budget import budget_constants


class LinearOp:
    """Stand-in operator: dv/v_b = -a_b (wt_ref - wt) = -a_b h for every station; ignores theta, SWE."""

    def __init__(self, n=1, a=(1e-3, 2e-3, 4e-3), wt_ref=10.0):
        self.n, self.a, self.wt_ref = n, np.asarray(a, float), wt_ref

    @property
    def n_bands(self):
        return len(self.a)

    def band_dvv(self, s, theta, wt, swe=0.0):
        return -np.outer(self.wt_ref - np.atleast_1d(np.asarray(wt, float)), self.a)


class _MainAnalysis(SoilStateEnKF):
    """predict, assimilate, _rtps and _clip exactly as on main at 29ab772 (frozen reference)."""

    def predict(self, ob):
        flat = (self.theta if ob.var == "theta" else self.wt_depth).reshape(self.cfg.n_members, -1)
        return np.nanmean(flat[:, ob.cells], axis=1)

    def assimilate(self, obs_list):
        n = self.cfg.n_members
        prior_sd = {"S": np.nanstd(self.S, axis=0), "h": np.nanstd(self.h, axis=0)}
        out = []
        for ob in obs_list:
            ye = self.predict(ob)
            if not np.all(np.isfinite(ye)):
                out.append(dict(site=ob.site, kind=ob.kind, used=False, reason="no state"))
                continue
            ybar = ye.mean()
            yp = ye - ybar
            var_y = yp @ yp / (n - 1)
            R = ob.sigma ** 2
            innov = ob.value - ybar
            if self.cfg.gross_error_k > 0 and abs(innov) > self.cfg.gross_error_k * np.sqrt(var_y + R):
                out.append(dict(site=ob.site, kind=ob.kind, used=False, reason="gross error",
                                innov=innov, var_y=var_y, R=R))
                continue
            win = self._window(ob.x, ob.y, self.cfg.loc_c_m[ob.kind])
            if win is None:
                out.append(dict(site=ob.site, kind=ob.kind, used=False, reason="off grid"))
                continue
            (rs, cs), rho = win
            alpha = 1.0 / (1.0 + np.sqrt(R / (var_y + R)))
            for name in self.cfg.update_vars[ob.kind]:
                X = getattr(self, name)[:, rs, cs]
                xbar = X.mean(axis=0)
                Xp = X - xbar
                cov = np.tensordot(yp, Xp, axes=(0, 0)) / (n - 1)
                K = rho * cov / (var_y + R)
                K = np.where(np.isfinite(K), K, 0.0)
                X_new = (xbar + K * innov)[None] + Xp - alpha * K[None] * yp[:, None, None]
                getattr(self, name)[:, rs, cs] = X_new
            self._clip()
            out.append(dict(site=ob.site, kind=ob.kind, used=True, innov=innov, var_y=var_y, R=R,
                            ybar=ybar))
        if any(o["used"] for o in out):
            self._rtps(prior_sd)
            self._clip()
        return out

    def _rtps(self, prior_sd):
        a = self.cfg.rtps_alpha
        if a <= 0:
            return
        for name in ("S", "h"):
            X = getattr(self, name)
            mean = np.nanmean(X, axis=0)
            sd_a = np.nanstd(X, axis=0)
            with np.errstate(invalid="ignore", divide="ignore"):
                f = np.where(sd_a > 0, a * (prior_sd[name] - sd_a) / sd_a + 1.0, 1.0)
            setattr(self, name, mean[None] + f[None] * (X - mean[None]))

    def _clip(self):
        Swp = np.broadcast_to(self.c.Swp, self.shape)[None]
        Ssat = np.broadcast_to(self.c.Ssat, self.shape)[None]
        self.S = np.clip(self.S, Swp, Ssat)
        wt0 = np.broadcast_to(self.c.wt0, self.shape)[None]
        self.h = np.minimum(self.h, wt0)
        self._fill_invalid()


def _small_domain(seed=3, shape=(12, 10)):
    rng = np.random.default_rng(seed)
    wp = 0.08 + 0.04 * rng.random(shape)
    c = budget_constants(wp, wp + 0.18, wp + 0.38, 3.0, shape, root_depth_m=1.0, dt_days=1.0,
                         hand_m=3 + 15 * rng.random(shape), slope_tan=0.1)
    valid = np.ones(shape, bool)
    valid[0, :3] = False                                # a few invalid cells, as over water
    days = 10
    forcing = (rng.gamma(0.5, 10.0, (days, *shape)), 6 + 3 * rng.standard_normal((days, *shape)),
               1.5 + rng.random((days, *shape)))
    return c, valid, forcing, rng


def _run(cls, attach, n_days=10):
    c, valid, (P, T, E), rng = _small_domain()
    res = 1000.0
    f = cls(c, valid, res, 0.0, 0.0, FilterConfig(n_members=8), PerturbationSpec(coarse_m=4000.0))
    if attach:
        f.attach_dvv(LinearOp(n=2), [np.array([25, 26]), np.array([88])], DvvConfig())
    orng = np.random.default_rng(1)
    for d in range(n_days):
        f.forecast(P[d], T[d], E[d])
        if attach:
            f.dvv_step()
        obs = [Obs("well", "wt_depth", 3.0 + 0.3 * orng.standard_normal(), 0.25, np.array([cell]),
                   (cell % 10) * res, -(cell // 10) * res, f"w{cell}") for cell in (34, 71, 105)]
        obs.append(Obs("insitu", "theta", 0.3 + 0.02 * orng.standard_normal(), 0.03,
                       np.array([57]), 7 * res, -5 * res, "p57"))
        f.assimilate(obs)
        if attach:
            f.push_dvv_history()
    return f


def test_dvv_off_reproduces_main_bit_for_bit():
    ref = _run(_MainAnalysis, attach=False)
    new = _run(SoilStateEnKF, attach=False)
    np.testing.assert_array_equal(new.S, ref.S)
    np.testing.assert_array_equal(new.h, ref.h)
    np.testing.assert_array_equal(new.swe, ref.swe)
    # attached, with its own random stream, but no dv/v observation: the soil state is unchanged
    att = _run(SoilStateEnKF, attach=True)
    np.testing.assert_array_equal(att.S, ref.S)
    np.testing.assert_array_equal(att.h, ref.h)


def _one_cell(n, dcfg, wt0=10.0, h_sigma=1.0, seed=0):
    c = budget_constants(np.full((1, 1), 0.1), np.full((1, 1), 0.25), np.full((1, 1), 0.45), wt0,
                         (1, 1), root_depth_m=1.0, dt_days=1.0)
    cfg = FilterConfig(n_members=n, rtps_alpha=0.0, gross_error_k=0.0)
    f = SoilStateEnKF(c, np.ones((1, 1), bool), 1000.0, 0.0, 0.0, cfg,
                      PerturbationSpec(wt0_sigma_m=h_sigma, seed=seed))
    f.attach_dvv(LinearOp(n=1, wt_ref=wt0), [np.array([0])], dcfg)
    return f


def test_linear_gaussian_case_matches_kalman():
    """y = -a h + o + e with h, o in the state and g fixed at 1: linear and Gaussian."""
    n, sig_o, R_sd, y = 4000, 1e-3, 5e-4, -2.5e-3
    dcfg = DvvConfig(gain_log_sigma=0.0, offset_sigma=sig_o, offset_walk_sigma=0.0, stack_days=1,
                     loc_c_m=1e12)
    f = _one_cell(n, dcfg)
    a = f.dvv_op.a[1]
    X = np.column_stack([f.h.reshape(n), f.dvv_o[:, 0, 1]])
    H = np.array([-a, 1.0])
    P = np.cov(X, rowvar=False)
    K = P @ H / (H @ P @ H + R_sd ** 2)
    mean_a = X.mean(0) + K * (y - X.mean(0) @ H)
    P_a = P - np.outer(K, H @ P)
    f.assimilate([Obs("dvv", "dvv", y, R_sd, np.array([0]), 0.0, 0.0, "s0", station=0, band=1)])
    Xa = np.column_stack([f.h.reshape(n), f.dvv_o[:, 0, 1]])
    np.testing.assert_allclose(Xa.mean(0), mean_a, rtol=1e-9, atol=1e-12)
    np.testing.assert_allclose(np.cov(Xa, rowvar=False), P_a, rtol=1e-7, atol=1e-14)
    np.testing.assert_array_equal(f.dvv_g, 1.0)                     # zero prior spread: untouched
    # analytic posterior from the true prior, h ~ N(0, 1), o ~ N(0, sig_o^2), independent
    P0 = np.diag([1.0, sig_o ** 2])
    K0 = P0 @ H / (H @ P0 @ H + R_sd ** 2)
    for j in range(2):                               # within 0.03 prior sd of the analytic mean
        assert abs(Xa.mean(0)[j] - (K0 * y)[j]) < 0.03 * np.sqrt(P0[j, j]), (j, Xa.mean(0), K0 * y)
    np.testing.assert_allclose(np.diag(np.cov(Xa, rowvar=False)), np.diag(P0 - np.outer(K0, H @ P0)),
                               rtol=0.1)


def test_gain_and_offset_recovered_when_the_state_is_known():
    """Truth g = 1.6 and o = (+2e-3, -1e-3, +5e-4); the ensemble's water table is held near the
    truth each day, so the dv/v series informs g and o only."""
    n, days = 64, 240
    g_true, o_true = 1.6, np.array([2e-3, -1e-3, 5e-4])
    dcfg = DvvConfig(stack_days=1, offset_walk_sigma=0.0, loc_c_m=1e12)
    f = _one_cell(n, dcfg)
    rng = np.random.default_rng(5)
    a = f.dvv_op.a
    for t in range(days):
        h_true = 1.0 * np.sin(2 * np.pi * t / 40.0)
        f.h[:] = (h_true + 0.03 * rng.standard_normal(n))[:, None, None]
        for b in range(3):
            y = g_true * (-a[b] * h_true) + o_true[b] + 1e-4 * rng.standard_normal()
            f.assimilate([Obs("dvv", "dvv", y, 1e-4, np.array([0]), 0.0, 0.0, "s0", station=0,
                              band=b)])
    assert abs(f.dvv_g[:, 0].mean() - g_true) < 0.05 * g_true, f.dvv_g[:, 0].mean()
    np.testing.assert_allclose(f.dvv_o[:, 0, :].mean(0), o_true, atol=2e-4)


def test_thinned_correlated_errors_give_innovation_variance_near_one():
    """Truth and members follow the same AR(1) water table; dv/v errors are AR(1) with a 3-day
    correlation time and are assimilated every third day with white R."""
    n, days, sd = 48, 1500, 2e-4
    dcfg = DvvConfig(gain_log_sigma=0.0, offset_sigma=2e-4, offset_walk_sigma=0.0, stack_days=1,
                     loc_c_m=1e12)
    f = _one_cell(n, dcfg, h_sigma=0.5, seed=2)
    rng = np.random.default_rng(9)
    phi, q = np.exp(-1 / 30.0), 0.5 * np.sqrt(1 - np.exp(-2 / 30.0))
    rho_e = np.exp(-1 / 3.0)
    h_true, e, z = 0.0, 0.0, []
    o_true = 1e-4
    a = f.dvv_op.a[2]
    for t in range(days):
        h_true = phi * h_true + q * rng.standard_normal()
        f.h = phi * f.h + q * rng.standard_normal((n, 1, 1))
        e = rho_e * e + sd * np.sqrt(1 - rho_e ** 2) * rng.standard_normal()
        if t % 3 == 0:
            y = -a * h_true + o_true + e
            d = f.assimilate([Obs("dvv", "dvv", y, sd, np.array([0]), 0.0, 0.0, "s0", station=0,
                                  band=2)])[0]
            if t > 150:
                z.append(d["innov"] ** 2 / (d["var_y"] + d["R"]))
    niv = float(np.mean(z))
    assert 0.75 < niv < 1.35, (niv, len(z))


def test_stack_prediction_is_the_trailing_mean_over_analysed_days():
    """stack_days = 3, two stations (one with a two-cell footprint), wells and dv/v assimilated every
    day with RTPS on: the prediction is g (mean over the last two analysed days and today's forecast
    of -a (wt_ref - footprint-mean wt_depth)) + o, member by member."""
    c, valid, (P, T, E), _ = _small_domain()
    res = 1000.0
    f = SoilStateEnKF(c, valid, res, 0.0, 0.0, FilterConfig(n_members=8), PerturbationSpec(coarse_m=4000.0))
    foot = [np.array([25, 26]), np.array([88])]
    f.attach_dvv(LinearOp(n=2), foot, DvvConfig(stack_days=3))
    a, wt_ref, n = f.dvv_op.a, f.dvv_op.wt_ref, 8
    hist = {0: [], 1: []}
    orng = np.random.default_rng(1)
    for d in range(10):
        f.forecast(P[d], T[d], E[d])
        f.dvv_step()
        wt = f.wt_depth.reshape(n, -1)
        obs = []
        for s, cells in enumerate(foot):
            today = wt[:, cells].mean(axis=1)
            mean_wt = np.mean(np.stack(hist[s][-2:] + [today]), axis=0)
            for b in range(3):
                ob = Obs("dvv", "dvv", -2e-3 + 5e-4 * orng.standard_normal(), 2e-4, cells,
                         (cells[0] % 10) * res, -(cells[0] // 10) * res, f"s{s}", station=s, band=b)
                expected = f.dvv_g[:, s] * (-a[b] * (wt_ref - mean_wt)) + f.dvv_o[:, s, b]
                np.testing.assert_allclose(f.predict(ob), expected, rtol=1e-12, atol=1e-15)
                if b == 2:
                    obs.append(ob)
        obs += [Obs("well", "wt_depth", 3.0 + 0.3 * orng.standard_normal(), 0.25, np.array([cell]),
                    (cell % 10) * res, -(cell // 10) * res, f"w{cell}") for cell in (34, 71)]
        diags = f.assimilate(obs)
        assert any(dg["used"] and dg["kind"] == "dvv" for dg in diags)
        f.push_dvv_history()
        wt = f.wt_depth.reshape(n, -1)
        for s, cells in enumerate(foot):
            hist[s].append(wt[:, cells].mean(axis=1))


def _level_twin(reference, n=64, bias=0.5, g_true=1.3, days=120, window=30, seed=0):
    """One cell, LinearOp. The truth water table is L + sin; every member carries the same level error
    ``bias`` plus a fixed perturbation. The data are the truth's 3-day stack minus its mean over the
    first ``window`` days, times g_true; dv/v is assimilated (4-8 Hz) after the window. The members are
    reset to their trajectory each day, so the increment is what that day's analysis wanted."""
    dcfg = DvvConfig(stack_days=3, offset_walk_sigma=0.0, loc_c_m=1e12, reference=reference)
    f = _one_cell(n, dcfg)
    rng = np.random.default_rng(seed)
    a = f.dvv_op.a[2]
    e = 0.3 * rng.standard_normal(n)
    t = np.arange(days)
    h_true = 2.0 + np.sin(2 * np.pi * t / 30.0)
    stack = np.array([h_true[max(0, k - 2):k + 1].mean() for k in t])
    ref_true = stack[:window].mean()
    if reference == "member_window":
        f.dvv_reference_start()
    inc = []
    for k in t:
        f.h[:] = (h_true[k] + bias + e + 0.05 * rng.standard_normal(n))[:, None, None]
        if k >= window:
            y = g_true * (-a) * (stack[k] - ref_true) + 2e-4 * rng.standard_normal()
            before = f.h.mean()
            f.assimilate([Obs("dvv", "dvv", y, 2e-4, np.array([0]), 0.0, 0.0, "s0", station=0, band=2)])
            inc.append(f.h.mean() - before)
        f.push_dvv_history()
        if reference == "member_window" and k == window - 1:
            f.dvv_reference_end()
    return float(np.mean(np.abs(inc))), float(f.dvv_g[:, 0].mean())


def test_member_window_reference_ignores_a_constant_level_error():
    """Relative data against a member-referenced prediction: the 0.5 m level error cancels, the
    analysis leaves the level nearly alone and the gain is learned. Against the operator's fixed
    reference state the same data move the level every day and pull the gain away from the truth."""
    inc_mw, g_mw = _level_twin("member_window")
    inc_rs, g_rs = _level_twin("reference_state")
    assert inc_mw < 0.05, inc_mw                      # under 10 % of the level error, per analysis
    assert abs(g_mw - 1.3) < 0.05 * 1.3, g_mw
    assert inc_rs > 0.2, inc_rs                       # the contrast the mode exists for
    assert abs(g_rs - 1.3) > 0.2, g_rs


def test_dvv_input_is_validated():
    c = budget_constants(np.full((1, 1), 0.1), np.full((1, 1), 0.25), np.full((1, 1), 0.45), 10.0,
                         (1, 1), root_depth_m=1.0, dt_days=1.0)
    bare = SoilStateEnKF(c, np.ones((1, 1), bool), 1000.0, 0.0, 0.0, FilterConfig(n_members=4),
                         PerturbationSpec())
    ob = Obs("dvv", "dvv", 0.0, 2e-4, np.array([0]), 0.0, 0.0, "s0", station=0, band=0)
    with pytest.raises(ValueError, match="no dv/v operator"):
        bare.predict(ob)
    with pytest.raises(ValueError, match="unknown observation variable"):
        bare.predict(Obs("x", "vs30", 0.0, 1.0, np.array([0]), 0.0, 0.0))
    f = _one_cell(4, DvvConfig())
    for st_, b in ((1, 0), (-1, 0), (0, 3), (0, -1)):
        with pytest.raises(ValueError, match="out of range"):
            f.predict(Obs("dvv", "dvv", 0.0, 2e-4, np.array([0]), 0.0, 0.0, "s0", station=st_, band=b))
    with pytest.raises(ValueError, match="member_window"):
        f.dvv_reference_start()
    with pytest.raises(ValueError, match="DvvConfig.reference"):
        _one_cell(4, DvvConfig(reference="window"))
    g = _one_cell(4, DvvConfig(reference="member_window"))
    with pytest.raises(ValueError, match="has not been closed"):
        g.predict(ob)
    with pytest.raises(ValueError, match="not open or holds no day"):
        g.dvv_reference_end()
    g.dvv_reference_start()
    with pytest.raises(ValueError, match="not open or holds no day"):
        g.dvv_reference_end()
