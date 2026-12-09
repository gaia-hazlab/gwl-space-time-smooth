"""Observation operator from the soil-water state to band dv/v (Stage 1 of the dv/v assimilation design).

The operator follows ``docs/reviews/2026-12-06-dvv-assimilation-design/README.md`` Section 2 and
issue #198a. For one station and one ensemble member it maps the filter state to a predicted band
dv/v in four steps:

  (a) saturation S_e(z): the bucket theta in the root zone (0 to 1 m), hydrostatic equilibrium
      suction from 1 m down to the water table, S_e = 1 below it;
  (b) vertical effective stress with Lu, Godt & Wu (2010) suction stress (chi = S_e) and the snow
      load:  sigma'(z) = int_0^z rho_b g dz' - u_w(z) + S_e(z) s(z) + rho_w g SWE;
  (c) stiffness: ln Vs = (n_s / 2) ln sigma' - (1/2) ln rho_b + const, so
      dln Vs(z) = (n_s / 2) ln(sigma'/sigma'_ref) - (1/2) ln(rho_b / rho_b,ref)
      (the exact power-law form; to first order it is the design's (n_s/2) dsigma'/sigma' - drho/2rho);
  (d) band kernel: dv/v_b = sum_i K_b,i dln Vs_i, with K_b frozen on the station's reference
      profile Vs0(z) and normalised so that a uniform dln Vs = eps gives dv/v_b = eps.

Step (e) of the design, the N-day stack average, needs the state history and lives in the filter
(``soil_state_enkf``), which keeps a per-member buffer of this operator's daily output.

Kernels
-------
K_b is built from the fundamental-mode Rayleigh **phase**-velocity kernel of disba,
K_i(f) = (Vs_i / c) dc/dVs_i, one value per layer (the layer thickness is inside the derivative;
central differences on disba's dispersion solver, see ``phase_kernel``),
evaluated at ``N_FREQ_PER_BAND`` log-spaced frequencies inside the band. Each frequency's kernel is
divided by its own sum and the band kernel is their mean.

Why phase and not group velocity. Scaling every velocity of a layered model by (1 + eps) at fixed
geometry is a pure time scaling of the wavefield, so coda stretching returns eps exactly. At fixed
frequency the same scaling changes the phase velocity by dc/c = eps c/U (U the group velocity), and
an arrival at lapse time t = x/U shifts by dt/t = -(U/c) dc/c = -eps. So stretching a surface-wave
coda measures dv/v = (U/c) dc/c at fixed frequency: the phase-velocity kernel, scaled by U/c. The
scale cancels in the normalisation. ``codameter.uq_depth.band_sensitivity_matrix`` (0.1.0 to 0.4.0)
instead takes disba's *group*-velocity kernel dU/dVs, multiplies it by Vs/c and normalises by the sum
of its absolute values. Group-velocity kernels have negative lobes, which is what issue #247
measured (row sums 0.951, -0.152, 0.445, 0.663). This module does not use that function.

The normalisation drops the P-wave and density sensitivity: with Vs alone perturbed, a uniform eps
gives a stretching dv/v of ``vs_share`` x eps, where vs_share = (U/c) sum_i K_i is stored per band
(0.91-0.98 over the class columns of docs/dvv_operator.md; down to 0.75 at 1-2 Hz on some OSSE
station columns). The per-station gain g in the filter absorbs that factor along with the errors in
n_s and Vs0.

What the operator leaves out: only Vs is perturbed. ``near_surface_mechanics.column_properties``
also moves a Vp jump (Gassmann-Brie) and a density step with the water table; a disba check on the
full profile (``scripts/dvv_operator_vp_check.py``) finds that this changes the response to a 1 m
water-table rise little at a 2 m water table, by about -30 % in sediment at 5 m, and reverses its
sign in rock at 5-10 m and in sediment at 10 m. See docs/dvv_operator.md, Section 4.

Reference profile Vs0(z)
------------------------
Top 30 m: ``near_surface_mechanics.column_properties`` at the reference state, anchored to the
station cell's static Vs30. Below 30 m a smooth gradient through the nodes of ``dvv.pnw_velocity_profile``
(``deep_profile``) [provisional, chosen by the agent]. Vs0 sets the kernels only; dv/v never uses
the absolute level.

Hydrology below ``z_hydro_max`` (30 m by default) [provisional, chosen by the agent]: dln Vs is set
to zero there. A water-table rise lowers sigma' by about 8-9 kPa at every depth of a hydrostatic,
connected aquifer, and the relative change decays only as 1/z, so this cut-off decides how much the
1-2 Hz band sees. 30 m matches the column of ``near_surface_mechanics`` and the audit probe. The
response table in ``docs/dvv_operator.md`` gives the 100 m alternative.

Units: depths in m, stresses in kPa, SWE in mm of water (as ``forecast.snow_step``), dv/v as a
fraction (multiply by 100 for per cent).

Material parameters come from ``near_surface_mechanics`` (MATERIALS, the SOLUS soil layer); the
stress exponent can be overridden (``n_s``) because it is the least known and the OSSE varies it.

STATUS: nominal and provisional, like the materials it uses. Written with AI assistance (Claude Code),
task C of the overnight run of 2026-12-07.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from src.models import near_surface_mechanics as nsm
from src.models.dvv_coupling import RHO_W

BANDS_HZ = ((1.0, 2.0), (2.0, 4.0), (4.0, 8.0))
N_FREQ_PER_BAND = 3              # [provisional, chosen by the agent]
ROOT_DEPTH_M = 1.0
Z_HYDRO_MAX_M = 30.0             # [provisional, chosen by the agent]; see module docstring
TOP_M = 30.0                     # depth of the column_properties part of Vs0(z)
# Layer thickness (m) by depth range: dense in the top 5 m (the root zone and the shallow vadose
# zone), coarser with depth. The last layer is the half-space.
LAYERS_M = ((0.0, 5.0, 0.25), (5.0, 10.0, 0.5), (10.0, 30.0, 1.0), (30.0, 60.0, 2.0),
            (60.0, 100.0, 5.0), (100.0, 300.0, 10.0), (300.0, 600.0, 25.0),
            (600.0, 1000.0, 50.0), (1000.0, 2000.0, 100.0))
HALFSPACE = dict(vs=3400.0, vp=5800.0, rho=2700.0)
KERNEL_DP = 0.03                 # relative step of the central-difference kernel derivative


def layer_grid(layers=LAYERS_M):
    """Layer thicknesses and mid-depths (m), half-space excluded."""
    h = np.concatenate([np.full(int(round((b - a) / d)), d) for a, b, d in layers])
    z = np.cumsum(h) - h / 2.0
    return h, z


def deep_profile(z_m, vs_top, vs30, vp_top=1600.0, rho_top=2000.0):
    """Vs, Vp, rho below ``TOP_M`` [provisional, chosen by the agent]: Vs linear in depth through
    (TOP_M, vs_top), (550 m, max(2 Vs30, 800)), (2550 m, 2200 m/s), the layer values of
    ``dvv.pnw_velocity_profile``. Vp = max(1.9 Vs, 1600 m/s, vp_top) (saturated below 30 m); rho
    linear from rho_top at TOP_M to max(rho_top, 2500 kg/m3) at 2550 m. ``vp_top`` and ``rho_top``
    are the column's values at 30 m, so none of Vs, Vp or rho drops across the join (a drop there
    put a spurious low-Vp layer under rock and a kink in the kernels)."""
    z = np.asarray(z_m, float)
    vs = np.interp(z, [TOP_M, 550.0, 2550.0], [vs_top, max(2.0 * vs30, 800.0), 2200.0])
    vs = np.maximum.accumulate(np.maximum(vs, vs_top))    # never decreasing (2 Vs30 > 2200 m/s at stiff sites)
    vp = np.maximum(np.maximum(1.9 * vs, 1600.0), vp_top)
    rho = np.interp(z, [TOP_M, 2550.0], [rho_top, max(rho_top, 2500.0)])
    return vs, vp, rho


@dataclass
class VelocityModel:
    """Layered model in SI units; the last entry is the half-space (thickness 0)."""
    thickness_m: np.ndarray
    vs: np.ndarray
    vp: np.ndarray
    rho: np.ndarray

    def disba_arrays(self):
        """km, km/s, g/cm3, as disba wants them."""
        return (self.thickness_m / 1e3, self.vp / 1e3, self.vs / 1e3, self.rho / 1e3)

    def scaled_vs(self, factor):
        return VelocityModel(self.thickness_m, self.vs * factor, self.vp, self.rho)


def reference_model(static: nsm.ColumnStatic, vs30, theta_ref, wt_ref, layers=LAYERS_M):
    """Vs0(z) for one column: ``column_properties`` at the reference state over the top 30 m,
    anchored so its Vs30 equals ``vs30``, then ``deep_profile``. ``static`` holds one column."""
    if int(static.lithology[0]) not in nsm.LITHO_MATERIAL:
        raise ValueError(f"lithology code {static.lithology[0]} has no material "
                         f"(known: {sorted(nsm.LITHO_MATERIAL)})")
    st = nsm.ColumnStatic(static.lithology[:1], static.soil_thick_m[:1], static.phi_soil[:1],
                          static.theta_r_soil[:1], static.vga_soil[:1], static.vgn_soil[:1])
    nsm.anchor(st, np.array([vs30], float), np.array([theta_ref]), np.array([wt_ref]))
    col = nsm.column_properties(np.array([theta_ref]), np.array([wt_ref]), st, profiles=True)
    h, z = layer_grid(layers)
    top = z < TOP_M
    vs = np.empty_like(z); vp = np.empty_like(z); rho = np.empty_like(z)
    vs[top] = np.interp(z[top], col["z"], col["vs"][0])
    vp[top] = np.interp(z[top], col["z"], col["vp"][0])
    rho[top] = np.interp(z[top], col["z"], col["rho"][0])
    vs[~top], vp[~top], rho[~top] = deep_profile(z[~top], float(col["vs"][0, -1]), float(vs30),
                                                 float(col["vp"][0, -1]), float(col["rho"][0, -1]))
    # the half-space never sits below a faster or denser layer (CRBG density 2748 > 2700 kg/m3)
    return VelocityModel(np.append(h, 0.0), np.append(vs, max(HALFSPACE["vs"], vs[-1])),
                         np.append(vp, max(HALFSPACE["vp"], vp[-1])),
                         np.append(rho, max(HALFSPACE["rho"], rho[-1])))


def band_frequencies(bands=BANDS_HZ, n=N_FREQ_PER_BAND):
    """(n_band, n) log-spaced frequencies strictly inside each band (bin centres in log f)."""
    out = []
    for f1, f2 in bands:
        edges = np.geomspace(f1, f2, n + 1)
        out.append(np.sqrt(edges[:-1] * edges[1:]))
    return np.array(out)


def phase_velocity(model: VelocityModel, f_hz):
    """Fundamental-mode Rayleigh phase velocity (m/s) at each frequency."""
    from disba import PhaseDispersion
    f = np.atleast_1d(np.asarray(f_hz, float))
    order = np.argsort(1.0 / f)
    c = PhaseDispersion(*model.disba_arrays())(1.0 / f[order], mode=0, wave="rayleigh").velocity
    out = np.empty(len(f))
    out[order] = np.asarray(c) * 1e3
    return out


def phase_kernel(model: VelocityModel, f_hz, dp=KERNEL_DP, wave="rayleigh"):
    """K_i = (Vs_i / c) dc/dVs_i for every layer (half-space last), and c (m/s), at one frequency.

    ``wave`` is "rayleigh" (the operator's default) or "love", both the fundamental mode.

    Central differences in ln Vs_i with a relative step ``dp``, on disba's phase-velocity solver.
    disba's own ``PhaseSensitivity`` uses a one-sided step and a root tolerance of 1e-6 in c, so on
    0.25-0.5 m layers its small-step kernel is dominated by root-finding noise (9 % error on a top-5 m
    perturbation at 6 Hz with dp = 1e-3; 0.3 % with central differences at dp = 0.03, probe of
    2026-12-07)."""
    from disba import PhaseDispersion
    t = np.array([1.0 / float(f_hz)])
    th, vp, vs, rho = model.disba_arrays()
    c0 = PhaseDispersion(th, vp, vs, rho)(t, mode=0, wave=wave).velocity[0]
    k = np.zeros(len(vs))
    for i in range(len(vs)):
        up, dn = vs.copy(), vs.copy()
        up[i] *= 1.0 + dp
        dn[i] *= 1.0 - dp
        cu = PhaseDispersion(th, vp, up, rho)(t, mode=0, wave=wave).velocity[0]
        cd = PhaseDispersion(th, vp, dn, rho)(t, mode=0, wave=wave).velocity[0]
        k[i] = np.log(cu / cd) / np.log((1.0 + dp) / (1.0 - dp))
    return k, float(c0) * 1e3


@dataclass
class BandKernels:
    """Frozen band kernels of one station. ``K`` is (n_band, n_layer), half-space included, each row
    summing to 1."""
    K: np.ndarray
    thickness_m: np.ndarray
    z_mid_m: np.ndarray
    freqs_hz: np.ndarray        # (n_band, n_freq)
    c_ms: np.ndarray            # (n_band, n_freq) phase velocity
    raw_sum: np.ndarray         # (n_band, n_freq) sum_i (Vs/c) dc/dVs before normalisation
    vs_share: np.ndarray        # (n_band, n_freq) (U/c) * raw_sum: stretching dv/v per uniform eps in Vs
    bands_hz: np.ndarray

    def peak_depth_m(self):
        return self.z_mid_m[np.argmax(self.K[:, :-1] / self.thickness_m[None, :-1], axis=1)]

    def fraction_above(self, depth_m):
        return self.K[:, :-1][:, self.z_mid_m[:-1] < depth_m].sum(axis=1)


def build_band_kernels(model: VelocityModel, bands=BANDS_HZ, n_freq=N_FREQ_PER_BAND,
                       dp=KERNEL_DP):
    """Phase-velocity band kernels on ``model``, normalised per frequency, averaged over the band."""
    fr = band_frequencies(bands, n_freq)
    h = model.thickness_m
    z = np.cumsum(h) - h / 2.0
    z[-1] = np.cumsum(h)[-2]                                 # half-space: its top
    K = np.zeros((len(fr), len(h)))
    c = np.zeros(fr.shape); raw = np.zeros(fr.shape); share = np.zeros(fr.shape)
    for b, fs in enumerate(fr):
        for j, f in enumerate(fs):
            k, c[b, j] = phase_kernel(model, f, dp)
            raw[b, j] = k.sum()
            K[b] += k / raw[b, j]
            cp, cm = phase_velocity(model, [f * 1.01, f / 1.01])
            c_over_u = 1.0 - np.log(cp / cm) / np.log(1.01 ** 2)   # c/U = 1 - dln c / dln f
            share[b, j] = raw[b, j] / c_over_u
        K[b] /= len(fs)
    return BandKernels(K, h.copy(), z, fr, c, raw, share, np.asarray(bands, float))


def _kernel_key(model: VelocityModel, bands, n_freq, dp):
    blob = json.dumps([np.round(model.thickness_m, 6).tolist(), np.round(model.vs, 4).tolist(),
                       np.round(model.vp, 4).tolist(), np.round(model.rho, 4).tolist(),
                       np.asarray(bands).tolist(), n_freq, dp])
    return hashlib.sha1(blob.encode()).hexdigest()[:16]


def cached_band_kernels(model: VelocityModel, cache_dir=None, bands=BANDS_HZ,
                        n_freq=N_FREQ_PER_BAND, dp=KERNEL_DP):
    """``build_band_kernels``, frozen to ``cache_dir/<hash of the model>.npz`` when a directory is given."""
    if cache_dir is None:
        return build_band_kernels(model, bands, n_freq, dp)
    path = Path(cache_dir) / f"kernels_{_kernel_key(model, bands, n_freq, dp)}.npz"
    if path.exists():
        try:
            with np.load(path) as d:
                return BandKernels(**{k: d[k] for k in d.files})
        except (OSError, ValueError, TypeError, KeyError):       # unreadable: rebuild it
            pass
    bk = build_band_kernels(model, bands, n_freq, dp)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp.npz")   # atomic: builders may race
    np.savez(tmp, **bk.__dict__)
    os.replace(tmp, path)
    return bk


# --------------------------------------------------------------------------------------------------
# State -> dln Vs(z)
# --------------------------------------------------------------------------------------------------

def ln_vs_column(theta_root, wt_depth, swe_mm, P, z, h, n_s, root_depth=ROOT_DEPTH_M):
    """ln Vs (up to a constant), sigma' (kPa) and rho_b on layers ``z`` for M states.

    ``theta_root``, ``wt_depth``, ``swe_mm``: (M,). ``P``: the (1, L) material arrays of
    ``near_surface_mechanics._layer_params`` for one column. ``n_s``: scalar, (M,) or None (the
    material exponent of each layer). Returns three (M, L) arrays.
    """
    th = np.asarray(theta_root, float).reshape(-1, 1)
    wt = np.clip(np.asarray(wt_depth, float).reshape(-1, 1), 0.0, None)
    swe = np.asarray(swe_mm, float).reshape(-1, 1) * np.ones_like(th)
    phi = np.clip(P["phi"], 1e-3, 0.95)
    th_r = P["theta_r_frac"] * phi
    a, nv = P["vg_alpha"], P["vg_n"]
    m = 1.0 - 1.0 / nv
    zz = z[None, :]
    below = zz >= wt
    in_root = (zz < root_depth) & ~below
    # (a) saturation and suction (kPa)
    psi_eq = np.clip(nsm.GAMMA_W * (wt - zz), 0.0, nsm.PSI_MAX)
    se_eq = (1.0 + (a * psi_eq) ** nv) ** (-m)
    se_th = np.clip((np.minimum(th, phi) - th_r) / np.clip(phi - th_r, 1e-6, None), 0.0, 1.0)
    # Drier than the suction cap, the suction stress is held at its value at the cap (S_e at
    # PSI_MAX), not collapsed: clipping S_e and psi separately made S_e * psi fall to 1.5 kPa
    # between the cap and theta_r, a jump of 0.3 % in 4-8 Hz dv/v (reviewer finding, 2026-12-07).
    se_cap = (1.0 + (a * nsm.PSI_MAX) ** nv) ** (-m)
    se_root = np.clip(se_th, se_cap, 1.0)
    psi_root = np.clip(np.nan_to_num((1.0 / a) * (se_root ** (-1.0 / m) - 1.0) ** (1.0 / nv)),
                       0.0, nsm.PSI_MAX)
    se = np.where(below, 1.0, np.where(in_root, se_root, se_eq))
    psi = np.where(below, 0.0, np.where(in_root, psi_root, psi_eq))
    theta = th_r + (phi - th_r) * np.where(in_root, se_th, se)       # the density uses the actual theta
    # (b) effective stress (kPa)
    rho_b = P["rho_grain"] * (1.0 - phi) + RHO_W * theta
    w = rho_b * nsm.G_ACC * h[None, :] / 1e3
    sigma_v = np.cumsum(w, axis=1) - w / 2.0 + RHO_W * nsm.G_ACC * (swe / 1e3) / 1e3
    u_w = np.where(below, nsm.GAMMA_W * (zz - wt), 0.0)
    sig = np.clip(sigma_v - u_w + se * psi, nsm.P_MIN, None)
    # (c) stiffness
    n = P["n_exp"] if n_s is None else np.asarray(n_s, float).reshape(-1, 1) * np.ones_like(zz)
    return 0.5 * n * np.log(sig) - 0.5 * np.log(rho_b), sig, rho_b


class HydroSeismicObservationOperator:
    """Band dv/v for N stations from (theta_root, wt_depth, SWE), relative to a reference state.

    Parameters
    ----------
    static : near_surface_mechanics.ColumnStatic with N columns (the station cells).
    kernels : list of N ``BandKernels`` (frozen on each station's Vs0).
    theta_ref, wt_ref : (N,) reference state; dv/v is zero there (and SWE = 0).
    n_s : stress exponent. None: each layer's material value. A scalar or an (N,) array replaces it
        in every layer of that station.
    z_hydro_max : dln Vs is zero below this depth (m).
    """

    def __init__(self, static: nsm.ColumnStatic, kernels, theta_ref, wt_ref, n_s=None,
                 z_hydro_max=Z_HYDRO_MAX_M, root_depth=ROOT_DEPTH_M):
        self.static, self.kernels = static, list(kernels)
        self.n = len(self.kernels)
        self.theta_ref = np.broadcast_to(np.asarray(theta_ref, float), (self.n,)).copy()
        self.wt_ref = np.broadcast_to(np.asarray(wt_ref, float), (self.n,)).copy()
        self.n_s = None if n_s is None else np.broadcast_to(np.asarray(n_s, float), (self.n,)).copy()
        self.z_hydro_max, self.root_depth = float(z_hydro_max), float(root_depth)
        self._cols = []
        for i, bk in enumerate(self.kernels):
            h, z = bk.thickness_m[:-1], bk.z_mid_m[:-1]
            keep = z < self.z_hydro_max
            P = nsm._layer_params(static.subset(np.array([i])), z[keep])
            ns = None if self.n_s is None else self.n_s[i]
            ref, _, _ = ln_vs_column([self.theta_ref[i]], [self.wt_ref[i]], [0.0], P, z[keep],
                                     h[keep], ns, self.root_depth)
            self._cols.append(dict(P=P, z=z[keep], h=h[keep], keep=keep, ref=ref, n_s=ns))

    @property
    def n_bands(self):
        return self.kernels[0].K.shape[0]

    def delta_ln_vs(self, i, theta_root, wt_depth, swe_mm=0.0):
        """(M, L_keep) dln Vs at station ``i`` on the layers above ``z_hydro_max``."""
        c = self._cols[i]
        th = np.atleast_1d(np.asarray(theta_root, float))
        lv, _, _ = ln_vs_column(th, wt_depth, np.broadcast_to(swe_mm, th.shape), c["P"], c["z"],
                                c["h"], c["n_s"], self.root_depth)
        return lv - c["ref"]

    def band_dvv(self, i, theta_root, wt_depth, swe_mm=0.0):
        """(M, n_band) predicted band dv/v (fraction) at station ``i``."""
        d = self.delta_ln_vs(i, theta_root, wt_depth, swe_mm)
        Kk = self.kernels[i].K[:, :-1][:, self._cols[i]["keep"]]
        return d @ Kk.T

    def response_per_unit(self, i, wt_depth, theta_root, d_wt=-1.0, d_theta=0.1):
        """Band dv/v for a water-table change ``d_wt`` (m; negative = rise) and a root-zone theta
        change ``d_theta``, from (theta_root, wt_depth). Returns two (n_band,) arrays."""
        base = self.band_dvv(i, [theta_root], [wt_depth])[0]
        dwt = self.band_dvv(i, [theta_root], [wt_depth + d_wt])[0] - base
        dth = self.band_dvv(i, [theta_root + d_theta], [wt_depth])[0] - base
        return dwt, dth
