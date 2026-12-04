"""Compare the model's starting water table with corridor well levels (USGS field visits, 1980-2025).

The soil-state runs start the water table from a terrain rule (TOPMODEL spread around a 5 m mean,
``scripts/soil_state_inputs.py``) because no baseline map was built. This script asks how far that
starting depth is from measured depth to water, and where.

Wells: ``data/processed/nwis_dtw_corridor_1980-01-01_2026-06-30_bbox_fv.parquet`` (field visits,
QC ok, inside the model grid). Each well gives one value: the median of its readings. Most wells
have a single static level taken when the well was drilled.

What a well level is, and is not, evidence for:
  * A static level in a deep or confined well is a potentiometric head, not the water table. Only
    wells whose screen is near the water table observe it. Without screen depths, the split used
    here is by total well depth: "shallow" (<= --shallow-m, default 30 m) is the closest proxy
    for a water-table well. That proxy is a stated assumption, not a classification.
  * Drilling-time levels are biased toward the dry season and toward recently disturbed wells.
  * The 90 m cell depth is a mean over the cell; a well sees one point.

    pixi run python scripts/well_baseline_corridor.py
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from scripts.soil_state_inputs import load_inputs  # noqa: E402
from run_near_surface_mechanics import static_inputs  # noqa: E402

log = logging.getLogger("well_baseline_corridor")
LIT = {0: "unconsolidated", 1: "fractured bedrock", 2: "young volcanic", 3: "class 3"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--wells", default="data/processed/nwis_dtw_corridor_1980-01-01_2026-06-30_bbox_fv.parquet")
    ap.add_argument("--manifest", default="data/processed/soil_state_inputs.json")
    ap.add_argument("--state", default="data/processed/soil_state_enkf/cal2025_nosmap/state_daily.zarr")
    ap.add_argument("--shallow-m", type=float, default=30.0)
    ap.add_argument("--out", default="data/processed/well_baseline_corridor")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    out = ROOT / a.out
    out.mkdir(parents=True, exist_ok=True)

    w = pd.read_parquet(ROOT / a.wells)
    w = w[w.qc_ok & w.in_grid & w.dtw_m.notna()]
    w["month"] = pd.to_datetime(w.date_pst).dt.month
    g = w.groupby("site_no").agg(
        x=("x_5070", "first"), y=("y_5070", "first"), name=("site_name", "first"),
        n=("dtw_m", "size"), dtw_med=("dtw_m", "median"), dtw_min=("dtw_m", "min"),
        dtw_max=("dtw_m", "max"), well_depth=("well_depth_m", "first"),
        first=("date_pst", "min"), last=("date_pst", "max"), month=("month", "median"),
        alt=("land_surface_alt_m", "first"))

    inp = load_inputs(a.manifest, "2025-01-01", "2025-01-02", smap=False)
    ny, nx = inp.valid.shape
    col = np.round((g.x - inp.x0) / inp.res).astype(int)
    row = np.round((inp.y0 - g.y) / inp.res).astype(int)
    ok = (col >= 0) & (col < nx) & (row >= 0) & (row < ny)
    g = g[ok].copy()
    g["valid"] = inp.valid[row[ok].to_numpy(), col[ok].to_numpy()]
    g = g[g.valid].copy()
    r_, c_ = (np.round((inp.y0 - g.y) / inp.res).astype(int).to_numpy(),
              np.round((g.x - inp.x0) / inp.res).astype(int).to_numpy())
    g["wt0_model"] = inp.wt0[r_, c_]
    g["hand"] = inp.hand[r_, c_]
    lit, *_ = static_inputs(a.manifest, inp.xs, inp.ys)
    g["lith"] = pd.Series(lit[r_, c_]).map(LIT).fillna("unmapped").to_numpy()

    try:
        import xarray as xr
        st = xr.open_zarr(ROOT / a.state, consolidated=False)["wt_depth_mean"]
        clim = st.sel(time=slice("2025-01-01", "2025-12-31")).mean("time")
        pick = clim.sel(x=xr.DataArray(g.x.to_numpy(), dims="w"),
                        y=xr.DataArray(g.y.to_numpy(), dims="w"), method="nearest").values
        inside = ((g.x >= float(st.x.min()) - 45) & (g.x <= float(st.x.max()) + 45) &
                  (g.y >= float(st.y.min()) - 45) & (g.y <= float(st.y.max()) + 45)).to_numpy()
        g["wt_model_2025_mean"] = np.where(inside, pick, np.nan)
    except Exception as exc:                       # the state store is optional
        log.warning("no state store: %s", exc)

    g["shallow"] = g.well_depth <= a.shallow_m
    g["err_wt0"] = g.wt0_model - g.dtw_med          # >0: model table too deep
    g.reset_index().to_parquet(out / "wells.parquet", index=False)
    # the water-table wells in the schema src.models.baseline_wt_domain reads (--wells)
    from pyproj import Transformer
    lon, lat = Transformer.from_crs("EPSG:5070", "EPSG:4326", always_xy=True).transform(
        g.x.to_numpy(), g.y.to_numpy())
    (g.assign(lon=lon, lat=lat, median_dtw_m=g.dtw_med)[g.shallow.to_numpy()]
      .reset_index()[["site_no", "lon", "lat", "median_dtw_m", "n", "well_depth", "first", "last"]]
      .to_parquet(out / "sites_shallow_for_baseline.parquet", index=False))

    def stats(d):
        e = d.err_wt0
        return pd.Series(dict(wells=len(d), dtw_obs_median=d.dtw_med.median(),
                              wt0_model_median=d.wt0_model.median(), bias_median=e.median(),
                              mae=e.abs().median(), p10=e.quantile(.1), p90=e.quantile(.9),
                              spearman=d[["wt0_model", "dtw_med"]].corr("spearman").iloc[0, 1]))

    sh = g[g.shallow]
    by_lith = sh.groupby("lith").apply(stats)
    hb = pd.cut(sh.hand, [-1, 5, 15, 40, 100, 1e4], labels=["0-5", "5-15", "15-40", "40-100", ">100"])
    by_hand = sh.groupby(hb, observed=True).apply(stats)
    summary = dict(
        wells_all=int(len(g)), wells_shallow=int(len(sh)), shallow_m=a.shallow_m,
        readings=int(w.site_no.isin(g.index).sum()),
        single_reading_frac=float((g.n == 1).mean()),
        all_shallow=stats(sh).to_dict(),
        shallow_vs_2025_model_mean=(dict(
            wells=int(sh.wt_model_2025_mean.notna().sum()),
            bias_median=float((sh.wt_model_2025_mean - sh.dtw_med).median()),
            mae=float((sh.wt_model_2025_mean - sh.dtw_med).abs().median()),
            spearman=float(sh[["wt_model_2025_mean", "dtw_med"]].corr("spearman").iloc[0, 1])))
            if "wt_model_2025_mean" in sh else None,
        dtw_obs_vs_hand_spearman=float(sh[["hand", "dtw_med"]].corr("spearman").iloc[0, 1]),
        wt0_model_vs_hand_spearman=float(sh[["hand", "wt0_model"]].corr("spearman").iloc[0, 1]), all_deep=stats(g[~g.shallow & g.well_depth.notna()]).to_dict(),
        wt0_source=getattr(inp, "prov", {}).get("wt0") if hasattr(inp, "prov") else None,
        note="median per well; shallow = total well depth <= shallow_m (proxy for a water-table "
             "well). Produced with AI assistance (Claude Code).")
    by_lith.to_csv(out / "shallow_by_lithology.csv", float_format="%.3g")
    by_hand.to_csv(out / "shallow_by_hand.csv", float_format="%.3g")
    (out / "summary.json").write_text(json.dumps(summary, indent=2, default=float))
    with pd.option_context("display.width", 200):
        print(json.dumps(summary, indent=1, default=float))
        print(by_lith.round(2)); print(by_hand.round(2))


if __name__ == "__main__":
    main()
