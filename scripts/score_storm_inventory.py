"""Score storm runs against WA DNR landslide reports (December 2025).

For each run (data/processed/storm_fs/<tag>/hourly.zarr): take the reports inside the run's box
that belong to the December 2025 storm (event date 5-31 December 2025, or an imagery source
naming the December 2025 storm), find their 90 m cells, and ask whether the model ranks those
cells as less stable than the rest of the box. The score is the AUC: the probability that a
report cell has a lower storm-minimum FS than a random cell of the box (0.5 = no skill). Report
locations are road mileposts or image picks, good to a cell or two, so each report also takes
the lowest value within one cell (a 3 x 3 window); both are given. Baselines on the same cells:
slope alone, and contributing area. A 95% interval comes from resampling the reports.

    PYTHONPATH=. python scripts/score_storm_inventory.py green_lateral_rock1e-07 green_1d_rock1e-07

Produced with AI assistance (Claude Code)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

INV = "data/raw/wadnr_landslides/recent_landslides_wy2025-2026.geojson"
STORM = slice("2025-12-07T12", "2025-12-16T00")


def storm_reports():
    import geopandas as gpd
    g = gpd.read_file(INV).to_crs(5070)
    d = pd.to_datetime(g.DATE_SHOWN, unit="ms", utc=True).dt.tz_convert("US/Pacific")
    src = g.INFO_SOURCE.fillna("")
    keep = ((d >= "2025-12-05") & (d < "2026-01-01")) | src.str.contains("December 2025 storm")
    g = g[keep]
    return pd.DataFrame(dict(x=g.geometry.x.values, y=g.geometry.y.values,
                             date=d[keep].dt.date.astype(str).values, source=src[keep].values))


def auc(pos, allv):
    """P(value at a report < value at a random cell), ties counted half. Lower = less stable."""
    allv = np.sort(allv)
    lo = np.searchsorted(allv, pos, "left")
    hi = np.searchsorted(allv, pos, "right")
    return float(np.mean((allv.size - hi + 0.5 * (hi - lo)) / allv.size))


def window_min(img, iy, ix):
    out = np.full(iy.size, np.inf)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            yy = np.clip(iy + dy, 0, img.shape[0] - 1)
            xx = np.clip(ix + dx, 0, img.shape[1] - 1)
            out = np.fmin(out, img[yy, xx])
    return out


def score(tag, rep, rng):
    ds = xr.open_zarr(Path("data/processed/storm_fs") / tag / "hourly.zarr")
    x, y = ds.x.values, ds.y.values
    x0, y1 = x.min() - 45, y.max() + 45
    ix = np.floor((x - x0) / 90).astype(int)
    iy = np.floor((y1 - y) / 90).astype(int)
    shape = (iy.max() + 1, ix.max() + 1)
    inside = (rep.x >= x0) & (rep.x < x0 + 90 * shape[1]) & (rep.y <= y1) & (rep.y > y1 - 90 * shape[0])
    r = rep[inside]
    rx = np.floor((r.x.values - x0) / 90).astype(int)
    ry = np.floor((y1 - r.y.values) / 90).astype(int)
    fields = {}
    if "fs_min_set" in ds:                 # one storm-minimum field per strength set
        steep = ds.slope.values >= 25
        out_sets = {}
        for st in ds.strength.values:
            f = ds.fs_min_set.sel(strength=st)
            pre = f.sel(time=slice(None, "2025-12-07T12")).min("time").values
            fm = f.sel(time=STORM).min("time").values
            fields[f"storm_min_fs[{st}]"] = fm
            out_sets[str(st)] = dict(below1_prestorm=round(float((pre[steep] < 1).mean()), 4),
                                     below1_storm=round(float((fm[steep] < 1).mean()), 4),
                                     new_below1_storm=round(float(((fm < 1) & (pre >= 1))[steep]
                                                                 .mean()), 4))
    fields.update({
        "storm_min_fs": ds.fs_min.sel(time=STORM).min("time").values,
        "fs_drop": (ds.fs_min.sel(time=STORM).min("time") - ds.fs_min.sel(time="2025-12-07T12")).values,
        "neg_slope": -ds.slope.values,
        "neg_contrib_area": -ds.contrib_area.values,
    })
    out = dict(reports_in_box=int(inside.sum()), cells=int(x.size),
               report_dates=r.date.value_counts().sort_index().to_dict())
    if "fs_min_set" in ds:
        out["strength_sets"] = out_sets
    for name, v in fields.items():
        v = np.where(np.isfinite(v), v, np.nan)
        img = np.full(shape, np.nan)
        img[iy, ix] = v
        for how, pv in (("cell", img[ry, rx]), ("3x3_min", window_min(img, ry, rx))):
            ok = np.isfinite(pv)
            allv = v[np.isfinite(v)]
            if how == "3x3_min":                       # compare like with like
                allv = window_min(img, iy, ix)
                allv = allv[np.isfinite(allv)]
            a = auc(pv[ok], allv)
            boot = [auc(rng.choice(pv[ok], ok.sum()), allv) for _ in range(2000)]
            out[f"{name}_{how}"] = dict(auc=round(a, 3), ci95=[round(float(q), 3) for q in
                                                               np.quantile(boot, [0.025, 0.975])],
                                        n=int(ok.sum()))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tags", nargs="+")
    ap.add_argument("--out", default="latest", help="suffix of the output json")
    a = ap.parse_args()
    rep = storm_reports()
    rng = np.random.default_rng(0)
    res = {t: score(t, rep, rng) for t in a.tags}
    out = Path("data/processed/storm_fs/compare")
    out.mkdir(parents=True, exist_ok=True)
    (out / f"inventory_scores_{a.out}.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
