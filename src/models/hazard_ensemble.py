"""Probability of slope failure from an ensemble: count the members, never average first.

Each ensemble member carries its own pressure-head profile (from the filter and the forecast) and
its own strength (friction angle, effective cohesion, root cohesion). The factor of safety is
computed member by member with ``slope_stability.factor_of_safety``, the minimum over the failure
depths is taken per member, and

    P(failure) = (number of members with FS_min < 1) / (number of members).

Averaging the profiles or the strengths first and computing one FS from the mean loses the tail
that the probability is about. This is why the chain keeps member identity from the forcing to FS
(#191, and roadmap Phase 5).

Two things this module does not do. It does not make the members right: if the ensemble is
overconfident (today the nominal 90 % range for the water table contains 20-30 % of held-out wells,
PR #376), P(failure) inherits that, and ``src/evaluation/ensemble_scores.py`` is where that is
checked. And the interval it reports is only the sampling error of estimating a share from n
members (a Jeffreys interval); it says nothing about model error.

Pairing. Hydrology and strength members are paired by index by default, so a member's strength
and its water stay together (needed once strength is updated by data, or once fire or shaking
change both). ``pairing="cross"`` forms every combination instead, which treats the two as
independent and multiplies the member count.

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.stats import beta

from src.models.slope_stability import factor_of_safety

DEPTH_RANGE_M = (0.5, 3.0)     # failure depths for shallow landslides and debris flows (slide 4)


@dataclass(frozen=True)
class StrengthMembers:
    """Strength of each member. Each field is (n_members,) or broadcasts against FS (n_members, ..., nz)."""
    phi_deg: np.ndarray
    c_eff_pa: np.ndarray
    c_root_pa: np.ndarray

    @property
    def n(self) -> int:
        return int(np.shape(self.phi_deg)[0])


def _per_member(p, ndim):
    """(m,) -> (m, 1, ..., 1) with ``ndim`` axes in all; anything else is returned as an array."""
    p = np.asarray(p, dtype="float64")
    return p.reshape(p.shape + (1,) * (ndim - p.ndim)) if p.ndim == 1 else p


def member_factor_of_safety(psi, theta, Se, dz, slope_deg, strength: StrengthMembers,
                            theta_s=0.4, gamma_s=26500.0, pairing="index"):
    """FS for every member and depth. psi, theta, Se: (m, ..., nz). Returns (m', ..., nz) with
    m' = m for index pairing and m * strength.n for cross pairing (hydrology member outermost)."""
    psi, theta, Se = (np.asarray(a, dtype="float64") for a in (psi, theta, Se))
    if pairing == "cross":
        m, k = psi.shape[0], strength.n
        rep = lambda a: np.repeat(a, k, axis=0)
        tile = lambda a: np.tile(np.asarray(a, dtype="float64"), (m,) + (1,) * (np.ndim(a) - 1))
        psi, theta, Se = rep(psi), rep(theta), rep(Se)
        strength = StrengthMembers(tile(strength.phi_deg), tile(strength.c_eff_pa), tile(strength.c_root_pa))
    elif pairing != "index":
        raise ValueError("pairing must be 'index' or 'cross'")
    if strength.n != psi.shape[0]:
        raise ValueError(f"{psi.shape[0]} hydrology members but {strength.n} strength members; "
                         "pair them by index or use pairing='cross'")
    nd = psi.ndim
    slope = np.broadcast_to(np.asarray(slope_deg, dtype="float64"), psi.shape[:-1])
    phi = _per_member(strength.phi_deg, nd)          # (m, 1, ..., 1): same ndim as beta inside FS
    return factor_of_safety(psi, theta, Se, dz, slope, phi,
                            c_eff=_per_member(strength.c_eff_pa, nd),
                            c_root=_per_member(strength.c_root_pa, nd),
                            theta_s=theta_s, gamma_s=gamma_s)


def min_over_depths(fs, zc, depth_range=DEPTH_RANGE_M):
    """Minimum FS over cell centres with depth in [z0, z1]. fs: (..., nz); zc: (nz,)."""
    zc = np.asarray(zc, dtype="float64")
    sel = (zc >= depth_range[0]) & (zc <= depth_range[1])
    if not sel.any():
        raise ValueError(f"no cell centre lies between {depth_range[0]} and {depth_range[1]} m")
    return np.min(np.asarray(fs)[..., sel], axis=-1)


def failure_probability(fs_min, threshold=1.0, level=0.9):
    """Share of members below ``threshold``, with a Jeffreys interval for that share.

    fs_min: (n_members, ...). Returns a dict of arrays shaped like fs_min[0]: ``p``, ``lo``,
    ``hi`` (the central ``level`` interval of the share given n members) and the scalar ``n``.
    The interval is sampling error only. NaN members are not counted.
    """
    f = np.asarray(fs_min, dtype="float64")
    ok = np.isfinite(f) | np.isinf(f)
    n = ok.sum(axis=0)
    k = (ok & (f < threshold)).sum(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        p = np.where(n > 0, k / n, np.nan)
    a = (1.0 - level) / 2.0
    lo = np.where(k == 0, 0.0, beta.ppf(a, k + 0.5, n - k + 0.5))
    hi = np.where(k == n, 1.0, beta.ppf(1.0 - a, k + 0.5, n - k + 0.5))
    lo = np.where(n > 0, lo, np.nan)
    hi = np.where(n > 0, hi, np.nan)
    return {"p": p, "lo": lo, "hi": hi, "n": n}


def column_failure_probability(psi, theta, Se, dz, zc, slope_deg, strength: StrengthMembers,
                               depth_range=DEPTH_RANGE_M, threshold=1.0, level=0.9, **kw):
    """Member FS, minimum over the failure depths, then the share below the threshold."""
    fs = member_factor_of_safety(psi, theta, Se, dz, slope_deg, strength, **kw)
    return failure_probability(min_over_depths(fs, zc, depth_range), threshold, level)
