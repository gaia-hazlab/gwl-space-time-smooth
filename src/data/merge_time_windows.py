"""Join staged time windows of one product into a single file covering the union of the windows.

The soil-state loader (``scripts/soil_state_inputs.py``) selects days by date from ONE store per
product, so a backfill (e.g. 2025-01-01..2025-08-31 in front of 2025-09-01..2026-06-30) is fetched as
its own window and joined here. Fails loudly instead of guessing:

  - Zarr: every input must have the same variables, the same non-time coordinates (exactly) and
    no overlapping days; the joined time axis must be strictly increasing.
  - Parquet: same columns; exact duplicate rows across windows are refused unless --dedupe-on is
    given, in which case rows sharing those key columns keep the LATER window's value and the
    number replaced is logged.

    pixi run python -m src.data.merge_time_windows zarr \
        data/processed/prism_daily_2025-01_2025-08.zarr data/processed/prism_daily_2025-09_2026-06.zarr \
        --out data/processed/prism_daily_2025-01_2026-06.zarr
    pixi run python -m src.data.merge_time_windows parquet A.parquet B.parquet --out C.parquet \
        --dedupe-on monitoring_location_id datetime parameter_code obs_type
"""

from __future__ import annotations

import argparse
import logging
import os
import shutil
from pathlib import Path

import numpy as np
import pandas as pd

logger = logging.getLogger("merge_time_windows")


def merge_zarr(inputs, out, time="time"):
    import xarray as xr

    dss = [xr.open_zarr(p, consolidated=None) for p in inputs]
    ref = dss[0]
    for p, ds in zip(inputs[1:], dss[1:]):
        if set(ds.data_vars) != set(ref.data_vars):
            raise ValueError(f"{p}: variables differ: {sorted(set(ds.data_vars) ^ set(ref.data_vars))}")
        for c in ref.coords:
            if c == time:
                continue
            if c not in ds.coords or not np.array_equal(ds[c].values, ref[c].values):
                raise ValueError(f"{p}: coordinate '{c}' differs from {inputs[0]}")
        for v in ref.data_vars:                       # static (no time dim) fields must agree too
            if time not in ref[v].dims and not np.array_equal(ds[v].values, ref[v].values, equal_nan=True):
                raise ValueError(f"{p}: static variable '{v}' differs from {inputs[0]}")
    dss = sorted(dss, key=lambda d: d[time].values[0])
    t = np.concatenate([d[time].values for d in dss])
    if not (np.diff(t.astype("datetime64[ns]")).astype("int64") > 0).all():
        raise ValueError("time axes overlap or are not increasing after sorting")
    timed = [v for v in ref.data_vars if time in ref[v].dims]
    static = [v for v in ref.data_vars if time not in ref[v].dims]
    merged = xr.concat([d[timed] for d in dss], dim=time)
    for v in static:
        merged[v] = dss[0][v]
    merged.attrs = dict(dss[-1].attrs)
    merged.attrs["merged_from"] = ", ".join(str(p) for p in inputs)
    for v in merged.data_vars:
        merged[v].encoding = {}
    merged = merged.chunk({time: -1} | {d: -1 for d in merged.dims if d != time})
    tmp = Path(str(out) + ".tmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    merged.to_zarr(tmp, mode="w", consolidated=True)
    if Path(out).exists():
        shutil.rmtree(out)
    os.replace(tmp, out)
    gaps = len(pd.date_range(t[0], t[-1], freq="D")) - len(t)
    logger.info("wrote %s: %d days %s..%s (%d calendar days missing)", out, len(t),
                pd.Timestamp(t[0]).date(), pd.Timestamp(t[-1]).date(), gaps)


def merge_parquet(inputs, out, dedupe_on=None):
    dfs = [pd.read_parquet(p).assign(_win=i) for i, p in enumerate(inputs)]
    cols = [c for c in dfs[0].columns]
    for p, d in zip(inputs[1:], dfs[1:]):
        if list(d.columns) != cols:
            raise ValueError(f"{p}: columns differ from {inputs[0]}")
    df = pd.concat(dfs, ignore_index=True)
    if dedupe_on:
        n0 = len(df)
        df = df.sort_values("_win", kind="stable").drop_duplicates(subset=list(dedupe_on),
                                                                    keep="last")
        n = n0 - len(df)                     # each dropped row was replaced by a later window
        logger.info("dedupe on %s: %d rows from earlier windows replaced", dedupe_on, n)
    elif df.drop(columns="_win").duplicated().any():
        raise ValueError("identical rows in more than one window; pass --dedupe-on")
    df = df.drop(columns="_win").reset_index(drop=True)
    tmp = Path(str(out) + ".tmp")
    df.to_parquet(tmp, index=False)
    os.replace(tmp, out)
    logger.info("wrote %s: %d rows from %s", out, len(df), [str(p) for p in inputs])


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("kind", choices=["zarr", "parquet"])
    ap.add_argument("inputs", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--dedupe-on", nargs="+", default=None)
    a = ap.parse_args()
    if a.out in a.inputs:
        raise SystemExit("--out must differ from the inputs")
    if a.kind == "zarr":
        merge_zarr(a.inputs, a.out)
    else:
        merge_parquet(a.inputs, a.out, a.dedupe_on)


if __name__ == "__main__":
    main()
