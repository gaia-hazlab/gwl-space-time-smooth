"""Tests for the synthetic strength and disturbance transition library (#190a).

Produced with AI assistance (Claude Code).
"""
import numpy as np
import pytest

from src.models.strength_state import (
    YEAR,
    FirewallError,
    StrengthPriors,
    StrengthState,
    check_trigger_inputs,
    snieder_relaxation,
)


def _state(n=40, shape=(), seed=3):
    return StrengthState(n, shape, seed=seed)


def test_markov_two_steps_equal_one_double_step():
    a, b = _state(shape=(2, 3)), _state(shape=(2, 3))
    for s in (a, b):
        s.apply_event("earthquake", amplitude=0.02)
        s.apply_event("fire", severity=np.array([[1.0, 0.5, 0.0], [0.2, 1.0, 0.7]]))
    a.step(5.0)
    a.step(5.0)
    b.step(10.0)
    np.testing.assert_allclose(a.modes, b.modes, rtol=1e-12, atol=0)
    np.testing.assert_allclose(a.t_fire, b.t_fire, rtol=0, atol=1e-12)
    np.testing.assert_allclose(a.root_multiplier(), b.root_multiplier(), rtol=1e-12)
    np.testing.assert_allclose(a.infiltration_factor(), b.infiltration_factor(), rtol=1e-12)


def _damage_curve(s, times):
    """Damage after a unit jump, sampled at increasing times, by stepping the recursion."""
    s.apply_event("earthquake", amplitude=1.0)
    out, now = [], 0.0
    for t in times:
        s.step(t - now)
        now = t
        out.append(s.damage().copy())
    return np.array(out)                          # (n_times, n)


def test_mode_bank_matches_analytic_curve_within_5_percent():
    # the #121 audit acceptance: within 5 % over [10 tau_min, 0.1 tau_max]
    s = _state(n=30)
    times = np.geomspace(1.0, 20 * YEAR, 200)
    d = _damage_curve(s, times)
    r = snieder_relaxation(times[:, None], s.tau_min[None], s.tau_max[None])
    inside = (times[:, None] >= 10 * s.tau_min[None]) & (times[:, None] <= 0.1 * s.tau_max[None])
    assert inside.sum() > 100
    rel = np.abs(d - r) / r
    assert rel[inside].max() < 0.05


def test_recovery_is_linear_in_log_time():
    s = _state(n=40)
    times = np.geomspace(1.0, 20 * YEAR, 400)
    d = _damage_curve(s, times)
    wide = np.flatnonzero(s.tau_max / s.tau_min >= 1000)   # at least a decade of window
    assert wide.size >= 10
    for k in wide:
        sel = (times >= 10 * s.tau_min[k]) & (times <= 0.1 * s.tau_max[k])
        x, y = np.log(times[sel]), d[sel, k]
        slope, icpt = np.polyfit(x, y, 1)
        expected = -1.0 / np.log(s.tau_max[k] / s.tau_min[k])
        assert slope == pytest.approx(expected, rel=0.10)
        resid = y - (slope * x + icpt)
        assert 1 - resid.var() / y.var() > 0.99


def test_root_cohesion_falls_then_recovers():
    s = _state(n=50)
    s.apply_event("fire", severity=1.0)
    times = np.arange(0, 40 * YEAR, 30.0)
    m = []
    now = 0.0
    for t in times:
        s.step(t - now)
        now = t
        m.append(s.root_multiplier().copy())
    m = np.array(m)                                         # (n_times, n)
    assert np.all(m[0] == 1.0)
    i_min = m.argmin(axis=0)
    # non-monotonic: the minimum is in the interior, after the fire, then cohesion recovers
    assert np.all((i_min > 0) & (i_min < len(times) - 1))
    assert np.all(m[-1] > 0.9)
    assert np.all(m.min(axis=0) < 0.5)
    assert np.all(m <= 1.0 + 1e-12)


def test_unburned_cells_keep_full_root_cohesion():
    s = _state(n=5, shape=(3,))
    s.apply_event("fire", severity=1.0, footprint=np.array([1.0, 0.0, 0.0]))
    s.step(5 * YEAR)
    m = s.root_multiplier()
    assert np.all(m[:, 1:] == 1.0)
    assert np.all(m[:, 0] < 1.0)
    assert np.all(s.infiltration_factor()[:, 1:] == 1.0)


def test_repellency_recovers_monotonically():
    s = _state(n=30)
    s.apply_event("fire", severity=0.8)
    f, now = [], 0.0
    for t in np.arange(0, 8 * YEAR, 20.0):
        s.step(t - now)
        now = t
        f.append(s.infiltration_factor().copy())
    f = np.array(f)
    assert np.all(np.diff(f, axis=0) >= 0)
    assert np.all(f[0] < 1.0)
    assert np.all(f <= 1.0)


def test_seeded_members_repeat_and_differ():
    a, b, c = _state(seed=11), _state(seed=11), _state(seed=12)
    for s in (a, b, c):
        s.apply_event("earthquake")                     # jumps drawn from the prior
        s.apply_event("fire", severity=1.0)
        s.step(400.0)
    np.testing.assert_array_equal(a.damage(), b.damage())
    np.testing.assert_array_equal(a.c_root_pa(), b.c_root_pa())
    assert not np.array_equal(a.damage(), c.damage())
    assert np.unique(a.c_root0).size == a.n                    # members differ
    assert np.unique(a.damage()).size == a.n


def test_member_identity_survives_restart():
    a = _state(seed=5)
    a.apply_event("earthquake")
    a.step(30.0)
    d = a.state_dict()
    b = _state(seed=99)
    b.load_state_dict(d)
    for s in (a, b):
        s.apply_event("earthquake")                       # uses the restored RNG stream
        s.step(30.0)
    np.testing.assert_array_equal(a.damage(), b.damage())


# ---- prior predictive envelopes against the cited ranges -------------------------------------

def test_prior_root_cohesion_envelope():
    s = _state(n=400, seed=1)
    c0 = s.c_root_pa()
    # Schmidt et al. 2001, PNW conifer forest: 2-25 kPa (via the #134 audit)
    assert c0.min() >= 2e3 and c0.max() <= 25e3
    s.apply_event("fire", severity=1.0)
    times = np.arange(0, 30 * YEAR, 15.0)
    c, now = [], 0.0
    for t in times:
        s.step(t - now)
        now = t
        c.append(s.c_root_pa().copy())
    c = np.array(c)
    t_min = times[c.argmin(axis=0)] / YEAR
    # Sidle 1992 (via the audit): minimum about 3-10 years after stand death
    assert t_min.min() >= 3.0 and t_min.max() <= 10.0
    # clearcut values 1-7 kPa (Schmidt et al. 2001): the minimum stays below the upper value
    assert c.min(axis=0).max() <= 7e3


def test_prior_repellency_envelope():
    s = _state(n=400, seed=2)
    s.apply_event("fire", severity=1.0)
    cut0 = 1.0 - s.infiltration_factor()
    s.step(1 * YEAR)
    left_1yr = (1.0 - s.infiltration_factor()) / cut0
    s.step(5 * YEAR)
    left_6yr = (1.0 - s.infiltration_factor()) / cut0
    # 03c:68: recovery ~2-4, up to ~6 years; the #122 audit: 1-4 years
    assert left_1yr.min() > 0.10            # not gone within the first year
    assert left_6yr.max() < 0.05            # gone by six years


def test_prior_healing_times_span_days_to_years():
    s = _state(n=400, seed=4)
    p = StrengthPriors()
    # 03c:67 "log-linear, days -> years": tau_min in days, tau_max in years
    assert s.tau_min.min() >= p.tau_min_days[0] and s.tau_min.max() <= p.tau_min_days[1]
    assert s.tau_max.min() >= p.tau_max_days[0] and s.tau_max.max() <= p.tau_max_days[1]
    assert s.tau_max.min() >= 1 * YEAR
    # every member has a non-empty log-linear stretch [10 tau_min, 0.1 tau_max]
    assert np.all(s.tau_max / s.tau_min >= 100)


def test_firewall_blocks_damage_from_triggering():
    check_trigger_inputs(["wt_depth", "pore_pressure", "vs30"])
    with pytest.raises(FirewallError):
        check_trigger_inputs(["wt_depth", "damage"])
    with pytest.raises(FirewallError):
        check_trigger_inputs(["stiffness_loss"])


def test_bad_inputs_raise():
    s = _state(n=3)
    with pytest.raises(ValueError):
        s.apply_event("flood")
    with pytest.raises(ValueError):
        s.apply_event("fire", severity=1.5)
    with pytest.raises(ValueError):
        s.step(-1.0)


def test_c_root_feeds_factor_of_safety():
    from src.models.slope_stability import factor_of_safety
    s = _state(n=4)
    nz = 5
    dz = np.full(nz, 0.2)
    psi = np.full((s.n, nz), -1.0)
    theta = np.full((s.n, nz), 0.25)
    se = np.full((s.n, nz), 0.6)
    fs_before = factor_of_safety(psi, theta, se, dz, 35.0, 35.0, c_root=s.c_root_pa()[:, None])
    s.apply_event("fire", severity=1.0)
    s.step(5 * YEAR)
    fs_after = factor_of_safety(psi, theta, se, dz, 35.0, 35.0, c_root=s.c_root_pa()[:, None])
    assert fs_before.shape == (s.n, nz)
    assert np.all(fs_after < fs_before)
