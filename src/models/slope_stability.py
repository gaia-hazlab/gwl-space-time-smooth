"""Factor of safety of an infinite slope with unsaturated soil, from a pressure-head profile.

Hydromechanics for shallow landslide and debris-flow initiation. The pressure head psi(z, t)
comes from the Richards solver (``src/models/richards1d.py``); this module turns it into
strength and a factor of safety at every depth.

**Suction stress** (Lu & Likos 2006, the unified effective stress):

    sigma' = (sigma - u_a) - sigma_s,      sigma_s = gamma_w * psi * S_e   (psi < 0)
                                           sigma_s = gamma_w * psi         (psi >= 0)

Above the water table sigma_s is negative (suction holds grains together); below it,
sigma_s is the positive pore pressure. S_e is the effective saturation of the same soil curve
the flow solver used, so flow and strength share one constitutive model.

**Infinite slope** (Lu & Godt 2008, eq. 9, with the overburden integrated instead of
gamma * z, so it follows the water content):

    FS(z) = tan(phi')/tan(beta) + 2 (c' + c_root) / (W(z) sin 2 beta)
            - sigma_s(z) (tan beta + cot beta) tan(phi') / W(z)

    W(z) = integral_0^z [ gamma_s (1 - theta_s) + gamma_w theta(psi) ] dz'   (Pa, per unit area)

beta is the slope angle, phi' the effective friction angle, c' the effective cohesion and c_root
an apparent root cohesion. With c = 0 and a dry profile FS = tan(phi')/tan(beta) at all depths;
with slope-parallel seepage to the surface it reduces to the classical
FS = (1 - gamma_w / gamma_sat) tan(phi')/tan(beta) (tests).

Assumptions, stated: one-way coupling (pore pressure sets strength; deformation does not feed
back on flow); the failure plane is parallel to the surface; the head comes from vertical 1-D
flow, so pore pressure from slope-parallel or convergent subsurface flow is not included (that
is what the hillslope version of the solver is for); psi is measured vertically, and is used
as the pressure head on the failure plane without the cos^2(beta) correction for slope-parallel
flow. Strength parameters are inputs, not calibrated here.

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

import numpy as np

GAMMA_W = 9810.0           # N/m3


def suction_stress(psi, Se):
    """sigma_s (Pa): gamma_w * psi * S_e above the water table, gamma_w * psi below it."""
    psi = np.asarray(psi, dtype="float64")
    return GAMMA_W * psi * np.where(psi < 0.0, Se, 1.0)


def overburden(theta, dz, theta_s, gamma_s=26500.0):
    """Weight per unit area above each cell centre (Pa). theta: (..., nz); dz: (nz,).
    gamma_s: unit weight of the solids (N/m3); porosity is taken as theta_s."""
    gam = gamma_s * (1.0 - np.asarray(theta_s)) + GAMMA_W * np.asarray(theta)
    w_cells = gam * dz
    return np.cumsum(w_cells, axis=-1) - 0.5 * w_cells


def factor_of_safety(psi, theta, Se, dz, slope_deg, phi_deg, c_eff=0.0, c_root=0.0,
                     theta_s=0.4, gamma_s=26500.0):
    """FS at every cell centre. psi, theta, Se: (..., nz); dz: (nz,); slope, friction angle in
    degrees; cohesions in Pa (may vary with depth, e.g. root cohesion fading with depth).
    Returns FS with the same shape as psi. On flat ground (slope below 0.01 deg) there is no
    driving shear stress and FS is +inf."""
    beta = np.deg2rad(np.asarray(slope_deg, dtype="float64"))[..., None]
    phi = np.deg2rad(np.asarray(phi_deg, dtype="float64"))
    phi = phi[..., None] if np.ndim(phi) == np.ndim(beta) - 1 else phi
    W = overburden(theta, dz, theta_s, gamma_s)
    ss = suction_stress(psi, Se)
    flat = beta < np.deg2rad(0.01)
    b = np.where(flat, np.pi / 4, beta)                     # any value; replaced by inf below
    tb = np.tan(b)
    c = np.asarray(c_eff, dtype="float64") + np.asarray(c_root, dtype="float64")
    fs = (np.tan(phi) / tb + 2.0 * c / (W * np.sin(2.0 * b))
          - ss * (tb + 1.0 / tb) * np.tan(phi) / W)
    return np.where(flat, np.inf, fs)


def failure_summary(fs, zc, max_depth=None):
    """Minimum FS over depth and its depth, per column (and time). fs: (..., nz); zc: (nz,).
    max_depth: ignore cells below it (e.g. the soil-bedrock contact). Returns (fs_min, z_min)."""
    f = np.array(fs, dtype="float64")
    if max_depth is not None:
        md = np.asarray(max_depth, dtype="float64")[..., None]
        f = np.where(zc <= md, f, np.inf)
    i = np.argmin(f, axis=-1)
    return np.take_along_axis(f, i[..., None], -1)[..., 0], np.asarray(zc)[i]
