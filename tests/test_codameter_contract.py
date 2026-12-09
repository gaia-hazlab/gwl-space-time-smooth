"""What this repository needs from codameter, pinned after the 0.1.0 -> 0.4.0 upgrade (2026-12-07).

codameter 0.4.0 (d932bc9, BREAKING) made dv/v physical in every estimator: a faster medium gives a
positive dv/v. Version 0.1.0 (the old pin, b182e2f) returned -dv/v from all seven estimators. The
repository's own stretching (``dvv.stretching_dvv``) was fixed separately in PR #371. These tests
hold both to the same convention on the same waveform, so neither can drift alone.

The call-site audit found that the repository calls only ``uq_depth``, ``uq_measurement`` and
``kernels``, and those modules did not change between b182e2f and v0.4.0 (``git diff`` is empty).
No repository code negated codameter output, so no negation had to be removed.

Written with AI assistance (Claude Code), task C of the overnight run of 2026-12-07.
"""
from __future__ import annotations

import numpy as np
from scipy import signal

from src.models import dvv


def _coda(sr=50.0, seed=3):
    lags = np.arange(-40.0, 40.0, 1.0 / sr)
    rng = np.random.RandomState(seed)
    sos = signal.butter(4, [1.0, 4.0], btype="band", fs=sr, output="sos")
    return lags, signal.sosfiltfilt(sos, rng.randn(lags.size)) * np.exp(-np.abs(lags) / 15.0)


def test_codameter_is_at_least_0_4_0():
    import codameter
    major, minor = (int(p) for p in codameter.__version__.split(".")[:2])
    assert (major, minor) >= (0, 4), codameter.__version__


def test_codameter_stretching_sign_matches_repo_stretching():
    """Same synthetic, built from travel times: a velocity v(1+d) moves an arrival at t to t/(1+d).
    codameter and the repository must both return +d (to second order in d)."""
    from codameter.synthetic_demo import measure_stretching

    sr = 50.0
    lags, ref = _coda(sr)
    for true in (+0.005, -0.005):
        cur = np.interp(lags * (1.0 + true), lags, ref)
        got_repo, _ = dvv.stretching_dvv(cur, ref, lags, (5.0, 30.0))
        got_cm, cc = measure_stretching(cur[None, :], ref, lags, band=(1.0, 4.0), fs=sr,
                                        window=(5.0, 30.0))
        assert np.sign(got_repo) == np.sign(true)
        assert np.sign(got_cm[0]) == np.sign(true)
        # first-order (repo) and exact (codameter) maps differ by about d^2 = 2.5e-5
        assert abs(got_cm[0] - true) < 2e-4 and abs(got_repo - true) < 2e-4
        assert abs(got_cm[0] - got_repo) < 2e-4


def test_codameter_impose_and_measure_round_trip_is_physical():
    """codameter's own generator and estimator agree with each other and with the physical sign."""
    from codameter.synthetic_demo import impose_dvv, measure_stretching

    sr = 50.0
    lags, ref = _coda(sr)
    cur = impose_dvv(ref, lags, +0.004)                  # velocity increase
    got, _ = measure_stretching(cur[None, :], ref, lags, band=(1.0, 4.0), fs=sr,
                                window=(5.0, 30.0))
    assert got[0] > 0 and abs(got[0] - 0.004) < 2e-4
