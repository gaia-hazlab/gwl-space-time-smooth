"""How much does the Vs-only dv/v operator miss by ignoring the Vp and density changes?

A reviewer check of Stage 1 (seismologist finding 3, 2026-12-07). For each lithology class column of
``dvv_operator_table.py`` and a water-table rise of 1 m, build the reference Vs/Vp/rho profile and
the profile after the rise from ``near_surface_mechanics.column_properties`` (top 30 m; the deep
profile below is the same in both), and compute the stretching dv/v a coda would show,
(U/c) dln c at fixed frequency, averaged over each band's frequencies, two ways with disba:

  A: only Vs changes (Vp and rho held at the reference) -- what the operator's kernels represent;
  B: Vs, Vp and rho all change.

B / A is the factor the Vs-only operator leaves out. Writes ``vp_check.csv`` under ``--out``.

    pixi run python scripts/dvv_operator_vp_check.py --out DIR

Written with AI assistance (Claude Code), task C of the overnight run of 2026-12-07.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.models import hydroseismic_operator as hso  # noqa: E402
from src.models import near_surface_mechanics as nsm  # noqa: E402

CLASSES = {0: ("unconsolidated", 487.0), 1: ("fractured bedrock", 747.0),
           2: ("young volcanic", 744.0), 3: ("CRBG", 900.0)}
THETA0 = 0.25


def _model(st, theta, wt, base: hso.VelocityModel, layers=hso.LAYERS_M):
    """Velocity model with the top 30 m from column_properties at (theta, wt) and the deep part of
    ``base``; ``st`` must already be anchored."""
    col = nsm.column_properties(np.array([theta]), np.array([wt]), st, profiles=True)
    h, z = hso.layer_grid(layers)
    top = z < hso.TOP_M
    vs, vp, rho = base.vs.copy(), base.vp.copy(), base.rho.copy()
    vs[:-1][top] = np.interp(z[top], col["z"], col["vs"][0])
    vp[:-1][top] = np.interp(z[top], col["z"], col["vp"][0])
    rho[:-1][top] = np.interp(z[top], col["z"], col["rho"][0])
    return hso.VelocityModel(base.thickness_m, vs, vp, rho)


def stretching_dvv(ref: hso.VelocityModel, pert: hso.VelocityModel, freqs, df=0.02):
    """(U/c) dln c at each frequency, U from the reference model's dispersion."""
    f = np.asarray(freqs, float)
    c0 = hso.phase_velocity(ref, f)
    c1 = hso.phase_velocity(pert, f)
    cp = hso.phase_velocity(ref, f * (1 + df))
    cm = hso.phase_velocity(ref, f * (1 - df))
    dlnc_dlnf = np.log(cp / cm) / np.log((1 + df) / (1 - df))
    u_over_c = 1.0 / (1.0 - dlnc_dlnf)
    return u_over_c * np.log(c1 / c0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    fr = hso.band_frequencies()
    rows = []
    for code, (name, vs30) in CLASSES.items():
        for wt in (2.0, 5.0, 10.0):
            st = nsm.ColumnStatic.from_solus([code], [1.5], [0.45], [0.10], [40.0], [20.0])
            ref = hso.reference_model(st, vs30, THETA0, wt)
            sta = nsm.ColumnStatic(st.lithology[:1], st.soil_thick_m[:1], st.phi_soil[:1],
                                   st.theta_r_soil[:1], st.vga_soil[:1], st.vgn_soil[:1])
            nsm.anchor(sta, np.array([vs30]), np.array([THETA0]), np.array([wt]))
            same = _model(sta, THETA0, wt, ref)
            assert np.allclose(same.vs, ref.vs) and np.allclose(same.vp, ref.vp), "reference mismatch"
            full = _model(sta, THETA0, wt - 1.0, ref)                     # B: Vs, Vp, rho change
            vs_only = hso.VelocityModel(ref.thickness_m, full.vs, ref.vp, ref.rho)   # A
            for b, band in enumerate(hso.BANDS_HZ):
                dA = stretching_dvv(ref, vs_only, fr[b]).mean()
                dB = stretching_dvv(ref, full, fr[b]).mean()
                rows.append(dict(lithology=name, vs30=vs30, wt_m=wt, band=f"{band[0]:g}-{band[1]:g} Hz",
                                 pct_per_m_vs_only=100 * dA, pct_per_m_vs_vp_rho=100 * dB,
                                 ratio_full_to_vs_only=dB / dA if dA != 0 else np.nan))
        print(name, flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(out / "vp_check.csv", index=False)
    pd.set_option("display.width", 200)
    print(df.round(4).to_string(index=False))


if __name__ == "__main__":
    main()
