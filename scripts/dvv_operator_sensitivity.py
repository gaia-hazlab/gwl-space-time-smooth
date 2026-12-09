"""dv/v sensitivity by frequency and depth, on stiff and soft near-surface profiles, and what it
does to the operator's response to the water table and to root-zone theta.

Section 4 of docs/dvv_operator.md concluded that soil moisture is not observable with the 1-8 Hz
bands. That rested on one kernel shape: fundamental-mode Rayleigh waves on the class-mean profile
of unconsolidated sediment (Vs30 487 m/s, about 290 m/s in the soil). This script repeats the
calculation on five profiles, for Rayleigh and Love waves, at 12 frequencies from 1.1 to 14 Hz
(the three log-centred frequencies of each of the bands 1-2, 2-4, 4-8 and 8-16 Hz), with the
operator's own kernel (``hydroseismic_operator.phase_kernel``) and layer grid.

Profiles (Vp = max(2 Vs, 300 m/s) above the 5 m water table and max(1500 m/s, 2 Vs) below it;
density 1700 and 2000 kg/m3):

- reference: the operator's sediment column (``reference_model``, Vs30 487 m/s), as in Section 4;
- Vs 100 m/s at the surface, 100 (1 + z)^0.3;
- Vs 150 m/s at the surface, 150 (1 + z)^0.3;
- Vs 150 m/s at 1 m, 150 z^(1/6);
- 2 m of soil at 120 m/s over 400 m/s + 4 m/s per m.

Outputs, in --out:

- ``sensitivity_by_frequency.csv``: per profile, wave and frequency, the share of the kernel above
  1, 5 and 30 m, the depths above which 5, 50 and 95 % of it lie, and the peak depth (per metre).
- ``sensitivity_by_band.csv``: the same per band (shares and median depth: mean over the band's
  three frequencies; 5 % depth: minimum; 95 % depth: maximum), plus the operator's band dv/v per
  metre of water-table rise and per +0.1 root-zone theta, for the sediment column of Section 4
  (soil 1.5 m, theta 0.25, water table 5 m) with each profile's band kernels. The mechanics, and so
  dln Vs(z), are the same for every profile; only the kernel changes. n_s material and 1/2;
  hydrology cut-off 30 and 100 m.
- ``sensitivity.md``: the tables quoted in docs/dvv_operator.md.

Limits: fundamental mode only, no overtones and no body waves; 1-D profiles; Vs kernel only.

    pixi run python scripts/dvv_operator_sensitivity.py --out /path/to/dir [--workers 10]

Written with AI assistance (Claude Code), 2026-12-09.
"""
from __future__ import annotations

import argparse
import sys
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.models import hydroseismic_operator as hso  # noqa: E402
from src.models import near_surface_mechanics as nsm  # noqa: E402

BANDS = ((1.0, 2.0), (2.0, 4.0), (4.0, 8.0), (8.0, 16.0))
WAVES = ("rayleigh", "love")
THETA0, WT0 = 0.25, 5.0


def static_column():
    """The sediment column of Section 4: the audit probe's soil over unconsolidated substrate."""
    return nsm.ColumnStatic.from_solus([0], [1.5], [0.45], [0.10], [40.0], [20.0])


def soft_model(vs_fun, wt=WT0):
    h, z = hso.layer_grid()
    zz = np.append(z, np.sum(h))                       # half-space: its top
    vs = vs_fun(zz)
    vp = np.where(zz < wt, np.maximum(2.0 * vs, 300.0), np.maximum(1500.0, 2.0 * vs))
    rho = np.where(zz < wt, 1700.0, 2000.0)
    return hso.VelocityModel(np.append(h, 0.0), vs, vp, rho)


PROFILES = {
    "reference (Vs30 487)": lambda: hso.reference_model(static_column(), 487.0, THETA0, WT0),
    "100 m/s at surface": lambda: soft_model(lambda z: 100.0 * (1 + z) ** 0.3),
    "150 m/s at surface": lambda: soft_model(lambda z: 150.0 * (1 + z) ** 0.3),
    "150 m/s at 1 m, z^(1/6)": lambda: soft_model(lambda z: 150.0 * np.maximum(z, 0.05) ** (1 / 6)),
    "2 m soil, 120 over 400 m/s": lambda: soft_model(
        lambda z: np.where(z < 2.0, 120.0, 400.0 + 4.0 * (z - 2.0))),
}


def vs30(model):
    top = np.r_[0.0, np.cumsum(model.thickness_m[:-1])]
    th = np.clip(np.minimum(top[:-1] + model.thickness_m[:-1], 30.0) - top[:-1], 0.0, None)
    return 30.0 / np.sum(th / model.vs[:-1])


def kernels_for(args):
    """All 12 frequencies for one (profile, wave): (freqs (4, 3), kernels (4, 3, n_layer), c)."""
    name, wave = args
    model = PROFILES[name]()
    fr = hso.band_frequencies(BANDS, hso.N_FREQ_PER_BAND)
    k = np.zeros(fr.shape + (len(model.vs),))
    c = np.zeros(fr.shape)
    for b in range(fr.shape[0]):
        for j in range(fr.shape[1]):
            k[b, j], c[b, j] = hso.phase_kernel(model, fr[b, j], wave=wave)
    return name, wave, fr, k, c


def depth_stats(k, h):
    """Shares and percentile depths of one kernel (half-space last). Central differences leave
    values near zero slightly negative; they are clipped so the running share is monotonic."""
    k = np.clip(k, 0.0, None)
    share = np.cumsum(k[:-1]) / k.sum()
    bottom = np.cumsum(h[:-1])
    centre = bottom - h[:-1] / 2.0
    above = lambda d: share[bottom <= d + 1e-9][-1]
    pct = [float(np.interp(p, share, bottom)) for p in (0.05, 0.5, 0.95)]
    return dict(share_above_1m=above(1.0), share_above_5m=above(5.0), share_above_30m=above(30.0),
                depth_5pct_m=pct[0], depth_50pct_m=pct[1], depth_95pct_m=pct[2],
                peak_depth_m=float(centre[np.argmax(k[:-1] / h[:-1])]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--workers", type=int, default=10)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    jobs = [(n, w) for n in PROFILES for w in WAVES]
    with Pool(min(a.workers, len(jobs))) as pool:
        results = pool.map(kernels_for, jobs)

    st = static_column()
    by_f, by_b = [], []
    for name, wave, fr, k, c in results:
        model = PROFILES[name]()
        h = model.thickness_m
        z = np.cumsum(h) - h / 2.0
        z[-1] = np.cumsum(h)[-2]
        meta = dict(profile=name, vs30_m_s=round(vs30(model)),
                    vs_at_0p5m_m_s=round(float(np.interp(0.5, z[:-1], model.vs[:-1]))), wave=wave)
        stats = np.empty(fr.shape, dtype=object)
        for b in range(fr.shape[0]):
            for j in range(fr.shape[1]):
                stats[b, j] = depth_stats(k[b, j], h)
                by_f.append(dict(meta, freq_hz=round(float(fr[b, j]), 3),
                                 phase_velocity_m_s=round(float(c[b, j]), 1),
                                 min_kernel=float(k[b, j].min()), **stats[b, j]))
        # band kernels exactly as the operator builds them: per-frequency unit sum, band mean
        kc = np.clip(k, 0.0, None)
        K = (kc / kc.sum(axis=2, keepdims=True)).mean(axis=1)
        nanb = np.full(fr.shape, np.nan)
        bk = hso.BandKernels(K, h.copy(), z, fr, c, nanb, nanb, np.asarray(BANDS, float))
        resp = {}
        for ns_label, ns in (("material", None), ("1/2", 0.5)):
            for zmax in (30.0, 100.0):
                op = hso.HydroSeismicObservationOperator(st, [bk], [THETA0], [WT0], n_s=ns,
                                                         z_hydro_max=zmax)
                resp[(ns_label, zmax)] = op.response_per_unit(0, WT0, THETA0, d_wt=-1.0, d_theta=0.1)
        for b, band in enumerate(BANDS):
            s = list(stats[b])
            row = dict(meta, band=f"{band[0]:g}-{band[1]:g} Hz",
                       share_above_1m=np.mean([x["share_above_1m"] for x in s]),
                       share_above_5m=np.mean([x["share_above_5m"] for x in s]),
                       share_above_30m=np.mean([x["share_above_30m"] for x in s]),
                       depth_5pct_m=min(x["depth_5pct_m"] for x in s),
                       depth_50pct_m=np.mean([x["depth_50pct_m"] for x in s]),
                       depth_95pct_m=max(x["depth_95pct_m"] for x in s))
            for (ns_label, zmax), (dwt, dth) in resp.items():
                tag = f"ns_{'mat' if ns_label == 'material' else 'half'}_cut{zmax:.0f}"
                row[f"pct_per_m_rise_{tag}"] = 100 * dwt[b]
                row[f"pct_per_0p1_theta_{tag}"] = 100 * dth[b]
            by_b.append(row)

    df_f, df_b = pd.DataFrame(by_f), pd.DataFrame(by_b)
    df_f.to_csv(out / "sensitivity_by_frequency.csv", index=False, float_format="%.5g")
    df_b.to_csv(out / "sensitivity_by_band.csv", index=False, float_format="%.5g")

    pc = lambda x: f"{100 * x:.1f}"
    lines = ["# dv/v sensitivity by frequency and depth", "",
             "Share of the fundamental-mode phase kernel above 1 / 5 / 30 m (%), and the median "
             "depth (m), per frequency. Written by scripts/dvv_operator_sensitivity.py.", ""]
    for wave in WAVES:
        lines += [f"## {wave.capitalize()}", "",
                  "| f (Hz) | " + " | ".join(PROFILES) + " |",
                  "|---|" + "---|" * len(PROFILES)]
        for f in sorted(df_f.freq_hz.unique()):
            cells = []
            for name in PROFILES:
                r = df_f[(df_f.profile == name) & (df_f.wave == wave) & (df_f.freq_hz == f)].iloc[0]
                cells.append(f"{pc(r.share_above_1m)} / {pc(r.share_above_5m)} / "
                             f"{pc(r.share_above_30m)}; {r.depth_50pct_m:.0f} m")
            lines.append(f"| {f:.2f} | " + " | ".join(cells) + " |")
        lines.append("")
    lines += ["## Operator response, sediment column, water table 5 m, n_s material, cut-off 30 m", "",
              "| profile | wave | band | % per m rise | % per +0.1 theta | theta, other n_s / cut-off |",
              "|---|---|---|---|---|---|"]
    for _, r in df_b.iterrows():
        other = ", ".join(f"{r[f'pct_per_0p1_theta_{t}']:+.3f}"
                          for t in ("ns_mat_cut100", "ns_half_cut30", "ns_half_cut100"))
        lines.append(f"| {r.profile} | {r.wave} | {r.band} | {r.pct_per_m_rise_ns_mat_cut30:+.3f} | "
                     f"{r.pct_per_0p1_theta_ns_mat_cut30:+.4f} | {other} |")
    (out / "sensitivity.md").write_text("\n".join(lines) + "\n")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
