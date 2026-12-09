"""Transforms that let a Gaussian ensemble update respect a bounded variable.

Soil water is bounded: storage S sits between the wilting point S_wp and saturation S_sat. In a
storm the members pile up against S_sat, and a Kalman update made in physical units then puts some
of them above it. The filter today clips them back (``SoilStateEnKF._clip``), which stacks members
on the bound and shrinks the spread for no physical reason. The fix is the usual one: map the
variable to a space where it is closer to Gaussian, make the update there, and map back. Every
member then lands inside the bounds by construction.

Two transforms, both applied cell by cell to an ensemble ``X`` of shape ``(n_members, ...)``:

``LogitTransform``
    A fixed map of the effective saturation, z = logit((x - lo) / (hi - lo)). It needs no fitting
    and has no trouble with a member sitting exactly on a bound (it is moved ``eps`` inside first).
    Its inverse is the logistic, so any real z maps back inside (lo, hi).

``EnsembleAnamorphosis``
    Gaussian anamorphosis (Bertino, Evensen & Wackernagel 2003; Simon & Bertino 2009): each cell's
    prior members are replaced by the standard-normal quantiles of their ranks, (r - 0.5) / n, with
    ties given their mean rank. The inverse interpolates between the sorted prior members, and
    between the extreme member and the bound in the tails, so the analysis keeps the prior's
    marginal shape and never leaves [lo, hi]. With n members the map has n knots; it cannot invent
    spread that the prior lacks, so a cell where every member sits on the bound stays there.

Which one to use is open. The logit is cheap and smooth, but it assumes the effective saturation is
logit-normal. Anamorphosis assumes nothing about the marginal, but it is only as good as an
n-member estimate of a CDF. ``FilterConfig.transforms`` in ``soil_state_enkf`` selects either one per
state variable; with no entry the filter behaves exactly as before.

Not handled here: the joint distribution. Both transforms are marginal, so the update is still
linear-Gaussian in the transformed space. Thresholds, wetting/drying hysteresis and damage-healing
need a particle filter (roadmap Phase 4, #190), which waits for the #198 operator.

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

import numpy as np
from scipy.special import expit, logit
from scipy.stats import norm, rankdata


class LogitTransform:
    """z = logit((x - lo) / (hi - lo)), with the fraction kept inside [eps, 1 - eps].

    ``lo`` and ``hi`` broadcast against one member's field (the trailing dimensions of X).
    """

    def __init__(self, lo, hi, eps: float = 1e-4):
        self.lo = np.asarray(lo, dtype="float64")
        self.hi = np.asarray(hi, dtype="float64")
        if np.any(self.hi <= self.lo):
            raise ValueError("every upper bound must exceed its lower bound")
        if not 0.0 < eps < 0.5:
            raise ValueError("eps must lie in (0, 0.5)")
        self.eps = float(eps)

    def forward(self, X):
        u = (np.asarray(X, dtype="float64") - self.lo) / (self.hi - self.lo)
        return logit(np.clip(u, self.eps, 1.0 - self.eps))

    def inverse(self, Z):
        return self.lo + (self.hi - self.lo) * expit(np.asarray(Z, dtype="float64"))


class EnsembleAnamorphosis:
    """Rank-based Gaussian anamorphosis fitted to a prior ensemble, cell by cell.

    ``fit_forward(X)`` returns the normal scores of the members of X (shape ``(n, ...)``) and
    stores the map; ``inverse(Z)`` maps any normal scores back with the stored map. Cells where any
    member is NaN are passed through as NaN.

    Tails: beyond the lowest and highest member the map is linear in normal-score space out to
    the bounds, which sit at the normal quantiles of ``tail / n`` and ``1 - tail / n``. ``tail``
    (default 0.1) sets how far into the tail a member can move before it reaches a bound.
    """

    def __init__(self, lo, hi, tail: float = 0.1):
        self.lo = np.asarray(lo, dtype="float64")
        self.hi = np.asarray(hi, dtype="float64")
        if np.any(self.hi <= self.lo):
            raise ValueError("every upper bound must exceed its lower bound")
        if not 0.0 < tail < 0.5:
            raise ValueError("tail must lie in (0, 0.5)")
        self.tail = float(tail)
        self._xs = None
        self._qs = None

    def fit_forward(self, X):
        X = np.asarray(X, dtype="float64")
        n = X.shape[0]
        if n < 3:
            raise ValueError("anamorphosis needs at least 3 members")
        lo = np.broadcast_to(self.lo, X.shape[1:])
        hi = np.broadcast_to(self.hi, X.shape[1:])
        Xc = np.clip(X, lo, hi)
        bad = ~np.all(np.isfinite(Xc), axis=0)
        filled = np.where(bad[None], 0.0, Xc)
        ranks = rankdata(filled, axis=0, method="average")
        Z = norm.ppf((ranks - 0.5) / n)
        # knots of the inverse map: the bounds, then the sorted members, sharing one set of
        # normal-score abscissae for every cell
        q_members = norm.ppf((np.arange(1, n + 1) - 0.5) / n)
        self._qs = np.concatenate([[norm.ppf(self.tail / n)], q_members, [norm.ppf(1 - self.tail / n)]])
        self._xs = np.concatenate([lo[None], np.sort(filled, axis=0), hi[None]], axis=0)
        self._bad = bad
        Z[:, bad] = np.nan
        return Z

    def inverse(self, Z):
        if self._xs is None:
            raise RuntimeError("call fit_forward before inverse")
        Z = np.asarray(Z, dtype="float64")
        qs, xs = self._qs, self._xs
        zc = np.clip(np.where(np.isfinite(Z), Z, 0.0), qs[0], qs[-1])
        j = np.clip(np.searchsorted(qs, zc, side="right"), 1, len(qs) - 1)   # qs[j-1] <= z < qs[j]
        q0, q1 = qs[j - 1], qs[j]
        x0 = np.take_along_axis(xs, j - 1, axis=0)
        x1 = np.take_along_axis(xs, j, axis=0)
        X = x0 + (zc - q0) / (q1 - q0) * (x1 - x0)
        X[:, self._bad] = np.nan
        return np.where(np.isfinite(Z), X, np.nan)


def make_transform(kind: str, lo, hi):
    """'logit' or 'anamorphosis' -> a transform with ``fit_forward``/``forward`` and ``inverse``."""
    if kind == "logit":
        return LogitTransform(lo, hi)
    if kind == "anamorphosis":
        return EnsembleAnamorphosis(lo, hi)
    raise ValueError(f"unknown transform {kind!r}; use 'logit' or 'anamorphosis'")


def to_gaussian(T, X):
    """Forward map for either transform: anamorphosis is fitted to X on the way."""
    return T.fit_forward(X) if hasattr(T, "fit_forward") else T.forward(X)
