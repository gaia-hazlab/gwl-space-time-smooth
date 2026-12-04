"""Checks on a soil-state filter run: day alignment, ensemble spread, innovations.

1. Day alignment. For each point site, the correlation between day-to-day changes in the
   observations and in the open-loop ensemble mean, with the model shifted by -2..+2 days. Offsets
   are reported in absolute terms, "observation day D against model day D + k", so runs made with
   different OBS_TO_MODEL_DAY_OFFSET settings are comparable. The best k should be the run's own.
2. Spread. Per site and run (open loop, analysis): mean ensemble spread, RMSE of the ensemble mean
   against the rescaled observations, their ratio (about 1 for a well-dispersed ensemble), and the
   fraction of days the observation falls below every member or above every member (each about
   1/(n+1) for a calibrated ensemble).
3. Innovations of the assimilated observations: mean, and E[d^2] / (var_y + R) (about 1 when the
   ensemble spread plus the observation error account for the misfit).

    pixi run python scripts/check_day_alignment.py data/processed/soil_state_enkf/cal2025_nosmap

Writes ``checks.json`` into the run directory and prints a summary.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd


def run_offset(summary):
    inp = summary.get("inputs", {})
    if "obs_to_model_day_offset" in inp:
        return int(inp["obs_to_model_day_offset"])
    m = re.search(r"D\+(\d+)", str(inp.get("obs_day_alignment", "")))
    return int(m.group(1)) if m else 0


def main(run):
    run = Path(run)
    summary = json.loads((run / "summary.json").read_text())
    off = run_offset(summary)
    s = pd.read_parquet(run / "site_series.parquet")
    s = s[s["kind"] != "smap"]
    out = {"run": str(run), "run_offset": off, "alignment": {}, "spread": {}, "innovations": {}}

    for site, g in s.groupby("site"):
        g = g.set_index("date").sort_index()
        dob, dol = g["value"].asfreq("D").diff(), g["ol"].asfreq("D").diff()
        row = {}
        for lag in range(-2, 3):
            x = pd.concat([dob, dol.shift(-lag)], axis=1).dropna()
            row[off + lag] = float(x.corr().iloc[0, 1]) if len(x) > 10 else None
        out["alignment"][site] = row

    mp = run / "site_members.parquet"
    if mp.exists():
        m = pd.read_parquet(mp)
        for name in ("ol", "da"):
            piv = m[m["run"] == name].pivot_table(index=["site", "date"], columns="member",
                                                  values="value")
            j = s.set_index(["site", "date"])[["value"]].join(piv, how="inner")
            for site in j.index.get_level_values(0).unique():
                k = j.index.get_level_values(0) == site
                obs, ens = j["value"].to_numpy()[k], j.drop(columns="value").to_numpy()[k]
                sd = float(ens.std(1, ddof=1).mean())
                rmse = float(np.sqrt(np.mean((ens.mean(1) - obs) ** 2)))
                out["spread"].setdefault(site, {})[name] = {
                    "n": int(k.sum()), "spread": sd, "rmse": rmse, "ratio": rmse / sd if sd else None,
                    "obs_below_all": float((ens > obs[:, None]).all(1).mean()),
                    "obs_above_all": float((ens < obs[:, None]).all(1).mean()),
                    "expected_each": 1.0 / (ens.shape[1] + 1)}
    dp = run / "assimilation_diagnostics.parquet"
    if dp.exists():
        d = pd.read_parquet(dp)
        u = d[d["used"]]
        for kind, g in u.groupby("kind"):
            out["innovations"][kind] = {
                "n": int(len(g)), "mean": float(g["innov"].mean()),
                "ratio_d2_over_vary_plus_R": float((g["innov"] ** 2 / (g["var_y"] + g["R"])).mean()),
                "median_var_y": float(g["var_y"].median()), "median_R": float(g["R"].median())}

    (run / "checks.json").write_text(json.dumps(out, indent=2))
    print(f"run offset {off} (obs day D -> model day D+{off})")
    for site, row in out["alignment"].items():
        best = max((k for k in row if row[k] is not None), key=lambda k: row[k])
        print(f"  {site}: " + "  ".join(f"D+{k}: {v:.3f}" for k, v in row.items() if v is not None)
              + f"   best D+{best}")
    for site, r in out["spread"].items():
        for name, v in r.items():
            print(f"  {name} {site}: spread {v['spread']:.4f} rmse {v['rmse']:.4f} ratio "
                  f"{v['ratio']:.2f}; obs below all {v['obs_below_all']:.2f}, above all "
                  f"{v['obs_above_all']:.2f} (calibrated: {v['expected_each']:.2f} each)")
    for kind, v in out["innovations"].items():
        print(f"  innovations {kind}: n {v['n']} mean {v['mean']:+.4f} "
              f"E[d2]/(var_y+R) {v['ratio_d2_over_vary_plus_R']:.2f}")


if __name__ == "__main__":
    main(sys.argv[1])
