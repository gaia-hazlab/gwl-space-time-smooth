"""Band dv/v per metre of water table and per 0.1 of root-zone theta, for each lithology class.

The table that decides whether soil moisture stays in the dv/v demo (design README, Stage 1, "Done
when"). One nominal column per class: the audit probe's soil (1.5 m, theta_sat 0.45, theta_wp 0.10,
sand 40 %, clay 20 %) over the class substrate of ``near_surface_mechanics.MATERIALS``, anchored to
the class-mean static Vs30 of the DA test zone (Wald-Allen slope proxy, from
``cal2025_nosmap/viz/mech_by_class.csv``: unconsolidated 487, fractured bedrock 747, young volcanic
744 m/s; CRBG does not occur in the zone, 900 m/s is nominal). Kernels on the default layer grid.

    pixi run python scripts/dvv_operator_table.py --out /path/to/dir

Writes ``dvv_operator_table.csv`` and ``dvv_operator_table.md``. Written with AI assistance
(Claude Code), task C of the overnight run of 2026-12-07.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.models import hydroseismic_operator as hso  # noqa: E402
from src.models import near_surface_mechanics as nsm  # noqa: E402

CLASSES = {0: ("unconsolidated", 487.0), 1: ("fractured bedrock", 747.0),
           2: ("young volcanic", 744.0), 3: ("CRBG", 900.0)}
THETA0 = 0.25
WT_DEPTHS = (2.0, 5.0, 10.0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    t0 = time.time()
    for code, (name, vs30) in CLASSES.items():
        st = nsm.ColumnStatic.from_solus([code], [1.5], [0.45], [0.10], [40.0], [20.0])
        for wt in WT_DEPTHS:
            bk = hso.build_band_kernels(hso.reference_model(st, vs30, THETA0, wt))
            for ns_label, ns in (("material", None), ("1/3", 1 / 3), ("1/2", 0.5)):
                for zmax in (30.0, 100.0):
                    op = hso.HydroSeismicObservationOperator(st, [bk], [THETA0], [wt], n_s=ns,
                                                             z_hydro_max=zmax)
                    dwt, dth = op.response_per_unit(0, wt, THETA0, d_wt=-1.0, d_theta=0.1)
                    snow = op.band_dvv(0, [THETA0], [wt], swe_mm=100.0)[0]
                    for b, band in enumerate(hso.BANDS_HZ):
                        rows.append(dict(lithology=name, vs30=vs30, wt_m=wt, n_s=ns_label,
                                         z_hydro_max_m=zmax, band=f"{band[0]:g}-{band[1]:g} Hz",
                                         pct_per_m_rise=100 * dwt[b],
                                         pct_per_0p1_theta=100 * dth[b],
                                         pct_per_100mm_swe=100 * snow[b],
                                         kernel_peak_m=bk.peak_depth_m()[b],
                                         kernel_above_1m=bk.fraction_above(1.0)[b],
                                         kernel_above_5m=bk.fraction_above(5.0)[b],
                                         kernel_above_30m=bk.fraction_above(30.0)[b],
                                         vs_share=bk.vs_share[b].mean()))
        print(f"{name}: {time.time() - t0:.0f} s", flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(out / "dvv_operator_table.csv", index=False)
    main_rows = df[(df.n_s == "material") & (df.z_hydro_max_m == 30.0) & (df.wt_m == 5.0)]
    with open(out / "dvv_operator_table.md", "w") as fh:
        fh.write("| lithology | band | % per m rise | % per +0.1 theta | % per 100 mm SWE | "
                 "kernel peak (m) | kernel share above 1 / 5 / 30 m |\n|---|---|---|---|---|---|---|\n")
        for r in main_rows.itertuples():
            fh.write(f"| {r.lithology} | {r.band} | {r.pct_per_m_rise:+.3f} | {r.pct_per_0p1_theta:+.4f} | "
                     f"{r.pct_per_100mm_swe:+.3f} | {r.kernel_peak_m:.0f} | {r.kernel_above_1m:.3f} / "
                     f"{r.kernel_above_5m:.3f} / {r.kernel_above_30m:.3f} |\n")
    print(open(out / "dvv_operator_table.md").read())
    piv = df[df.lithology.isin(["unconsolidated", "fractured bedrock"])].pivot_table(
        index=["lithology", "wt_m", "n_s", "z_hydro_max_m"], columns="band",
        values=["pct_per_m_rise", "pct_per_0p1_theta"])
    print(piv.round(4).to_string())


if __name__ == "__main__":
    main()
