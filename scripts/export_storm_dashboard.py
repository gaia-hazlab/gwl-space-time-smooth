"""Tables of the December 2025 storm runs for the soil-state dashboard.

For each run under data/processed/storm_fs/<tag>/ (box runs only), writes one row to
data/processed/storm_fs/compare/storm_runs.csv: box, lateral conductivity factor, bedrock Ksat,
share of steep cells (>= 25 deg) below FS 1 before and during the storm, reports in the box, and
the AUC of storm-minimum FS against the WA DNR storm reports, with slope alone as the baseline.
Runs that carry several strength sets also give one row per set in storm_strength.csv.

    PYTHONPATH=. python scripts/export_storm_dashboard.py green_1d_rock1e-07 ne_lat30_rock1e-07

Produced with AI assistance (Claude Code)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

sys.path.insert(0, str(Path(__file__).parent))
from score_storm_inventory import score, storm_reports  # noqa: E402

BASE = Path("data/processed/storm_fs")
BOXES = {"[-1955000, 2930000, -1940000, 2945000]": "NW of Rainier (no reports)",
         "[-1947000.0, 2955000.0, -1932000.0, 2970000.0]": "Green River",
         "[-1955000.0, 2945000.0, -1925000.0, 2985000.0]": "NE corridor"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tags", nargs="+")
    a = ap.parse_args()
    rep = storm_reports()
    rows, srows = [], []
    for tag in a.tags:
        s = json.loads((BASE / tag / "summary.json").read_text())
        arg = s["args"]
        ds = xr.open_zarr(BASE / tag / "hourly.zarr")
        steep = ds.slope.values >= 25
        pre = ds.fs_min.sel(time=slice(None, "2025-12-07T12")).min("time").values
        fm = ds.fs_min.sel(time=slice("2025-12-07T12", "2025-12-16T00")).min("time").values
        sc = score(tag, rep, np.random.default_rng(0))
        n = sc["reports_in_box"]
        g = lambda k, f="auc": sc[k][f] if n else None  # noqa: E731
        rows.append(dict(
            run=tag, box=BOXES.get(json.dumps(arg["box"]), json.dumps(arg["box"])),
            lateral="none" if arg.get("no_lateral") else f"x{arg.get('anisotropy', 1):g}",
            rock_ks=arg["rock_ks"], columns=s["columns"], steep_cells=int(steep.sum()),
            below1_prestorm=round(float((pre[steep] < 1).mean()), 3),
            below1_storm=round(float((fm[steep] < 1).mean()), 3),
            reports=n, auc_cell=g("storm_min_fs_cell"),
            auc_lo=g("storm_min_fs_cell", "ci95")[0] if n else None,
            auc_hi=g("storm_min_fs_cell", "ci95")[1] if n else None,
            auc_3x3=g("storm_min_fs_3x3_min"), auc_slope=g("neg_slope_cell"),
            auc_slope_3x3=g("neg_slope_3x3_min")))
        for st, v in sc.get("strength_sets", {}).items():
            ph, ce, cr = (float(x) for x in st.split(":"))
            k = f"storm_min_fs[{st}]_cell"
            srows.append(dict(run=tag, strength=st, phi_deg=ph, c_eff_kpa=ce / 1e3,
                              c_root_kpa=cr / 1e3, **v, reports=n,
                              auc_cell=sc[k]["auc"] if n else None,
                              auc_lo=sc[k]["ci95"][0] if n else None,
                              auc_hi=sc[k]["ci95"][1] if n else None,
                              auc_3x3=sc[f"storm_min_fs[{st}]_3x3_min"]["auc"] if n else None))
    out = BASE / "compare"
    pd.DataFrame(rows).to_csv(out / "storm_runs.csv", index=False)
    if srows:
        pd.DataFrame(srows).to_csv(out / "storm_strength.csv", index=False)
    print(pd.DataFrame(rows).to_string())
    if srows:
        print(pd.DataFrame(srows).to_string())


if __name__ == "__main__":
    main()
