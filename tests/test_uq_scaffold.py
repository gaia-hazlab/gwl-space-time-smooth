"""Observation-error budgets, P(failure) from members, ensemble scores and lagged weather members."""
import numpy as np
import pandas as pd
import pytest

from src.evaluation.ensemble_scores import (brier_score, crps_ensemble, interval_coverage,
                                            rank_histogram, reliability_table, spread_skill)
from src.models.forcing_ensemble import lagged_ensemble
from src.models.hazard_ensemble import (StrengthMembers, column_failure_probability,
                                        failure_probability, member_factor_of_safety,
                                        min_over_depths)
from src.models.obs_error import BUDGETS, ErrorTerm, ObservationErrorModel, budget
from src.models.slope_stability import factor_of_safety


# ---- observation error ----------------------------------------------------------------------------
def test_budget_refuses_missing_terms_unless_asked():
    with pytest.raises(ValueError):
        budget("well").sigma()
    s = budget("well").sigma(allow_missing=True)
    assert s == pytest.approx(np.hypot(0.25, 2.64))
    assert set(budget("dvv").missing()) == {"measurement", "thermoelastic residual", "tectonic residual"}
    assert all(m.units for m in BUDGETS.values())


def test_serial_sigma_inflates_only_correlated_terms():
    m = ObservationErrorModel("x", "m", (ErrorTerm("white", 1.0), ErrorTerm("slow", 1.0, 10.0)))
    r = np.exp(-0.1)
    assert m.serial_sigma(1.0) == pytest.approx(np.sqrt(1 + (1 + r) / (1 - r)))
    w = ObservationErrorModel("x", "m", (ErrorTerm("white", 2.0),))
    assert w.serial_sigma(1.0) == pytest.approx(2.0)


def test_serial_inflation_matches_gls_information_for_a_constant():
    """For a constant state seen N times through AR(1) noise, independent updates with the
    inflated variance give about the posterior variance of the full correlated (GLS) estimate."""
    m = ObservationErrorModel("x", "m", (ErrorTerm("slow", 1.0, 5.0),))
    t = np.arange(2000.0)
    C = m.covariance(t)
    ones = np.ones(len(t))
    var_gls = 1.0 / (ones @ np.linalg.solve(C, ones))
    var_serial = m.serial_sigma(1.0) ** 2 / len(t)
    assert var_serial == pytest.approx(var_gls, rel=0.01)


def test_with_term_and_scaled():
    d = budget("dvv").with_term("measurement", 1e-4)
    assert "measurement" not in d.missing()
    k = budget("smap").scaled(0.5)
    assert k.terms[0].sigma == pytest.approx(0.02)
    with pytest.raises(KeyError):
        budget("smap").with_term("nope", 1.0)


# ---- P(failure) -------------------------------------------------------------------------------------
def _columns(m, nz=30, seed=0):
    """Hydrostatic heads under a water table at a different depth in each member."""
    rng = np.random.default_rng(seed)
    dz = np.full(nz, 0.1)
    zc = (np.arange(nz) + 0.5) * 0.1
    wt = rng.uniform(0.3, 2.5, m)
    psi = zc[None, :] - wt[:, None]
    Se = np.where(psi >= 0, 1.0, 0.7)
    theta = 0.05 + 0.35 * Se
    return psi, theta, Se, dz, zc


def test_member_fs_equals_fs_member_by_member():
    psi, theta, Se, dz, zc = _columns(6)
    st = StrengthMembers(np.linspace(32, 40, 6), np.zeros(6), np.linspace(2e3, 2e4, 6))
    fs = member_factor_of_safety(psi, theta, Se, dz, 35.0, st)
    for i in range(6):
        ref = factor_of_safety(psi[i], theta[i], Se[i], dz, 35.0, st.phi_deg[i], 0.0,
                               st.c_root_pa[i], theta_s=0.4)
        np.testing.assert_allclose(fs[i], ref)


def test_cross_pairing_forms_every_combination():
    psi, theta, Se, dz, zc = _columns(3)
    st = StrengthMembers(np.array([30.0, 40.0]), np.zeros(2), np.zeros(2))
    fs = member_factor_of_safety(psi, theta, Se, dz, 35.0, st, pairing="cross")
    assert fs.shape[0] == 6
    np.testing.assert_allclose(fs[1], factor_of_safety(psi[0], theta[0], Se[0], dz, 35.0, 40.0, theta_s=0.4))
    with pytest.raises(ValueError):
        member_factor_of_safety(psi, theta, Se, dz, 35.0, st)        # 3 water members, 2 strengths


def test_failure_probability_counts_members_and_interval_is_sampling_only():
    fs = np.array([0.8, 0.9, 1.1, 1.2, 1.5, 2.0, np.nan, 0.95])
    out = failure_probability(fs)
    assert out["n"] == 7 and out["p"] == pytest.approx(3 / 7)
    assert out["lo"] < 3 / 7 < out["hi"]
    none = failure_probability(np.full(20, 2.0))
    assert none["p"] == 0 and none["lo"] == 0 and 0 < none["hi"] < 0.15


def test_column_probability_is_the_member_count():
    """P(failure) is the share of members whose own minimum FS over 0.5-3 m is below 1."""
    psi, theta, Se, dz, zc = _columns(30, seed=3)
    st = StrengthMembers(np.full(30, 36.0), np.zeros(30), np.full(30, 2e3))
    p = column_failure_probability(psi, theta, Se, dz, zc, 33.0, st)["p"]
    sel = (zc >= 0.5) & (zc <= 3.0)
    k = sum(factor_of_safety(psi[i], theta[i], Se[i], dz, 33.0, 36.0, 0.0, 2e3, theta_s=0.4)[sel].min() < 1
            for i in range(30))
    assert p == pytest.approx(k / 30)
    assert 0 < p < 1                  # shallow tables fail, deep ones do not
    fs_of_mean = factor_of_safety(psi.mean(0), theta.mean(0), Se.mean(0), dz, 33.0, 36.0, 0.0, 2e3,
                                  theta_s=0.4)
    assert min_over_depths(fs_of_mean, zc).shape == ()   # one verdict, no probability


# ---- ensemble scores ---------------------------------------------------------------------------------
def test_scores_on_a_calibrated_ensemble():
    rng = np.random.default_rng(7)
    n, m = 4000, 40
    mu = rng.normal(0, 1, n)
    y = mu + rng.normal(0, 1, n)
    X = mu[None] + rng.normal(0, 1, (m, n))
    assert interval_coverage(X, y, 0.9) == pytest.approx(0.9 * (m - 1) / (m + 1) + 0.0, abs=0.04)
    h = rank_histogram(X, y)
    assert h.sum() == n and h.max() / h.mean() < 1.6
    assert spread_skill(X, y) == pytest.approx(1.0, abs=0.05)
    crps_gauss = 1.0 * (2 * 0.3989422804 - 1 / np.sqrt(np.pi))   # sigma (2 phi(0) - 1/sqrt(pi)) at z = 0, on average larger
    assert crps_ensemble(X, y) > crps_gauss


def test_scores_flag_an_overconfident_ensemble():
    rng = np.random.default_rng(8)
    n, m = 2000, 16
    mu = rng.normal(0, 1, n)
    y = mu + rng.normal(0, 1, n)
    X = mu[None] + rng.normal(0, 0.3, (m, n))          # spread a third of the error
    assert interval_coverage(X, y, 0.9) < 0.5
    h = rank_histogram(X, y)
    assert h[0] + h[-1] > 0.4 * n                       # U-shaped
    assert spread_skill(X, y) > 2.5


def test_crps_fair_vs_standard():
    X = np.array([[0.0], [1.0]])
    y = np.array([0.5])
    assert crps_ensemble(X, y, fair=False) == pytest.approx(0.5 - 0.25)
    assert crps_ensemble(X, y, fair=True) == pytest.approx(0.5 - 0.5)


def test_brier_and_reliability():
    p = np.array([0.0, 0.0, 1.0, 1.0, 0.5, 0.5])
    o = np.array([0, 0, 1, 1, 1, 0])
    assert brier_score(p, o) == pytest.approx(2 * 0.25 / 6)
    rows = reliability_table(p, o, bins=(0, 0.25, 0.75, 1.0))
    assert [r["n"] for r in rows] == [2, 2, 2]
    assert rows[1]["observed"] == pytest.approx(0.5)


# ---- lagged weather members --------------------------------------------------------------------------
def _runs():
    out, temp = {}, {}
    for k, init in enumerate(pd.date_range("2025-12-01", periods=8, freq="D")):
        v = pd.date_range(init + pd.Timedelta(days=1), periods=29, freq="D")
        out[init] = pd.Series(np.full(29, float(k)), index=v)
        temp[init] = pd.Series(np.full(29, 10.0 + k), index=v)
    return out, temp


def test_lagged_ensemble_members_and_leads():
    runs, temp = _runs()
    e = lagged_ensemble(runs, "2025-12-10", 5, min_lead=1, max_lead=12, temperatures=temp)
    # runs started 12-01..12-08 cover 12-10..12-14 at leads <= 12 if started on or after 12-02
    assert e.member_ids == tuple(d.date().isoformat() for d in pd.date_range("2025-12-08", "2025-12-02", freq="-1D"))
    assert e.lead_days.min() >= 1 and e.lead_days.max() <= 12
    # each member is one run: precipitation and temperature never come from different runs
    np.testing.assert_array_equal(e.tmean_c - 10.0, e.precip_mm)


def test_lagged_ensemble_drops_incomplete_runs_and_gives_forecast_forcing():
    runs, _ = _runs()
    key = pd.Timestamp("2025-12-08")
    runs[key] = runs[key].drop(pd.Timestamp("2025-12-11"))
    e = lagged_ensemble(runs, "2025-12-10", 5, max_lead=12)
    assert "2025-12-08" not in e.member_ids
    f = e.member(0, pet_mm=np.full(5, 2.0), tmean_c=np.full(5, 5.0))
    assert f.precip_mm.shape == (5,) and f.dt_days == 1.0 and "member=" in f.source
    with pytest.raises(ValueError):
        lagged_ensemble(runs, "2026-03-01", 5)


# ---- the chain: a fire lowers root cohesion, and P(failure) rises ---------------------------------
def test_fire_raises_failure_probability_through_root_cohesion():
    from src.models.strength_state import YEAR, StrengthState
    m = 30
    psi, theta, Se, dz, zc = _columns(m, seed=3)
    s = StrengthState(m, seed=1)
    phi, c_eff = np.full(m, 36.0), np.zeros(m)
    before = StrengthMembers(phi, c_eff, s.c_root_pa())
    s.apply_event("fire", severity=1.0)
    s.step(5 * YEAR)                                   # near the root-strength minimum
    after = StrengthMembers(phi, c_eff, s.c_root_pa())
    assert np.all(after.c_root_pa < before.c_root_pa)
    p0 = column_failure_probability(psi, theta, Se, dz, zc, 33.0, before)["p"]
    p1 = column_failure_probability(psi, theta, Se, dz, zc, 33.0, after)["p"]
    assert p1 > p0
