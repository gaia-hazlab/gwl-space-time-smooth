"""Evapotranspiration sinks for the Richards columns: root water uptake and soil evaporation.

Adapted from the ET formulations compared by Cristea & Burges (revised VZJ manuscript, "Root-zone
representation controls catchment drydown, antecedent moisture, and runoff generation in a
coupled hydrological model"), who ran them in MODHMS. We do not use MODHMS; these are the
published equations, written for our columns. Three structures, selected by ``kind``:

``"kj"``: Kristensen & Jensen (1975), as written in the manuscript (eqs. 3-10)
    Transpiration from cell i, per unit area (m/s):
        Tp_i = f1(LAI) * f2(theta_i) * RDF_i * ETmax
        f1   = max(0, min(1, C2 + C1 * LAI))
        f2   = 0                                         theta <= theta_wp
             = 1 - [(theta_fc - theta) / (theta_fc - theta_wp)] ** (C3 / ETmax)
             = 1                                         theta >  theta_fc
        RDF_i = int_{cell i} r_f(z) dz / int_0^{L_r} r_f(z) dz
    Soil evaporation from cell i and from the surface:
        ES_i = alpha*_i * ETmax * (1 - f1) * EDF_i
        alpha* = 0 below theta_e2, 1 above theta_e1, linear between (theta_e1 = theta_fc and
                 theta_e2 = theta_wp by default, as in MODHMS)

``"feddes"``: the same partition and evaporation, with f2 replaced by the Feddes et al. (1978)
    pressure-head reduction alpha(psi): 0 above h1 (too wet, no air), rising linearly to 1 at
    h2, 1 down to h3, falling linearly to 0 at h4 (wilting). h3 is held fixed (Feddes lets it
    depend on the potential rate; we do not).

``"evt"``: MODFLOW's head-dependent EVT (McDonald & Harbaugh 1988) and its segmented form ETS1
    (Banta 2000). The rate depends only on the depth D of the water table below the surface:
        ET = ETmax * [PETM_{n-1} - (PETM_{n-1} - PETM_n) (D - PXDP_{n-1} d_e)
                                    / ((PXDP_n - PXDP_{n-1}) d_e)]   for segment n
    PXDP = (0, 1), PETM = (1, 0) is the linear model ET = ETmax (1 - D/d_e). As in MODFLOW, the
    water is taken from the water table (the uppermost saturated cell), not from the root zone.

ETmax is the potential ET (PET) as a flux per unit area (m/s). The manuscript defines ETmax as a
volumetric rate (flux times cell area), but the exponent C3/ETmax in f2 is dimensionless only
if ETmax is per unit area, so that is what we use.

Choices the manuscript does not fix, made here and stated:
  * r_f(z) is clipped at zero. The manuscript's linear profile r_f = -0.1245 d + 0.085 reaches zero
    at d = 0.683 m, above its root depth L_r = 1.07 m; without the clip, uptake would be negative
    (a source) between those depths.
  * RDF is normalised over min(L_r, column depth), so all potential transpiration is taken
    when the column is shallower than the roots.
  * The surface share of the evaporation (EDF surface node, 0.6 in the manuscript) is applied
    at the soil surface as a reduction of the rain flux, limited by the dry-surface head of the
    Richards column. Its alpha* uses the water content of the top cell. Our columns keep no
    ponded water, so there is no separate surface store to evaporate from.
  * The subsurface EDF share (1 - surface share) decreases linearly to zero at the evaporation
    extinction depth (0.2 m in the manuscript). The manuscript gives the depth, not the shape.
  * The sink is evaluated from the state at the start of each time step and held through the
    Newton iterations of that step (an explicit sink). It is capped so that one step never
    removes more than half the water above theta_r in a cell. The water balance closes against
    the sink actually applied. Convergence with the step length is tested.

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

BAR_TO_M = 1.0e5 / 9810.0          # 1 bar of suction as metres of water head

KINDS = {"none": 0, "kj": 1, "feddes": 2, "evt": 3}


# ---- the published functions, vectorised -----------------------------------------------------

def f1_lai(lai, C1=0.3, C2=0.2):
    """Kristensen & Jensen transpiration share of PET from the leaf area index."""
    return np.clip(C2 + C1 * np.asarray(lai, dtype="float64"), 0.0, 1.0)


def f2_kj(theta, theta_fc, theta_wp, C3, etmax):
    """Kristensen & Jensen soil-water stress on transpiration (0 dry, 1 wet)."""
    theta = np.asarray(theta, dtype="float64")
    x = np.clip((theta_fc - theta) / (theta_fc - theta_wp), 0.0, 1.0)
    with np.errstate(divide="ignore", over="ignore"):
        expo = C3 / np.maximum(etmax, 1e-300)
        f = 1.0 - x ** expo
    return np.where(theta <= theta_wp, 0.0, np.where(theta > theta_fc, 1.0, f))


def alpha_star(theta, theta_e1, theta_e2):
    """Soil-evaporation limiter: 1 above theta_e1, 0 below theta_e2, linear between."""
    return np.clip((np.asarray(theta) - theta_e2) / (theta_e1 - theta_e2), 0.0, 1.0)


def feddes_alpha(psi, h1=-0.1, h2=-0.25, h3=-4.0, h4=-150.0):
    """Feddes et al. (1978) reduction of root uptake with pressure head (m; h1 > h2 > h3 > h4)."""
    psi = np.asarray(psi, dtype="float64")
    wet = np.clip((h1 - psi) / (h1 - h2), 0.0, 1.0)
    dry = np.clip((psi - h4) / (h3 - h4), 0.0, 1.0)
    return np.minimum(wet, dry)


def evt_fraction(D, de, pxdp=(0.0, 1.0), petm=(1.0, 0.0)):
    """MODFLOW EVT/ETS1 rate as a fraction of ETmax, for water-table depth D below the ET surface.
    pxdp: proportions of the extinction depth de (0 ... 1, increasing); petm: proportions of ETmax
    at those depths (1 ... 0). The default is the linear EVT package."""
    D = np.asarray(D, dtype="float64")
    xp = np.asarray(pxdp, dtype="float64") * de
    fp = np.asarray(petm, dtype="float64")
    return np.where(D <= 0.0, fp[0], np.where(D >= de, 0.0, np.interp(D, xp, fp)))


# ---- vertical distributions over a depth grid ------------------------------------------------

ROOT_PROFILES = {
    # Cristea & Burges, from Lodge & Murphy (2006) pasture roots; d in metres
    "exponential": (lambda d: 0.14 * np.exp(-3.68 * d)),
    "linear": (lambda d: -0.1245 * d + 0.085),
}


def root_weights(z_faces, root_depth, profile="exponential", nsub=64):
    """RDF_i for every cell: the share of root uptake in each cell, summing to 1 over the root
    zone (normalised over min(root_depth, column depth)). profile: a name in ROOT_PROFILES or a
    callable r_f(depth); negative values are clipped to zero. Integrated with ``nsub`` Gauss-
    Legendre points per cell piece, which is exact for the linear profile and to < 1e-12 for
    the exponential one at centimetre cells."""
    rf = ROOT_PROFILES[profile] if isinstance(profile, str) else profile
    z = np.asarray(z_faces, dtype="float64")
    L = min(float(root_depth), float(z[-1]))
    x, w = np.polynomial.legendre.leggauss(nsub)

    def integral(a, b):
        if b <= a:
            return 0.0
        d = 0.5 * (b - a) * x + 0.5 * (a + b)
        return 0.5 * (b - a) * float(np.sum(w * np.maximum(rf(d), 0.0)))

    # split at the zero of a linear profile so the clip does not cost accuracy
    cuts = [0.0, L]
    if not callable(profile) and profile == "linear":
        cuts.insert(1, min(L, 0.085 / 0.1245))
    total = sum(integral(a, b) for a, b in zip(cuts[:-1], cuts[1:]))
    out = np.zeros(z.size - 1)
    for i in range(out.size):
        a, b = z[i], min(z[i + 1], L)
        pts = [a] + [c for c in cuts if a < c < b] + [b]
        out[i] = sum(integral(p, q) for p, q in zip(pts[:-1], pts[1:])) if b > a else 0.0
    return out / total


def evaporation_weights(z_faces, depth=0.2, surface=0.6):
    """EDF: (surface share, subsurface weights per cell). The subsurface share 1 - surface
    decreases linearly with depth to zero at ``depth``; weights are integrated over each cell."""
    z = np.clip(np.asarray(z_faces, dtype="float64"), 0.0, depth)
    cum = 1.0 - (1.0 - z / depth) ** 2           # integral of (2/depth)(1 - d/depth) from 0
    return float(surface), (1.0 - surface) * np.diff(cum)


# ---- the model a column run uses -------------------------------------------------------------

@dataclass
class ETModel:
    """An evapotranspiration sink for RichardsColumns.run(..., et=ETModel(...), pet=...).

    Parameters may be scalars or per-column arrays where noted. Defaults are the manuscript's
    Tarrawarra grassland values (LAI 1.7, L_r 1.07 m, C1 0.3, C2 0.2, C3 1.16e-6 m/s, field
    capacity at 0.2 bar, wilting point at 15 bar, EDF surface 0.6 over 0.2 m); they are a
    starting point, not values for the Rainier flanks."""
    kind: str = "kj"
    lai: object = 1.7                    # per column allowed
    root_depth: float = 1.07
    root_profile: object = "exponential"
    C1: float = 0.3
    C2: float = 0.2
    C3: float = 1.16e-6                  # m/s
    psi_fc: float = -0.2 * BAR_TO_M      # field capacity, m
    psi_wp: float = -15.0 * BAR_TO_M     # wilting point, m
    theta_e1: object = None              # default: theta at psi_fc
    theta_e2: object = None              # default: theta at psi_wp
    edf_surface: float = 0.6
    edf_depth: float = 0.2
    feddes: tuple = (-0.1, -0.25, -4.0, -150.0)
    de: float = 5.05                     # EVT extinction depth, m
    pxdp: tuple = (0.0, 1.0)
    petm: tuple = (1.0, 0.0)

    def prepare(self, col):
        """Pack the model for the columns of ``col`` (a RichardsColumns)."""
        shape = (col.ncol, col.nz)
        soil = col.soil
        thfc = soil.theta(np.full(shape, self.psi_fc))
        thwp = soil.theta(np.full(shape, self.psi_wp))
        the1 = thfc if self.theta_e1 is None else np.broadcast_to(self.theta_e1, shape)
        the2 = thwp if self.theta_e2 is None else np.broadcast_to(self.theta_e2, shape)
        zf = np.r_[0.0, np.cumsum(col.dz)]
        rdf = root_weights(zf, self.root_depth, self.root_profile)
        esurf, edf = evaporation_weights(zf, self.edf_depth, self.edf_surface)
        E = np.ascontiguousarray(np.stack([
            np.broadcast_to(rdf, shape), np.broadcast_to(edf, shape), thfc, thwp,
            np.broadcast_to(the1, shape), np.broadcast_to(the2, shape),
            np.broadcast_to(soil.theta_r, shape), np.broadcast_to(col.zc, shape),
            np.broadcast_to(col.dz, shape)]).astype("float64"))
        ec = np.ascontiguousarray(np.stack([
            np.broadcast_to(f1_lai(self.lai, self.C1, self.C2), (col.ncol,)),
            np.full(col.ncol, esurf)], axis=1))
        if len(self.pxdp) != len(self.petm):
            raise ValueError("pxdp and petm need the same length")
        par = np.array([self.C3, *self.feddes, self.de, len(self.pxdp), *self.pxdp, *self.petm],
                       dtype="float64")
        return dict(kind=KINDS[self.kind], E=E, ec=ec, par=par)


def et_rates(prep, theta, psi, pet, h, idx=None):
    """Vectorised sink for the columns ``idx`` (the NumPy reference).
    theta, psi: (n, nz) state at the start of the step; pet: (n,) m/s; h: (n,) step length (s).
    Returns sink (n, nz) in 1/s, and per column the surface-evaporation demand, transpiration
    and subsurface evaporation (m/s)."""
    kind, par = prep["kind"], prep["par"]
    E = prep["E"] if idx is None else prep["E"][:, idx]
    ec = prep["ec"] if idx is None else prep["ec"][idx]
    rdf, edf, thfc, thwp, the1, the2, thr, zc, dz = E
    n = theta.shape[0]
    pet = np.asarray(pet, dtype="float64").reshape(n)
    h = np.asarray(h, dtype="float64").reshape(n, 1)
    on = (pet > 0.0)[:, None]
    pc = pet[:, None]
    lim = np.maximum(theta - thr, 0.0) * dz / (2.0 * h)          # m/s per cell
    zero = np.zeros(n)
    if kind == 0:
        return np.zeros_like(theta), zero, zero, zero
    if kind == 3:
        sat = psi >= 0.0
        k = np.where(sat.any(-1), np.argmax(sat, -1), theta.shape[1] - 1)
        r = np.arange(n)
        D = zc[r, k] - psi[r, k]
        npt = int(par[6])
        g = evt_fraction(D, par[5], par[7:7 + npt], par[7 + npt:7 + 2 * npt])
        rate = np.where(pet > 0.0, np.minimum(pet * g, lim[r, k]), 0.0)
        sink = np.zeros_like(theta)
        sink[r, k] = rate / dz[r, k]
        return sink, zero, rate, zero
    f1 = ec[:, 0:1]
    if kind == 1:
        f2 = f2_kj(theta, thfc, thwp, par[0], pc)
    else:
        f2 = feddes_alpha(psi, *par[1:5])
    t = np.where(on, f1 * f2 * rdf * pc, 0.0)
    e = np.where(on, alpha_star(theta, the1, the2) * (1.0 - f1) * edf * pc, 0.0)
    tot = t + e
    scale = np.where(tot > lim, lim / np.maximum(tot, 1e-300), 1.0)
    t, e = t * scale, e * scale
    es = np.where(pet > 0.0,
                  alpha_star(theta[:, 0], the1[:, 0], the2[:, 0]) * (1.0 - ec[:, 0]) * ec[:, 1] * pet,
                  0.0)
    return (t + e) / dz, es, t.sum(-1), e.sum(-1)


def et_column(kind, thn, psin, pet, h, E, ec, par, sk):
    """The same sink for one column, in plain loops (compiled by numba for the fast engine).
    E: (9, nz) packed for this column, ec: (2,), sk: output (nz,) in 1/s.
    Returns (surface-evaporation demand, transpiration, subsurface evaporation), m/s."""
    nz = thn.size
    for i in range(nz):
        sk[i] = 0.0
    if kind == 0 or pet <= 0.0:
        return 0.0, 0.0, 0.0
    if kind == 3:
        k = nz - 1
        for i in range(nz):
            if psin[i] >= 0.0:
                k = i
                break
        D = E[7, k] - psin[k]
        de = par[5]
        npt = int(par[6])
        if D <= 0.0:
            g = par[7 + npt]
        elif D >= de:
            g = 0.0
        else:
            g = 0.0
            for s in range(1, npt):
                x0 = par[7 + s - 1] * de
                x1 = par[7 + s] * de
                if D <= x1:
                    p0 = par[7 + npt + s - 1]
                    p1 = par[7 + npt + s]
                    g = p0 - (p0 - p1) * (D - x0) / (x1 - x0)
                    break
        lim = max(thn[k] - E[6, k], 0.0) * E[8, k] / (2.0 * h)
        rate = min(pet * g, lim)
        sk[k] = rate / E[8, k]
        return 0.0, rate, 0.0
    f1 = ec[0]
    tp = 0.0
    es = 0.0
    for i in range(nz):
        th = thn[i]
        if kind == 1:
            if th <= E[3, i]:
                f2 = 0.0
            elif th > E[2, i]:
                f2 = 1.0
            else:
                x = min(max((E[2, i] - th) / (E[2, i] - E[3, i]), 0.0), 1.0)
                f2 = 1.0 - x ** (par[0] / pet)
        else:
            p = psin[i]
            wet = min(max((par[1] - p) / (par[1] - par[2]), 0.0), 1.0)
            dry = min(max((p - par[4]) / (par[3] - par[4]), 0.0), 1.0)
            f2 = min(wet, dry)
        t = f1 * f2 * E[0, i] * pet
        a = min(max((th - E[5, i]) / (E[4, i] - E[5, i]), 0.0), 1.0)
        e = a * (1.0 - f1) * E[1, i] * pet
        tot = t + e
        lim = max(th - E[6, i], 0.0) * E[8, i] / (2.0 * h)
        if tot > lim:
            s = lim / tot
            t *= s
            e *= s
            tot = lim
        sk[i] = tot / E[8, i]
        tp += t
        es += e
    a0 = min(max((thn[0] - E[5, 0]) / (E[4, 0] - E[5, 0]), 0.0), 1.0)
    return a0 * (1.0 - f1) * ec[1] * pet, tp, es
