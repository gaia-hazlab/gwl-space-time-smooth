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

Written with AI assistance (Claude Code), task C of the overnight run of 2026-12-07.
"""
from __future__ import annotations

import numpy as np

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
