"""Check that the daily path still reproduces a reference filter run bit for bit, on a short window.

    PROJ_NETWORK=ON pixi run python scripts/check_step_repro.py \\
        --ref data/processed/soil_state_enkf/cal2025_nosmap --start 2025-01-01 --end 2025-01-15 \\
        --out /tmp/repro

Reruns the reference's open loop and analysis from its start date with ``run`` and the daily clock,
the reference's members, seed, holdout and area. The analysis assimilates the reference's own
rescaled observations (``site_series.parquet``), because the rescaling was fitted on a period
outside a short window. Compares, value by value:

  site_members.parquet   every member at every site, open loop and analysis (float32)
  state_daily.zarr       ensemble mean and spread of theta and wt_depth on every cell (float32)

and writes ``repro.json``. Exit status 1 if anything differs.

PROJ_NETWORK. ``soil_state_inputs`` interpolates PRISM to the 90 m cell centres after converting
them to longitude/latitude with pyproj. With PROJ's network grids on, the NAD83 -> WGS84 step uses
a grid shift; off, it is a null transformation. The two put the cell centres about 0.2 m apart,
which changes the interpolated forcing by about 1e-5 relative. ``cal2025_nosmap`` was made with
network grids on: run this check, and any run that restarts from its checkpoints, with
PROJ_NETWORK=ON. ``repro.json`` records the setting.

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.run_soil_state_enkf import run, site_cells, split_sites  # noqa: E402
from scripts.soil_state_inputs import load_inputs  # noqa: E402
from src.models.soil_state_enkf import FilterConfig, PerturbationSpec  # noqa: E402


def compare(a, b):
    a, b = np.asarray(a), np.asarray(b)
    both_nan = np.isnan(a) & np.isnan(b)
    diff = (a != b) & ~both_nan
    d = np.abs(np.where(both_nan, 0.0, a.astype("float64") - b.astype("float64")))
    return {"n": int(a.size), "n_differ": int(diff.sum()),
            "max_abs_diff": float(np.nanmax(d)) if d.size else 0.0}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ref", default="data/processed/soil_state_enkf/cal2025_nosmap")
    ap.add_argument("--manifest", default="data/processed/soil_state_inputs.json")
    ap.add_argument("--start", default=None, help="default: the reference's first day")
    ap.add_argument("--end", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    import pyproj
    ref, out = Path(a.ref), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    s = json.loads((ref / "summary.json").read_text())
    start = a.start or s["window"][0]
    if pd.Timestamp(start) != pd.Timestamp(s["window"][0]):
        raise SystemExit("the comparison needs the reference's start date (the noise starts there)")
    inp = load_inputs(a.manifest, start, a.end, bbox=s["bbox_5070"], smap=False)
    inp.sites["cell"] = site_cells(inp, inp.sites)
    inp.sites = inp.sites[inp.sites["cell"] >= 0]
    train, hold = set(), set()
    for kind in ("insitu", "well"):
        tr, ho = split_sites(inp.sites.index[inp.sites["kind"] == kind], s["holdout_fraction"],
                             s["seed"])
        train |= tr
        hold |= ho
    cfg, spec = FilterConfig(n_members=s["members"]), PerturbationSpec(seed=s["seed"])
    ol, _, ol_mem = run(inp, cfg, spec, assimilate=False, train=train, rescaled=None)
    ser = pd.read_parquet(ref / "site_series.parquet")
    resc = ser[["site", "kind", "date", "raw", "value", "scale"]]
    resc = resc[(resc["date"] >= pd.Timestamp(start)) & (resc["date"] <= pd.Timestamp(a.end))]
    writer = inp.state_writer(out / "state_daily.zarr")
    da, diags, da_mem = run(inp, cfg, spec, assimilate=True, train=train, rescaled=resc,
                            out_zarr=writer)
    mine = pd.concat([ol_mem.assign(run="ol"), da_mem.assign(run="da")], ignore_index=True)
    mine.to_parquet(out / "site_members.parquet")
    refm = pd.read_parquet(ref / "site_members.parquet")
    m = mine.merge(refm, on=["site", "date", "member", "run"], suffixes=("", "_ref"))
    res = {"ref": str(ref), "window": [start, a.end], "proj_network": pyproj.network.is_network_enabled(),
           "site_members_rows": int(len(mine)), "site_members_matched": int(len(m)),
           "assimilated": int(diags["used"].sum()) if len(diags) else 0}
    for r, g in m.groupby("run"):
        res[f"site_members_{r}"] = compare(g["value"], g["value_ref"])
    import xarray as xr
    A = xr.open_zarr(out / "state_daily.zarr", consolidated=False)
    R = xr.open_zarr(ref / "state_daily.zarr", consolidated=False)
    n = A.sizes["time"]
    if not np.array_equal(A["time"].values, R["time"].values[:n]):
        raise SystemExit("state_daily time axes do not line up")
    for v in ("theta_mean", "theta_sd", "wt_depth_mean", "wt_depth_sd"):
        res[f"state_daily_{v}"] = compare(A[v].values, R[v].isel(time=slice(0, n)).values)
    (out / "repro.json").write_text(json.dumps(res, indent=2))
    print(json.dumps(res, indent=2))
    bad = len(m) != len(mine) or any(v["n_differ"] for k, v in res.items() if isinstance(v, dict))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
