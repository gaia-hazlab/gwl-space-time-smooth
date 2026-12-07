"""Soil-water forecasts driven by ACE2 precipitation, started from the filter's analysis.

    pixi run python scripts/run_ace2_forecast.py <run_dir> [--sources raw down prism] [--lead-days 29]

<run_dir> is a soil-state EnKF run made with --checkpoint-dates (scripts/run_soil_state_enkf.py):
each <run_dir>/checkpoints/YYYY-MM-DD.npz holds the full analysis ensemble at the end of that day.

For every checkpoint date D that is also an ACE2 initialization date, the ensemble is advanced
day by day with no observations, for up to --lead-days days, under three precipitation sources:

  down   ACE2 downscaled to ~4 km (U-Net v4.3 on the Stage IV grid; B. Kerns, UW), daily totals
         ending 12Z, mean of the 3x2 Stage IV cells near Paradise, weighted by overlap
  raw    ACE2 at 1 degree, one cell centred 46.37N 121.50W; 6-hourly mean rates (mm/h) summed to
         24 h totals ending 12Z; first run when a date has several
  prism  PRISM daily at the same Paradise box, the observed control: same spatial assumption,
         observed amounts

Spatial assumption. Both ACE2 products are series at one place (Paradise, 46.81N 121.75W). The
field on the 90 m grid is   P(x, t) = P_source(t) * Pbar(x) / Pbar(Paradise box),
where Pbar is the mean PRISM precipitation of each cell over the run window: the forecast sets
the amount, PRISM climatology sets the pattern (wetter on the mountain, drier toward Tacoma).
Temperature and PET come from PRISM observations on each forecast day, so the experiment isolates
precipitation: it is not a full meteorological forecast.

Timing. ACE2 inits are 00Z on date D. The checkpoint holds the state at the end of the PRISM day
D (24 h ending 12Z on D), so it has seen 12 h of observed weather after the init. Forecast day 1
is the 24 h ending 12Z on D+1, aligned with PRISM day D+1.

The reference is the analysis itself (<run_dir>/state_daily.zarr), the best estimate of what
happened. Writes <run_dir>/forecast/:
  series.csv     per init, source and lead day: corridor mean and Paradise-column mean of theta
                 and water-table depth (ensemble mean and spread), and the precipitation used
  precip.csv     the daily Paradise-box precipitation per init and source
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.plot_soil_state_enkf import open_state  # noqa: E402
from scripts.soil_state_inputs import load_inputs  # noqa: E402
from src.models.soil_state_enkf import FilterConfig, PerturbationSpec, SoilStateEnKF  # noqa: E402
from src.models.water_budget import budget_constants  # noqa: E402

log = logging.getLogger("ace2_forecast")
KOPAH = "https://s3.kopah.uw.edu/gaia/bkerns/public/ace2/paradise/"
PARADISE_BOX = (-121.78, 46.77, -121.72, 46.84)     # lon0, lat0, lon1, lat1 of the downscaled AOI


def ace2_daily(source):
    """{init date: pd.Series of daily mm indexed by the 12Z valid date (normalized)}."""
    out = {}
    if source == "down":
        d = xr.open_zarr(KOPAH + "ace2_downscaled_4km.zarr", zarr_format=3).load()
        w = d["fraction_overlap"]
        # skipna=False: a day with a missing cell inside the box stays NaN and is dropped below,
        # instead of the default NaN-skipping sum turning an all-missing day into 0 mm against the
        # full weight. Cells with zero overlap are set to 0 first, so they cannot void a day.
        p = (d["precip"].where(w > 0, 0.0) * w).sum(("y", "x"), skipna=False) / w.sum()
        for i, init in enumerate(d["init_time"].values):
            v = pd.Series(p.isel(init_time=i).values,
                          index=pd.to_datetime(d["valid_time"].isel(init_time=i).values).normalize())
            out[pd.Timestamp(init).normalize()] = v.dropna()
    elif source == "raw":
        r = xr.open_zarr(KOPAH + "ace2_raw_1deg.zarr", zarr_format=3).load()
        for i, init in enumerate(r["init_time"].values):
            key = pd.Timestamp(init).normalize()
            if key in out:
                continue                                   # several runs on one date: keep the first
            vt = pd.to_datetime(r["valid_time"].isel(init_time=i).values)
            rate = pd.Series(r["precip"].isel(init_time=i).values.ravel(), index=vt).dropna()
            # 6-h interval ending at valid_time; the 24 h ending 12Z on D are 18Z(D-1)..12Z(D)
            day = (rate.index - pd.Timedelta(hours=12) - pd.Timedelta(seconds=1)).normalize() + pd.Timedelta(days=1)
            g = (rate * 6.0).groupby(day)
            tot = g.sum()[g.count() == 4]
            out[key] = tot
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run")
    ap.add_argument("--manifest", default="data/processed/soil_state_inputs.json")
    ap.add_argument("--sources", nargs="+", default=["down", "raw", "prism"])
    ap.add_argument("--lead-days", type=int, default=29)
    ap.add_argument("--inits", nargs="*", default=None)
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    run = Path(a.run)
    summ = json.loads((run / "summary.json").read_text())
    ck = sorted(pd.Timestamp(p.stem) for p in (run / "checkpoints").glob("*.npz"))
    if a.inits:
        ck = [t for t in ck if t in set(pd.to_datetime(a.inits))]
    series = {s: ace2_daily(s) for s in a.sources if s != "prism"}

    start, end = summ["window"]
    wt_cfg = summ.get("water_table") or {}
    if wt_cfg.get("drainage", "hand_anchored") != "hand_anchored":
        # the checkpoints hold S, h and swe only; under the linear law each member also has its
        # own long-term level (gw_h_eq) and tau, which a forecast would have to restore
        raise SystemExit(f"{run}: forecasts from a run with drainage={wt_cfg['drainage']!r} are "
                         "not supported yet (the checkpoints do not carry gw_h_eq or tau)")
    wt0 = wt_cfg.get("wt0_info") or {}
    inp = load_inputs(a.manifest, start, end, bbox=summ["bbox_5070"], smap=False,
                      wt0_zarr=wt0.get("path"), wt0_var=wt0.get("var", "dtw_m"))
    c = budget_constants(inp.theta_wp, inp.theta_fc, inp.theta_sat, inp.wt0, inp.valid.shape,
                         root_depth_m=inp.root_depth_m, dt_days=1.0, hand_m=inp.hand,
                         slope_tan=inp.slope_tan)

    # precipitation pattern and the Paradise box on the grid
    from pyproj import Transformer
    X, Y = np.meshgrid(inp.xs, inp.ys)
    lon, lat = Transformer.from_crs(5070, 4326, always_xy=True).transform(X, Y)
    box = (lon >= PARADISE_BOX[0]) & (lon <= PARADISE_BOX[2]) & (lat >= PARADISE_BOX[1]) & \
          (lat <= PARADISE_BOX[3]) & inp.valid
    if box.sum() == 0:
        raise SystemExit("the Paradise box is outside this run's area")
    # one pass over the days, keeping a running sum, not one full grid per day
    psum, pb = None, []
    for d in inp.days:
        p = inp.forcing(d)[0]
        psum = p.astype("float64") if psum is None else psum + p
        pb.append(float(p[box].mean()))
    pbar = psum / len(inp.days)
    pattern = np.where(inp.valid, pbar / pbar[box].mean(), 0.0)
    prism_box = pd.Series(pb, index=inp.days)
    log.info("Paradise box: %d cells; pattern range on valid cells %.2f-%.2f",
             box.sum(), np.nanmin(pattern[inp.valid]), np.nanmax(pattern[inp.valid]))

    ana = open_state(run / "state_daily.zarr")
    rows, prows = [], []
    for init in ck:
        z = np.load(run / "checkpoints" / f"{init.date()}.npz")
        for src in a.sources:
            if src == "prism":
                p_src = prism_box
            else:
                if init not in series[src]:
                    continue
                p_src = series[src][init]
            days = [init + pd.Timedelta(days=k) for k in range(1, a.lead_days + 1)]
            days = [d for d in days if d in p_src.index and d in set(inp.days)]
            if not days:
                continue
            cfg = FilterConfig(n_members=z["S"].shape[0])
            f = SoilStateEnKF(c, inp.valid, inp.res, inp.x0, inp.y0, cfg,
                              PerturbationSpec(seed=summ["seed"] + 1000))
            f.S, f.h, f.swe = (z[k].astype("float64") for k in ("S", "h", "swe"))
            for lead, d in enumerate(days, 1):
                _, tm, pet = inp.forcing(d)
                pv = float(p_src[d])
                f.forecast(pv * pattern, tm, pet)
                th, wt = f.theta, f.wt_depth
                rec = {"init": init.date(), "source": src, "lead": lead, "date": d.date(), "precip_box_mm": pv}
                for name, m in (("corridor", inp.valid), ("paradise", box)):
                    tm_ = np.nanmean(th[:, m], 1)
                    wm_ = np.nanmean(wt[:, m], 1)
                    rec |= {f"theta_{name}": tm_.mean(), f"theta_{name}_sd": tm_.std(),
                            f"wt_{name}": wm_.mean(), f"wt_{name}_sd": wm_.std()}
                if d in set(pd.to_datetime(ana["time"].values)):
                    A = ana.sel(time=d)
                    for name, m in (("corridor", inp.valid), ("paradise", box)):
                        rec[f"theta_{name}_analysis"] = float(np.nanmean(A["theta_mean"].values[m]))
                        rec[f"wt_{name}_analysis"] = float(np.nanmean(A["wt_depth_mean"].values[m]))
                rows.append(rec)
            prows += [{"init": init.date(), "source": src, "date": d.date(), "precip_box_mm": float(p_src[d])}
                      for d in days]
        log.info("init %s done", init.date())
    out = run / "forecast"
    out.mkdir(exist_ok=True)
    pd.DataFrame(rows).round(5).to_csv(out / "series.csv", index=False)
    pd.DataFrame(prows).round(3).to_csv(out / "precip.csv", index=False)
    (out / "forecast_meta.json").write_text(json.dumps({
        "sources": a.sources, "lead_days": a.lead_days, "inits": [str(t.date()) for t in ck],
        "paradise_box_lonlat": PARADISE_BOX, "paradise_box_cells": int(box.sum()),
        "spatial_assumption": "P(x,t) = P_source(t) * Pbar(x) / Pbar(Paradise box), Pbar = PRISM run mean",
        "temperature_pet": "PRISM observed on each forecast day",
        "ace2": "ACE2 forecasts and U-Net v4.3 downscaling by B. Kerns (UW); " + KOPAH,
    }, indent=2))


if __name__ == "__main__":
    main()
