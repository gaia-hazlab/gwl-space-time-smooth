"""Near-surface share of the dv/v sensitivity, for slide 3 and the slides README.

Fundamental-mode phase-velocity kernels K_i = dln c / dln Vs_i, by central differences (Vs_i
changed by +-1 %) on disba, for Rayleigh and Love waves, five 1-D profiles and three bands (three
frequencies per band, geometrically spaced). For each profile, wave and band it writes to
kernels.csv, next to this file (git-ignored, like every data file here): the share of the kernel in the top 1 m and the top 5 m, the depths
above which 5 %, 50 % and 95 % of it lie, and the depth where K per metre peaks. Band values are
the mean over the three frequencies for shares and the median depth, the minimum for the 5 %
depth and the maximum for the 95 % depth.

Profiles: the stiff reference profile of the twin's dv/v operator (src/models/hydroseismic_operator.py,
PR #375; Vs30 487 m/s, the slope-proxy class mean for unconsolidated sediment), and four soft ones.
Water table at 5 m. Vp = max(2 Vs, 300 m/s) above it and max(1500 m/s, 2 Vs) below; density 1700
and 2000 kg/m3. Vs only: the Vp and density sensitivities are not in K.

Limits: fundamental mode only (no higher modes), no body waves in the coda, 1-D profiles.

Needs disba and the PR #375 operator. From the repository root (about ten minutes):
    PYTHONPATH=. python docs/assets/talk/slides/kernels.py
Produced with AI assistance (Claude Code).
"""
import csv
from pathlib import Path

import numpy as np
from disba import PhaseDispersion

from src.models import hydroseismic_operator as hso
from src.models import near_surface_mechanics as nsm

OUT = Path(__file__).with_name("kernels.csv")
BANDS = {"2-4 Hz": (2.0, 4.0), "4-8 Hz": (4.0, 8.0), "8-16 Hz": (8.0, 16.0)}


def grid(dz_top=0.25):
    edges = np.r_[np.arange(0, 5, dz_top), np.arange(5, 10, 0.5), np.arange(10, 30, 1.0),
                  np.arange(30, 60, 2.0), np.arange(60, 200, 5.0), np.arange(200, 600, 20.0), 600.0]
    h = np.diff(edges)
    return np.append(h, 0.0), np.append(edges[:-1] + h / 2, 600.0)   # last layer: half-space


def soft(vs_fun, wt=5.0):
    h, z = grid()
    vs = vs_fun(z)
    vp = np.where(z < wt, np.maximum(2.0 * vs, 300.0), np.maximum(1500.0, 2.0 * vs))
    rho = np.where(z < wt, 1700.0, 2000.0)
    return h, vs, vp, rho


def reference():
    st = nsm.ColumnStatic.from_solus([0], [1.5], [0.45], [0.10], [40.0], [20.0])
    m = hso.reference_model(st, 487.0, 0.25, 5.0)
    return m.thickness_m, m.vs, m.vp, m.rho


PROFILES = {
    "reference, stiff (operator, PR #375)": reference,
    "Vs 100 m/s at surface, (1+z)^0.3": lambda: soft(lambda z: 100.0 * (1 + z) ** 0.3),
    "Vs 150 m/s at surface, (1+z)^0.3": lambda: soft(lambda z: 150.0 * (1 + z) ** 0.3),
    "Vs 150 m/s at 1 m, z^(1/6)": lambda: soft(lambda z: 150.0 * np.maximum(z, 0.05) ** (1 / 6)),
    "2 m soil at 120 m/s over 400 m/s": lambda: soft(
        lambda z: np.where(z < 2.0, 120.0, 400.0 + 4.0 * (z - 2.0))),
}


def kernel(h, vs, vp, rho, f, wave, dp=0.01):
    T = np.array([1.0 / f])
    c = lambda v: PhaseDispersion(h / 1e3, vp / 1e3, v / 1e3, rho / 1e3)(T, mode=0, wave=wave).velocity[0]
    c0 = c(vs)
    K = np.empty(len(vs))
    for i in range(len(vs)):
        up, dn = vs.copy(), vs.copy()
        up[i] *= 1 + dp
        dn[i] *= 1 - dp
        K[i] = (c(up) - c(dn)) / (2 * dp) / c0
    return K


def vs30(h, vs):
    top = np.r_[0.0, np.cumsum(h[:-1])]
    th = np.clip(np.minimum(top[:-1] + h[:-1], 30.0) - top[:-1], 0.0, None)
    return 30.0 / np.sum(th / vs[:-1])


def main():
    rows = []
    for name, make in PROFILES.items():
        h, vs, vp, rho = make()
        bottom = np.cumsum(h[:-1])
        centre = bottom - h[:-1] / 2
        for wave in ("rayleigh", "love"):
            for band, (f0, f1) in BANDS.items():
                per_f = []
                for f in np.geomspace(f0, f1, 3):
                    K = kernel(h, vs, vp, rho, f, wave)
                    kmin = K.min()
                    # Central differences leave values down to about -0.002 where K is near zero;
                    # clip them so the cumulative share is monotonic for np.interp.
                    K = np.clip(K, 0.0, None)
                    share = np.cumsum(K[:-1]) / K.sum()
                    per_f.append([share[bottom <= 1.0][-1], share[bottom <= 5.0][-1],
                                  *(np.interp(p, share, bottom) for p in (0.05, 0.5, 0.95)),
                                  centre[np.argmax(K[:-1] / h[:-1])], kmin])
                a = np.array(per_f)
                rows.append({
                    "profile": name, "vs30_m_s": round(vs30(h, vs)),
                    "vs_at_0.5m_m_s": round(float(np.interp(0.5, centre, vs[:-1]))),
                    "wave": wave, "band": band,
                    "share_top_1m_pct": round(100 * a[:, 0].mean(), 1), "share_top_5m_pct": round(100 * a[:, 1].mean(), 1),
                    "depth_5pct_m": round(a[:, 2].min(), 1), "depth_50pct_m": round(a[:, 3].mean(), 1),
                    "depth_95pct_m": round(a[:, 4].max(), 1),
                    "peak_depth_min_m": round(a[:, 5].min(), 1), "peak_depth_max_m": round(a[:, 5].max(), 1),
                    "min_kernel": round(a[:, 6].min(), 5),
                })
                print(*rows[-1].values(), sep=", ", flush=True)
    with OUT.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
