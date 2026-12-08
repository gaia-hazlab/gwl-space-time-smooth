"""Step-size convergence of the column model on a few corridor cells, with constant forcing.

    pixi run python scripts/step_convergence.py --out <dir>

One day of constant forcing is applied as 1 step of 24 h and as N steps of 24/N h (``--steps``,
default N = 2, 4, 8, 24, 48, 96), with the same total precipitation and PET and the same
temperature. The model is
``snow_step`` + ``water_budget_step`` with the shared (unperturbed) budget constants of each cell
built for that step (``budget_constants(..., dt_days=24/N h)``). The start state is the ensemble
mean of a reference checkpoint at the cell. Cells: the three SNOTEL stations of the corridor,
five corridor wells picked at HAND quantiles (``run_hourly_step.probe_wells``) and, with
``--shallow``, valid cells whose saturation deficit (specific yield x water-table depth) is
closest to 5, 15, 30, 45 and 60 mm: the cells where saturation-excess runoff can happen, which
compares each step's liquid input with that deficit.

Scenarios (December values, nominal): storm 60 mm/day at 6 degC; mixed 20 mm/day at 2 degC
(half snow); dry 0 mm at 3 degC. PET 0.3 mm/day in all.

For each cell, scenario and N, writes the end-of-day storage S (mm), head anomaly h (m), SWE (mm)
and the day's total runoff, interflow, recharge, baseflow, AET and capillary rise (mm) to
``convergence.csv``, the differences from the finest step to ``convergence_diff.csv``, the
largest absolute difference over cells to ``convergence_maxabs.csv``, and the observed order of
the storage error, log2(max|S_N - S_2N| / max|S_2N - S_4N|) over the stations and wells, to
``convergence_order.csv``.
With ``--days`` > 1 the same forcing repeats, to show how the differences accumulate.

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.run_hourly_step import probe_wells  # noqa: E402
from scripts.run_soil_state_enkf import site_cells  # noqa: E402
from scripts.soil_state_inputs import load_inputs  # noqa: E402
from src.models.forecast import snow_step  # noqa: E402
from src.models.water_budget import budget_constants, water_budget_step  # noqa: E402

SCENARIOS = {"storm": (60.0, 6.0, 0.3), "mixed": (20.0, 2.0, 0.3), "dry": (0.0, 3.0, 0.3)}
NSTEPS = (1, 2, 4, 8, 24, 48, 96)
SHALLOW_TARGETS_MM = (5.0, 15.0, 30.0, 45.0, 60.0)
FLUXES = ("runoff", "interflow", "recharge", "baseflow", "aet", "cap_rise")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ref", default="data/processed/soil_state_enkf/cal2025_nosmap")
    ap.add_argument("--manifest", default="data/processed/soil_state_inputs.json")
    ap.add_argument("--checkpoint", default="2025-11-30")
    ap.add_argument("--wells", default="data/processed/well_baseline_corridor/"
                                       "sites_shallow_for_baseline.parquet")
    ap.add_argument("--days", type=int, default=1)
    ap.add_argument("--steps", default=",".join(map(str, NSTEPS)),
                    help="steps per day, comma separated; the largest is the reference")
    ap.add_argument("--shallow", action="store_true",
                    help="add cells with a saturation deficit near 5-60 mm")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    ref, out = Path(a.ref), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    s = json.loads((ref / "summary.json").read_text())
    inp = load_inputs(a.manifest, "2025-12-01", "2025-12-01", bbox=s["bbox_5070"], smap=False)
    sites = inp.sites[inp.sites["kind"] == "insitu"].copy()
    sites["cell"] = site_cells(inp, sites)
    sites = sites[sites["cell"] >= 0]
    wells = probe_wells(a.wells, inp, 5)
    wells["cell"] = site_cells(inp, wells)
    cells = pd.concat([sites[["cell"]], wells[["cell"]]])
    ck = np.load(ref / "checkpoints" / f"{a.checkpoint}.npz")
    nsteps = sorted(int(x) for x in a.steps.split(","))
    if a.shallow:
        c_all = budget_constants(inp.theta_wp, inp.theta_fc, inp.theta_sat, inp.wt0,
                                 inp.valid.shape, root_depth_m=inp.root_depth_m, dt_days=1.0,
                                 hand_m=inp.hand, slope_tan=inp.slope_tan)
        h_mean = ck["h"].astype("float64").mean(0)
        sy = np.broadcast_to(np.asarray(c_all.specific_yield, float), inp.valid.shape)
        deficit = np.where(inp.valid, sy * np.clip(c_all.wt0 - h_mean, 0.0, None) * 1000.0, np.nan)
        pick = {}
        for target in SHALLOW_TARGETS_MM:
            i = int(np.nanargmin(np.abs(deficit - target)))
            pick[f"shallow:{deficit.ravel()[i]:.1f}mm"] = i
        cells = pd.concat([cells, pd.DataFrame({"cell": list(pick.values())},
                                               index=list(pick.keys()))])
    idx = cells["cell"].to_numpy()
    n = len(idx)
    flat = lambda v: np.asarray(v, float).ravel()[idx]
    S0, h0, swe0 = (ck[k].reshape(ck[k].shape[0], -1)[:, idx].astype("float64").mean(0)
                    for k in ("S", "h", "swe"))

    rows = []
    for name, (P, T, E) in SCENARIOS.items():
        for N in nsteps:
            dt = 1.0 / N
            c = budget_constants(flat(inp.theta_wp), flat(inp.theta_fc), flat(inp.theta_sat),
                                 flat(inp.wt0), (n,), root_depth_m=inp.root_depth_m, dt_days=dt,
                                 hand_m=flat(inp.hand), slope_tan=flat(inp.slope_tan))
            S, h, swe = S0.copy(), h0.copy(), swe0.copy()
            tot = {f: np.zeros(n) for f in FLUXES + ("liquid",)}
            for _ in range(a.days * N):
                liq, swe = snow_step(swe, np.full(n, P * dt), np.full(n, T), dt)
                S, h, fl = water_budget_step(S, h, liq, np.full(n, E * dt), c)
                tot["liquid"] += liq
                for f in FLUXES:
                    tot[f] += fl[f]
            for i, site in enumerate(cells.index):
                rows.append({"scenario": name, "n_steps_per_day": N, "step_h": 24.0 / N,
                             "site": site, "S_mm": S[i], "h_m": h[i], "swe_mm": swe[i],
                             "wt_depth_m": float(c.wt0[i] - h[i]),
                             **{f + "_mm": tot[f][i] for f in tot}})
    df = pd.DataFrame(rows)
    df.to_csv(out / "convergence.csv", index=False, float_format="%.6g")
    ref24 = df[df["n_steps_per_day"] == nsteps[-1]].set_index(["scenario", "site"])
    vals = [c for c in df.columns if c.endswith(("_mm", "_m"))]
    d = df.set_index(["scenario", "site"])
    diff = (d[vals] - ref24[vals].reindex(d.index)).assign(n_steps_per_day=d["n_steps_per_day"])
    diff = diff.reset_index()
    diff.to_csv(out / "convergence_diff.csv", index=False, float_format="%.6g")
    # shallow cells cross the saturation-excess threshold, which is not a smooth function of the
    # step: keep them apart from the others
    diff["group"] = np.where(diff["site"].str.startswith("shallow:"), "shallow", "stations+wells")
    summ = (diff.groupby(["group", "scenario", "n_steps_per_day"])[vals]
            .agg(lambda x: float(np.abs(x).max())).reset_index())
    summ.to_csv(out / "convergence_maxabs.csv", index=False, float_format="%.6g")
    # observed order from three successive solutions N, 2N, 4N (no reference needed):
    # p = log2(max|S_N - S_2N| / max|S_2N - S_4N|) over the stations and wells
    deep = df[~df["site"].str.startswith("shallow:")]
    rows_o = []
    for sc, g in deep.groupby("scenario"):
        S = g.pivot(index="site", columns="n_steps_per_day", values="S_mm")
        for N in nsteps:
            if 2 * N in S and 4 * N in S:
                d1 = float((S[N] - S[2 * N]).abs().max())
                d2 = float((S[2 * N] - S[4 * N]).abs().max())
                rows_o.append({"scenario": sc, "steps_per_day": f"{N},{2 * N},{4 * N}",
                               "max_dS_N_2N": d1, "max_dS_2N_4N": d2,
                               "order": np.log2(d1 / d2) if d2 > 0 else np.nan})
    pd.DataFrame(rows_o).to_csv(out / "convergence_order.csv", index=False, float_format="%.4g")
    with pd.option_context("display.width", 250, "display.max_columns", 30):
        print(summ.round(4).to_string(index=False))


if __name__ == "__main__":
    main()
