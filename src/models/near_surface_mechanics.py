"""Near-surface mechanical properties (Vs, Vp, density, top 30 m) from the soil-water state.

Translates the filter's water state (root-zone theta, water-table depth) into the elastic
properties of the top 30 m, per cell, with the rock physics chosen by the cell's lithology
class. The output is Vs30, Vp30 and rho30 per day, and their change relative to a reference
state.

The column
----------
Each cell is a 1-D column of layers from 0 to ``Z_MAX`` (30 m):

  * a **soil layer** from the surface to the SOLUS soil thickness, with SOLUS porosity
    (``theta_sat``) and texture-based van Genuchten retention (``dvv_coupling.coupling_envelope``);
  * the **substrate** below it, one material per lithology class (``MATERIALS``): unconsolidated
    glacial/alluvial sediment, fractured bedrock, young volcanic rock, or Columbia River Basalt.

Water content in the column
  * 0 to ``root_depth`` (1 m): the filter's root-zone theta (capped at each layer's porosity);
  * root zone to water table: capillary equilibrium, suction psi = gamma_w (wt - z), retention
    from the layer's van Genuchten curve;
  * below the water table: saturated.

Mechanics per layer
  * density            rho = rho_grain (1 - phi) + rho_w theta
  * effective stress   sigma'_v = sigma_v - u,   u = gamma_w (z - wt) below the table,
                       u = -S_e psi above it (Bishop with chi = S_e; suction stress, Lu & Likos 2006)
                       p' = sigma'_v (1 + 2 K0) / 3
  * shear modulus      G = G_ref (p' / p_ref)^n          (n = 1/3 Hertz-Mindlin for soil, as in
                                                          dvv_coupling; 0.5 for sediment, Hardin;
                                                          small for fractured rock)
  * Vs                 sqrt(G / rho)                      (the fluid does not carry shear)
  * Vp                 Gassmann (1951) fluid substitution on a dry frame with Poisson ratio nu_dry,
                       pore fluid modulus by Brie et al. (1995) mixing of water and air (exponent e)

Averages over the top 30 m: Vs30 = 30 / sum(h / Vs) (the NEHRP definition), Vp30 likewise,
rho30 = thickness-weighted mean.

Anchoring
---------
The absolute level of G is the least known part. Each column's G is scaled by one factor per
cell so that at the reference state (the run-mean theta and water table) its Vs30 equals a static
Vs30 map (the Wald-Allen slope proxy, or the SVM when staged). The static map sets the level; the
physics above sets how it changes with water. dVs30 in percent is therefore insensitive to
G_ref, and sensitive to the stress exponent n, the porosity, the retention curve and K0.

STATUS: every number in MATERIALS is NOMINAL and PROVISIONAL, chosen from textbook ranges, not
calibrated against boreholes or measured dv/v in this domain (pending #338/#342). Not modelled:
weathering gradients inside the rock classes, cementation, hysteresis in retention, frequency
dependence (patchy saturation is only approximated by the Brie exponent), and the difference
between the 1 m bucket and real moisture profiles.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

from src.models.dvv_coupling import N_EXP, P_REF, RHO_W, coupling_envelope

G_ACC = 9.81                 # m/s^2
GAMMA_W = RHO_W * G_ACC / 1e3  # kPa per m of water
K_WATER = 2.25e9             # Pa
K_AIR = 1.42e5               # Pa, adiabatic air at 1 atm
Z_MAX = 30.0                 # m
DZ = 0.5                     # m, layer thickness above 5 m; 1 m below
PSI_MAX = 1500.0             # kPa, suction cap (about the wilting point)
P_MIN = 1.0                  # kPa, floor on mean effective stress


@dataclass(frozen=True)
class Material:
    """Rock-physics parameters of one material. NOMINAL, PROVISIONAL (see module docstring)."""
    name: str
    phi: float | None        # porosity; None = taken per cell from SOLUS theta_sat (soil only)
    rho_grain: float         # kg/m^3
    g_ref_mpa: float         # dry-frame shear modulus at p' = P_REF (100 kPa), before anchoring
    n_exp: float             # G proportional to p'^n
    nu_dry: float            # dry-frame Poisson ratio
    k_mineral_gpa: float     # mineral bulk modulus
    vg_alpha: float | None   # van Genuchten alpha, 1/kPa; None = from SOLUS texture
    vg_n: float | None
    theta_r_frac: float      # residual water content as a fraction of porosity (substrate only)
    note: str


MATERIALS: dict[str, Material] = {
    "soil": Material("soil", None, 2650.0, 75.0, N_EXP, 0.20, 37.0, None, None, 0.0,
                     "SOLUS soil layer on every class; G_ref and n as in dvv_coupling"),
    "unconsolidated": Material("unconsolidated", 0.30, 2650.0, 150.0, 0.50, 0.20, 37.0, 0.20, 1.6, 0.10,
                               "glacial drift, outwash, till, alluvium, lahar; Hardin-type n=0.5"),
    "fractured_bedrock": Material("fractured_bedrock", 0.05, 2700.0, 1200.0, 0.10, 0.25, 50.0, 0.50, 1.4, 0.10,
                                  "Western Cascades / pre-Quaternary sedimentary, metamorphic, "
                                  "intrusive and Tertiary volcanic rock; weak stress dependence"),
    "young_volcanic": Material("young_volcanic", 0.12, 2800.0, 600.0, 0.15, 0.27, 60.0, 0.50, 1.4, 0.10,
                               "Quaternary/Pliocene lavas and edifices; rubbly flow tops, vesicles"),
    "crbg": Material("crbg", 0.08, 2900.0, 3000.0, 0.05, 0.25, 70.0, 0.50, 1.4, 0.10,
                     "Columbia River Basalt Group; dense flow interiors, jointed"),
}
# lithology class code (src.features.hydrogeologic_domains) -> substrate material
LITHO_MATERIAL = {0: "unconsolidated", 1: "fractured_bedrock", 2: "young_volcanic", 3: "crbg"}
K0 = 0.5                     # lateral earth-pressure coefficient at rest
BRIE_E = 3.0                 # Brie fluid-mixing exponent (e ~ 40 approaches Wood / uniform mixing)


def parameter_table() -> list[dict]:
    """The material table as plain rows, for the dashboard and the run record."""
    rows = []
    for code, key in [(None, "soil")] + sorted(LITHO_MATERIAL.items()):
        r = asdict(MATERIALS[key])
        r["lithology_code"] = code
        rows.append(r)
    return rows


def depths(z_max=Z_MAX, dz=DZ, z_fine=5.0, dz_deep=1.0):
    """Layer tops, mid-points and thicknesses (m): ``dz`` layers to ``z_fine`` (where the soil, the
    root zone and the steepest suction gradients are), ``dz_deep`` layers below it."""
    tops = np.concatenate([np.arange(0.0, min(z_fine, z_max), dz),
                           np.arange(min(z_fine, z_max), z_max, dz_deep)])
    h = np.diff(np.append(tops, z_max))
    return tops, tops + h / 2, h


@dataclass
class ColumnStatic:
    """Per-cell static inputs, 1-D over N cells."""
    lithology: np.ndarray     # int class 0..3
    soil_thick_m: np.ndarray
    phi_soil: np.ndarray      # SOLUS theta_sat
    theta_r_soil: np.ndarray  # SOLUS theta_wp
    vga_soil: np.ndarray
    vgn_soil: np.ndarray
    g_scale: np.ndarray | None = None  # anchoring factor on G, per cell

    @classmethod
    def from_solus(cls, lithology, soil_thick_m, theta_sat, theta_wp, sand_pct, clay_pct):
        env = coupling_envelope(sand_pct, clay_pct, theta_wp, theta_sat)
        f = lambda a: np.asarray(a, "float64").ravel()
        return cls(np.asarray(lithology).ravel().astype(int), f(soil_thick_m), f(theta_sat),
                   f(theta_wp), f(env.vg_alpha), f(env.vg_n))

    def subset(self, idx):
        g = None if self.g_scale is None else self.g_scale[idx]
        return ColumnStatic(self.lithology[idx], self.soil_thick_m[idx], self.phi_soil[idx],
                            self.theta_r_soil[idx], self.vga_soil[idx], self.vgn_soil[idx], g)


def _layer_params(st: ColumnStatic, zmid):
    """(N, L) arrays of material parameters: soil above soil_thick, substrate below."""
    in_soil = zmid[None, :] < st.soil_thick_m[:, None]
    keys = ["phi", "rho_grain", "g_ref_mpa", "n_exp", "nu_dry", "k_mineral_gpa", "vg_alpha",
            "vg_n", "theta_r_frac"]
    sub = {k: np.zeros(st.lithology.shape) for k in keys}
    for code, name in LITHO_MATERIAL.items():
        m = st.lithology == code
        for k in keys:
            sub[k][m] = getattr(MATERIALS[name], k)
    soil = MATERIALS["soil"]
    soil_vals = {"phi": st.phi_soil, "vg_alpha": st.vga_soil, "vg_n": st.vgn_soil,
                 "theta_r_frac": st.theta_r_soil / np.clip(st.phi_soil, 1e-6, None)}
    out = {}
    for k in keys:
        s = soil_vals.get(k, np.full(st.lithology.shape, getattr(soil, k), dtype=float))
        out[k] = np.where(in_soil, s[:, None], sub[k][:, None])
    return out


def gassmann_k_sat(k_dry, k_min, k_fl, phi):
    """Gassmann (1951) saturated bulk modulus (Pa)."""
    beta = 1.0 - k_dry / k_min
    return k_dry + beta ** 2 / (phi / k_fl + (1.0 - phi) / k_min - k_dry / k_min ** 2)


def brie_k_fluid(sw, e=BRIE_E):
    """Pore-fluid bulk modulus for water saturation sw (Brie et al. 1995)."""
    return (K_WATER - K_AIR) * np.clip(sw, 0.0, 1.0) ** e + K_AIR


def column_properties(theta_root, wt_depth, st: ColumnStatic, root_depth=1.0, z_max=Z_MAX,
                      dz=DZ, profiles=False):
    """Vs30, Vp30, rho30 for N columns given root-zone theta (N,) and water-table depth (N,).

    Returns a dict of (N,) arrays: vs30, vp30, rho30 (m/s, m/s, kg/m^3); with ``profiles=True``
    also the (N, L) layer arrays vs, vp, rho, p_eff, theta and the depth axis z.
    """
    theta_root = np.asarray(theta_root, "float64").ravel()
    wt = np.clip(np.asarray(wt_depth, "float64").ravel(), 0.0, None)
    _, z, h = depths(z_max, dz)
    P = _layer_params(st, z)
    phi = np.clip(P["phi"], 1e-3, 0.95)
    theta_r = P["theta_r_frac"] * phi
    m_vg = 1.0 - 1.0 / P["vg_n"]

    below = z[None, :] >= wt[:, None]
    psi = np.clip(GAMMA_W * (wt[:, None] - z[None, :]), 0.0, PSI_MAX)        # kPa, above table
    se_eq = (1.0 + (P["vg_alpha"] * psi) ** P["vg_n"]) ** (-m_vg)
    theta = theta_r + (phi - theta_r) * se_eq
    in_root = (z[None, :] < root_depth) & ~below
    theta = np.where(in_root, np.minimum(theta_root[:, None], phi), theta)
    theta = np.where(below, phi, theta)
    se = np.clip((theta - theta_r) / np.clip(phi - theta_r, 1e-6, None), 1e-3, 1.0)
    # suction consistent with the water content actually in each layer
    psi_layer = (1.0 / P["vg_alpha"]) * (se ** (-1.0 / m_vg) - 1.0) ** (1.0 / P["vg_n"])
    psi_layer = np.where(below, 0.0, np.clip(np.nan_to_num(psi_layer, nan=0.0), 0.0, PSI_MAX))

    rho = P["rho_grain"] * (1.0 - phi) + RHO_W * theta                       # kg/m^3
    w = rho * G_ACC * h[None, :] / 1e3                                        # kPa per layer
    sigma_v = np.cumsum(w, axis=1) - w / 2.0
    u = np.where(below, GAMMA_W * (z[None, :] - wt[:, None]), -se * psi_layer)
    p_eff = np.clip((sigma_v - u) * (1.0 + 2.0 * K0) / 3.0, P_MIN, None)

    G = P["g_ref_mpa"] * 1e6 * (p_eff / P_REF) ** P["n_exp"]
    if st.g_scale is not None:
        G = G * st.g_scale[:, None]
    nu = P["nu_dry"]
    k_dry = G * 2.0 * (1.0 + nu) / (3.0 * (1.0 - 2.0 * nu))
    k_min = P["k_mineral_gpa"] * 1e9
    k_sat = gassmann_k_sat(k_dry, k_min, brie_k_fluid(theta / phi), phi)
    vs = np.sqrt(G / rho)
    vp = np.sqrt((k_sat + 4.0 / 3.0 * G) / rho)

    H = h.sum()
    out = {"vs30": H / (h[None, :] / vs).sum(1), "vp30": H / (h[None, :] / vp).sum(1),
           "rho30": (rho * h[None, :]).sum(1) / H}
    if profiles:
        out.update(vs=vs, vp=vp, rho=rho, p_eff=p_eff, theta=theta, z=z, h=h)
    return out


def anchor(st: ColumnStatic, vs30_static, theta_ref, wt_ref, **kw):
    """Set st.g_scale so that Vs30 at (theta_ref, wt_ref) equals vs30_static, per cell.

    Vs scales with sqrt(G) at fixed state, so one pass is exact. Cells with no static Vs30 keep
    their unanchored G (g_scale = 1) and are reported as such by the caller.
    """
    st.g_scale = None
    ref = column_properties(theta_ref, wt_ref, st, **kw)["vs30"]
    s = (np.asarray(vs30_static, "float64").ravel() / ref) ** 2
    st.g_scale = np.where(np.isfinite(s) & (s > 0), s, 1.0)
    return st


def properties_chunked(theta_root, wt_depth, st: ColumnStatic, chunk=50_000, threads=None, **kw):
    """column_properties over many cells, in chunks run on threads (NumPy releases the GIL in the
    element-wise work, so this scales with cores). Memory: about chunk x 60 layers x 20 arrays per
    thread. The result does not depend on chunk size or thread count."""
    import os
    from concurrent.futures import ThreadPoolExecutor
    n = len(st.lithology)
    out = {k: np.empty(n) for k in ("vs30", "vp30", "rho30")}
    th, wt = np.asarray(theta_root).ravel(), np.asarray(wt_depth).ravel()
    slices = [slice(a, min(n, a + chunk)) for a in range(0, n, chunk)]

    def one(sl):
        r = column_properties(th[sl], wt[sl], st.subset(sl), **kw)
        for k in out:
            out[k][sl] = r[k]

    threads = threads or int(os.environ.get("MECH_THREADS", min(16, os.cpu_count() or 1)))
    if threads <= 1 or len(slices) == 1:
        for sl in slices:
            one(sl)
    else:
        with ThreadPoolExecutor(threads) as ex:
            list(ex.map(one, slices))
    return out
