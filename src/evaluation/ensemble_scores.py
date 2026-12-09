"""Scores for an ensemble against observations it never saw: is the spread honest?

``coverage.py`` scores a Gaussian (mean, sigma). The filter's output is a set of members, and the
variables that matter for hazard (soil water near saturation, FS near 1) are not Gaussian, so these
scores work from the members directly:

  - ``interval_coverage``: the share of observations inside the central interval spanned by the
    member quantiles. With m members the nominal levels are coarse; 90 % needs m >= 20 to mean
    much.
  - ``rank_histogram``: where each observation falls among the sorted members (Talagrand). Flat is
    calibrated; U-shaped is too narrow; a slope is a bias. Ties are broken at random.
  - ``crps_ensemble``: the continuous ranked probability score of the empirical ensemble, by
    default the "fair" estimator (Ferro 2014), which does not reward small ensembles.
  - ``spread_skill``: RMSE of the ensemble mean over the RMS spread, with the (m + 1) / m factor
    so that a calibrated ensemble scores 1. With an observation error sigma_o the target is
    sqrt(1 + sigma_o^2 / spread^2), and ``sigma_obs`` puts that into the score.
  - ``brier_score`` and ``reliability_table``: for threshold probabilities such as P(failure)
    against observed events (landslide reports). Reliability needs many events per bin; with the
    14-31 storm reports available today (docs/slope_hydromechanics.md) it will be noisy.

Observations here must be held out: scores on assimilated observations measure the fit, not the
uncertainty.

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

import numpy as np


def _members_obs(members, y):
    X = np.asarray(members, dtype="float64")
    y = np.asarray(y, dtype="float64")
    if X.shape[1:] != y.shape:
        raise ValueError(f"members {X.shape} do not match observations {y.shape} after the member axis")
    return X, y


def interval_coverage(members, y, level=0.9):
    """Share of finite observations inside the central ``level`` interval of the members."""
    X, y = _members_obs(members, y)
    a = (1.0 - level) / 2.0
    lo, hi = np.nanquantile(X, [a, 1.0 - a], axis=0)
    ok = np.isfinite(y) & np.isfinite(lo)
    return float(np.mean((y[ok] >= lo[ok]) & (y[ok] <= hi[ok])))


def rank_histogram(members, y, rng=None):
    """Counts of the observation's rank among m members, 0..m (length m + 1)."""
    X, y = _members_obs(members, y)
    rng = np.random.default_rng(0) if rng is None else rng
    m = X.shape[0]
    ok = np.isfinite(y) & np.all(np.isfinite(X), axis=0)
    Xo, yo = X[:, ok], y[ok]
    below = (Xo < yo).sum(axis=0)
    ties = (Xo == yo).sum(axis=0)
    rank = below + np.floor(rng.random(yo.shape) * (ties + 1)).astype(int)
    return np.bincount(rank, minlength=m + 1)


def crps_ensemble(members, y, fair=True):
    """Mean CRPS of the empirical ensemble over finite observations.

    CRPS = E|X - y| - 1/2 E|X - X'|; the fair version divides the second sum by m (m - 1)
    instead of m^2.
    """
    X, y = _members_obs(members, y)
    m = X.shape[0]
    ok = np.isfinite(y) & np.all(np.isfinite(X), axis=0)
    Xo, yo = X[:, ok], y[ok]
    t1 = np.mean(np.abs(Xo - yo), axis=0)
    Xs = np.sort(Xo, axis=0)
    # sum_{i,j} |x_i - x_j| = 2 * sum_k (2k - m - 1) x_(k), k = 1..m
    w = (2 * np.arange(1, m + 1) - m - 1)[:, None]
    pair_sum = 2.0 * np.sum(w * Xs, axis=0)
    t2 = pair_sum / (2.0 * m * (m - 1) if fair else 2.0 * m * m)
    return float(np.mean(t1 - t2))


def spread_skill(members, y, sigma_obs=0.0):
    """RMSE of the mean / sqrt(((m + 1) / m) spread^2 + sigma_obs^2); 1 is calibrated."""
    X, y = _members_obs(members, y)
    m = X.shape[0]
    ok = np.isfinite(y) & np.all(np.isfinite(X), axis=0)
    Xo, yo = X[:, ok], y[ok]
    rmse = np.sqrt(np.mean((Xo.mean(axis=0) - yo) ** 2))
    var = np.mean(Xo.var(axis=0, ddof=1))
    return float(rmse / np.sqrt((m + 1) / m * var + sigma_obs ** 2))


def brier_score(p, o):
    """Mean of (p - o)^2 for forecast probabilities p and outcomes o in {0, 1}."""
    p = np.asarray(p, dtype="float64")
    o = np.asarray(o, dtype="float64")
    ok = np.isfinite(p) & np.isfinite(o)
    return float(np.mean((p[ok] - o[ok]) ** 2))


def reliability_table(p, o, bins=(0.0, 0.1, 0.3, 0.5, 0.7, 0.9, 1.0)):
    """Per probability bin: number of forecasts, mean forecast probability, observed frequency."""
    p = np.asarray(p, dtype="float64")
    o = np.asarray(o, dtype="float64")
    ok = np.isfinite(p) & np.isfinite(o)
    p, o = p[ok], o[ok]
    edges = np.asarray(bins, dtype="float64")
    idx = np.clip(np.digitize(p, edges[1:-1], right=False), 0, len(edges) - 2)
    rows = []
    for b in range(len(edges) - 1):
        s = idx == b
        rows.append({"bin": (float(edges[b]), float(edges[b + 1])), "n": int(s.sum()),
                     "p_mean": float(p[s].mean()) if s.any() else float("nan"),
                     "observed": float(o[s].mean()) if s.any() else float("nan")})
    return rows
