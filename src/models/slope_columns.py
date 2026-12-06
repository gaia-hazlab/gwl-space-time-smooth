"""Build Richards soil columns for corridor cells from the twin's soil grids and state.

Pieces, each stated so it can be replaced:

* **Retention curve.** The twin's soil grids hold Saxton & Rawls (2006) water contents at
  field capacity (-33 kPa) and wilting point (-1500 kPa), and the porosity theta_sat. We fit a
  van Genuchten curve with theta_r = 0 through those three points in each cell (two equations
  for alpha and n). Ksat is the grid's Saxton-Rawls value (mm/h). The Richards columns and the
  daily filter therefore use the same soil numbers.
* **Column.** 3 m deep, graded from 2 cm cells at the surface to 20 cm at the base. Cells whose
  centres lie below the SOLUS depth to a lithic contact are weathered bedrock, with one set of
  parameters for the whole corridor (`BEDROCK`, an assumption: the bedrock conductivity is
  not measured here, and it decides whether water perches on the contact).
* **Starting state.** From the filter's daily analysis: theta over the top 1 m and the water-table
  depth. Pressure head is the larger of hydrostatic (psi = z - wt) and the head that gives the
  filter's theta in that cell's soil. That is wetter than hydrostatic where the filter is wet, and
  never drier.

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

import numpy as np

from src.models.richards1d import graded_faces

KPA_TO_M = 1.0 / 9.81
H_FC = 33.0 * KPA_TO_M          # 3.36 m
H_WP = 1500.0 * KPA_TO_M        # 152.9 m

# weathered volcanic bedrock below the soil: assumed, not measured (see module docstring)
BEDROCK = dict(theta_r=0.02, theta_s=0.15, alpha=1.0, n=1.5, Ks=1e-7)

COLUMN_SEGMENTS = [(10, 0.02), (8, 0.05), (12, 0.1), (6, 0.2)]      # 0.2, 0.6, 1.8, 3.0 m


def column_faces():
    return graded_faces(COLUMN_SEGMENTS)


def _se(h, alpha, n):
    m = 1.0 - 1.0 / n
    return (1.0 + (alpha * h) ** n) ** (-m)


def fit_van_genuchten(theta_s, theta_fc, theta_wp, n_lo=1.05, n_hi=6.0, iters=80):
    """alpha (1/m) and n of a van Genuchten curve with theta_r = 0 through theta_fc at 33 kPa and
    theta_wp at 1500 kPa. Vectorised bisection on n; alpha follows from the field-capacity point.
    Where no n in [n_lo, n_hi] fits, n is clipped to the bound and the field-capacity point is
    kept exact. Returns alpha, n, and the misfit at the wilting point (m3/m3)."""
    ts = np.asarray(theta_s, dtype="float64")
    se_fc = np.clip(np.asarray(theta_fc) / ts, 1e-6, 1 - 1e-9)
    se_wp = np.clip(np.asarray(theta_wp) / ts, 1e-9, 1 - 1e-9)

    def alpha_of(n):
        m = 1.0 - 1.0 / n
        return (se_fc ** (-1.0 / m) - 1.0) ** (1.0 / n) / H_FC

    def g(n):                                   # decreasing in n
        return _se(H_WP, alpha_of(n), n) - se_wp

    lo = np.full(ts.shape, n_lo)
    hi = np.full(ts.shape, n_hi)
    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        pos = g(mid) > 0
        lo = np.where(pos, mid, lo)
        hi = np.where(pos, hi, mid)
    n = 0.5 * (lo + hi)
    a = alpha_of(n)
    misfit = ts * (_se(H_WP, a, n) - se_wp)
    return a, n, misfit


def vg_head(theta, theta_r, theta_s, alpha, n):
    """Pressure head (m, <= 0) at water content theta on a van Genuchten curve."""
    m = 1.0 - 1.0 / n
    se = np.clip((theta - theta_r) / (theta_s - theta_r), 1e-9, 1.0)
    return -np.maximum(se ** (-1.0 / m) - 1.0, 0.0) ** (1.0 / n) / alpha


def column_parameters(theta_s, theta_fc, theta_wp, ksat_mm_h, soil_depth_m, zc, bedrock=None):
    """Per-cell van Genuchten parameters (ncol, nz) for columns with soil over bedrock.
    Returns (params dict, is_soil mask (ncol, nz), fit misfit (ncol,))."""
    rock = dict(BEDROCK if bedrock is None else bedrock)
    a, n, mis = fit_van_genuchten(theta_s, theta_fc, theta_wp)
    soil = dict(theta_r=np.zeros_like(a), theta_s=np.asarray(theta_s, "float64"), alpha=a, n=n,
                Ks=np.asarray(ksat_mm_h, "float64") / 3.6e6)
    is_soil = zc[None, :] < np.asarray(soil_depth_m, "float64")[:, None]
    par = {k: np.where(is_soil, soil[k][:, None], rock[k]) for k in soil}
    return par, is_soil, mis


def initial_head(theta_root, wt_depth, par, zc):
    """Starting pressure head (ncol, nz): max(hydrostatic, head that gives the filter's theta)."""
    th = np.clip(np.asarray(theta_root, "float64")[:, None], 0.0, par["theta_s"] - 1e-4)
    th = np.maximum(th, par["theta_r"] + 1e-4)
    psi_theta = vg_head(th, par["theta_r"], par["theta_s"], par["alpha"], par["n"])
    hydro = zc[None, :] - np.asarray(wt_depth, "float64")[:, None]
    return np.maximum(psi_theta, hydro)


def rain_fraction(tmean_c, t_snow=-1.0, t_rain=3.0):
    """Share of precipitation falling as rain, linear between t_snow and t_rain (deg C)."""
    return np.clip((np.asarray(tmean_c) - t_snow) / (t_rain - t_snow), 0.0, 1.0)
