"""SMAP L3 Enhanced (SPL3SMP_E) daily soil moisture as filter observations on the 90 m grid.

The staged store (src/data/fetch_smap.py --daily) keeps the native 9 km EASE-Grid 2.0 pixels, AM
and PM passes separately, with the retrieval quality flag. Here, per pixel and day:

  * a pass is used only if bit 0 of its retrieval_qual_flag is clear ("recommended quality"),
    unless the manifest entry sets "quality": "all". Over the forested Cascades every retrieval has
    bit 0 set (vegetation water content above the SMAP threshold), so a run there must either use
    flagged retrievals with a larger error (run script --smap-sigma) or go without SMAP;
  * the value is the mean of the usable AM and PM retrievals;
  * the pixel's model equivalent is the mean root-zone theta over the valid 90 m cells whose centres
    fall in it (data/processed/smap_ease9km_pixel_id_90m.tif), so pixels cut by the run's edge or by
    water count only their land cells; pixels with fewer than MIN_CELLS such cells are dropped.

SMAP senses roughly the top 5 cm and the model state is a 1 m bucket; the run script rescales each
pixel's series to the open-loop model before use, which matches level and variance, not dynamics.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

ROOT = Path(__file__).resolve().parents[1]
MIN_CELLS = 2000            # of ~10,000 90 m cells in a 9 km pixel


def load_smap(path, entry, xs, ys, valid, days):
    ds = xr.open_zarr(path, consolidated=True)
    ds = ds.sel(time=ds["time"].isin(days))
    pid_path = ROOT / (entry.get("pixel_id_raster") or "data/processed/smap_ease9km_pixel_id_90m.tif")
    pid = xr.open_dataarray(pid_path, engine="rasterio").squeeze("band", drop=True)
    pid = pid.sel(x=xs, y=ys, method="nearest", tolerance=1.0).values.astype(int)
    pid = np.where(valid, pid, -1)

    flat = pid.ravel()
    order = np.argsort(flat, kind="stable")
    ids, starts, counts = np.unique(flat[order], return_index=True, return_counts=True)
    X, Y = np.meshgrid(xs, ys)
    rows = []
    for k, s0, n in zip(ids, starts, counts):
        if k < 0 or n < MIN_CELLS:
            continue
        cells = order[s0:s0 + n]
        rows.append({"site": f"smap:{k}", "pixel": int(k), "cells": cells,
                     "x": float(X.ravel()[cells].mean()), "y": float(Y.ravel()[cells].mean()),
                     "n_cells": int(n)})
    blocks = pd.DataFrame(rows).set_index("site") if rows else pd.DataFrame(columns=["cells", "x", "y"])
    if blocks.empty:
        return pd.DataFrame(columns=["site", "kind", "date", "value"]), blocks

    ny, nx = ds.sizes["y"], ds.sizes["x"]
    r, c = np.divmod(blocks["pixel"].to_numpy(), nx)
    use_all = entry.get("quality", "recommended") == "all"
    vals = []
    for p in ("am", "pm"):
        th = ds[f"theta_{p}"].values[:, r, c]
        q = ds[f"qual_flag_{p}"].values[:, r, c]
        ok = np.isfinite(th) & (use_all | (np.isfinite(q) & ((np.nan_to_num(q).astype(int) & 1) == 0)))
        vals.append(np.where(ok, th, np.nan))
    import warnings
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)      # all-NaN days are expected
        v = np.nanmean(np.stack(vals), axis=0)              # (time, pixel)
    t = pd.to_datetime(ds["time"].values)
    obs = pd.DataFrame(v, index=t, columns=blocks.index).stack().rename("value").reset_index()
    obs.columns = ["date", "site", "value"]
    obs = obs[np.isfinite(obs["value"])]
    obs["kind"] = "smap"
    return obs[["site", "kind", "date", "value"]], blocks[["cells", "x", "y", "n_cells"]]
