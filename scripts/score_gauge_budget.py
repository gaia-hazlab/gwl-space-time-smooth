"""Score the column water budget against river discharge at the corridor gauges (open loop, 2025).

The filter stores theta and water-table depth but not the fluxes that leave the columns. This script
reruns the open-loop ensemble of a filter run (same members, seed and parameter perturbations) and
keeps, per gauge basin and per day, the basin mean of every member's

    liquid (rain + melt reaching the soil), runoff, interflow, baseflow, recharge, aet   [mm/day]

It then compares them with the gauge, both in mm/day over the gauge's own NLDI drainage basin:

    model streamflow  = runoff + interflow + baseflow       (no channel routing: same-day)
    model baseflow    = the water-table reservoir's outflow (the "baseflow" flux)

and, to compare like with like, it also runs the same Lyne-Hollick filter used on the gauge over the
model streamflow.

What this is: a check of the water partition and the drainage sink at the basin scale, before
discharge is used as an observation. What it is not: a test of the water table itself, and not a
hydrograph test at storm scale (daily step, no routing, no glacier store).

Gauges: the Puyallup network of the sed2hydro project (gaia-hazlab/seis-hydro-2-sed,
config/transect_puyallup.yaml), plus Newaukum Creek, Clarks Creek and White River gauges. A gauge
is kept when at least ``--min-coverage`` of its basin lies on valid model cells.

    pixi run python scripts/score_gauge_budget.py --run data/processed/soil_state_enkf/cal2025_nosmap
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import requests
import scipy.sparse as sp
from rasterio import features
from rasterio.transform import from_origin

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.data.fetch_usgs_discharge import baseflow_separation, fetch_discharge_mm_day  # noqa: E402
from src.models.soil_state_enkf import FilterConfig, PerturbationSpec, SoilStateEnKF  # noqa: E402
from scripts.soil_state_inputs import load_inputs  # noqa: E402
from scripts.run_soil_state_enkf import make_constants  # noqa: E402

log = logging.getLogger("score_gauge_budget")

# glacier-fed: summer melt from ice the model does not carry; regulated: a dam or diversion upstream
GAUGES = {
    "12092000": ("Puyallup R nr Electron", "glacier"),
    "12094000": ("Carbon R nr Fairfax", "glacier"),
    "12093500": ("Puyallup R nr Orting", "glacier"),
    "12095000": ("South Prairie Cr at South Prairie", ""),
    "12096500": ("Puyallup R at Alderton", "glacier"),
    "12097850": ("White R bl Clearwater R nr Buckley", "glacier"),
    "12098500": ("White R nr Buckley", "glacier; regulated (Mud Mountain Dam, Buckley diversion)"),
    "12100490": ("White R at R Street nr Auburn", "glacier; regulated"),
    "12101500": ("Puyallup R at Puyallup", "glacier; regulated (White R)"),
    "12108500": ("Newaukum Cr nr Black Diamond", ""),
    "12102078": ("Clarks Cr at Stewart Ave", ""),
    "12082500": ("Nisqually R nr National", "glacier"),
}
NLDI_BASIN = "https://api.water.usgs.gov/nldi/linked-data/nwissite/USGS-{gage}/basin"
FLUXES = ("liquid", "runoff", "interflow", "baseflow", "recharge", "aet", "cap_rise", "exfiltration")


def basins(path):
    if path.exists():
        return gpd.read_file(path)
    rows = []
    for g, (name, note) in GAUGES.items():
        r = requests.get(NLDI_BASIN.format(gage=g), timeout=120)
        if r.status_code != 200:
            log.warning("%s: NLDI %s; skipped", g, r.status_code)
            continue
        b = gpd.GeoDataFrame.from_features(r.json()["features"], crs="EPSG:4326")
        rows.append(b.assign(site_no=g, name=name, note=note)[["site_no", "name", "note", "geometry"]])
        time.sleep(2)
    out = gpd.GeoDataFrame(pd.concat(rows, ignore_index=True), crs="EPSG:4326").to_crs("EPSG:5070")
    out["area_km2"] = out.area / 1e6
    out.to_file(path, driver="GPKG")
    return out


def basin_matrix(bas, inp):
    """Row-normalised (n_basins, n_cells) averaging matrix over valid cells, and coverage."""
    ny, nx = inp.valid.shape
    tr = from_origin(inp.x0 - inp.res / 2, inp.y0 + inp.res / 2, inp.res, inp.res)
    rows, cov = [], []
    for geom, area in zip(bas.geometry, bas.area_km2):
        m = features.rasterize([(geom, 1)], out_shape=(ny, nx), transform=tr, fill=0).astype(bool)
        inside = m & inp.valid
        cov.append(inside.sum() * inp.res ** 2 / 1e6 / area)
        idx = np.flatnonzero(inside)
        rows.append(sp.csr_matrix((np.full(idx.size, 1.0 / max(idx.size, 1)),
                                   (np.zeros(idx.size, int), idx)), shape=(1, ny * nx)))
    return sp.vstack(rows).tocsr(), np.array(cov)


def discharge(gages, start, end, path):
    if path.exists():
        return pd.read_parquet(path)
    parts_raw = []
    for g in gages:                                # one gauge at a time, retried slowly
        for attempt in range(6):
            try:
                parts_raw.append(fetch_discharge_mm_day(gages=[g], start=start, end=end))
                break
            except Exception as exc:
                log.warning("%s: %s; retry %d in 120 s", g, exc, attempt + 1)
                time.sleep(120)
        time.sleep(5)
    df = pd.concat(parts_raw, ignore_index=True)
    parts = []
    for g, sub in df.groupby("site_no"):
        sub = sub.sort_values("date").set_index("date")
        sub = sub.reindex(pd.date_range(sub.index.min(), sub.index.max(), freq="D"))
        sub.index.name = "date"
        sub["site_no"] = g
        sub["area_km2"] = sub["area_km2"].ffill().bfill()
        q = sub["q_mm_day"].interpolate(limit=3, limit_area="inside")
        sub["baseflow_mm_day"] = sub["quickflow_mm_day"] = np.nan
        seg = q.isna().cumsum()                       # filter each unbroken stretch separately
        for _, s in q[q.notna()].groupby(seg[q.notna()]):
            if len(s) < 30:
                continue
            bf, qf = baseflow_separation(s.to_numpy())
            sub.loc[s.index, "baseflow_mm_day"], sub.loc[s.index, "quickflow_mm_day"] = bf, qf
        sub.loc[sub["baseflow_mm_day"].isna(), "q_mm_day"] = np.nan   # score only where split
        parts.append(sub.reset_index())
    out = pd.concat(parts, ignore_index=True)
    out["name"] = out["site_no"].map(lambda g: GAUGES.get(g, (g,))[0])
    out.to_parquet(path, index=False)
    return out


def open_loop_fluxes(inp, members, seed, B, wt_cfg=None, gw_tau_log_sigma=0.0):
    """``wt_cfg`` is the run's ``water_table`` entry in summary.json (drainage law, tau); None
    reproduces the runs made before it existed."""
    c = make_constants(inp, wt_cfg)
    cfg = FilterConfig(n_members=members)
    f = SoilStateEnKF(c, inp.valid, inp.res, inp.x0, inp.y0, cfg,
                      PerturbationSpec(seed=seed, gw_tau_log_sigma=gw_tau_log_sigma))
    out, t0 = [], time.time()
    for k, day in enumerate(inp.days):
        p, tm, pet = inp.forcing(day)
        f.forecast(p, tm, pet, keep_fluxes=FLUXES)
        rec = {"date": np.repeat(day, B.shape[0] * members),
               "basin": np.tile(np.arange(B.shape[0]), members),
               "member": np.repeat(np.arange(members), B.shape[0])}
        for name in FLUXES:
            a = np.nan_to_num(f.fluxes[name].reshape(members, -1).astype("float64"))
            rec[name] = np.asarray(B @ a.T).T.ravel()                    # (members, basins)
        rec["precip_obs"] = np.tile(np.asarray(B @ np.nan_to_num(p.ravel())), members)
        out.append(pd.DataFrame(rec))
        if k % 30 == 0:
            log.info("OL day %d/%d %s (%.0f s)", k + 1, len(inp.days), day.date(), time.time() - t0)
    return pd.concat(out, ignore_index=True)


def kge(sim, obs):
    r = np.corrcoef(sim, obs)[0, 1]
    return 1 - np.sqrt((r - 1) ** 2 + (sim.std() / obs.std() - 1) ** 2 + (sim.mean() / obs.mean() - 1) ** 2)


def recession_k(q, dates, months=(7, 8, 9)):
    """Median daily recession constant k = Q(t+1)/Q(t) over falling days in the dry months."""
    s = pd.Series(q, index=dates)
    s = s[s.index.month.isin(months)]
    r = (s.shift(-1) / s).dropna()
    r = r[(r < 1.0) & (r > 0.5)]
    return float(r.median()) if len(r) > 10 else np.nan


def score(fl, q, bas, s0, s1):
    m = fl.groupby(["basin", "date"])[list(FLUXES) + ["precip_obs"]].mean().reset_index()
    m["site_no"] = bas["site_no"].to_numpy()[m["basin"]]
    m["q_model"] = m["runoff"] + m["interflow"] + m["baseflow"]
    sd = fl.assign(q=fl.runoff + fl.interflow + fl.baseflow).groupby(["basin", "date"])["q"].std()
    m["q_model_sd"] = sd.to_numpy()
    rows = []
    for g, sub in m.groupby("site_no"):
        sub = sub.sort_values("date").copy()
        bf, _ = baseflow_separation(sub["q_model"].to_numpy())
        sub["q_model_bf_filter"] = bf
        ob = q[q.site_no == g][["date", "q_mm_day", "baseflow_mm_day", "quickflow_mm_day"]]
        j = sub.merge(ob, on="date", how="inner")
        j = j[(j.date >= s0) & (j.date <= s1)].dropna(subset=["q_mm_day"])
        if len(j) < 300:
            log.warning("%s: %d days with discharge; not scored", g, len(j))
            continue
        b = bas.set_index("site_no").loc[g]
        n = len(j) / 365.25
        rows.append(dict(
            site_no=g, name=b["name"], note=b["note"], area_km2=round(b.area_km2, 1),
            coverage=round(b.coverage, 3), days=len(j),
            P_mm_yr=j.precip_obs.sum() / n, liquid_mm_yr=j.liquid.sum() / n,
            Q_obs_mm_yr=j.q_mm_day.sum() / n, Q_model_mm_yr=j.q_model.sum() / n,
            BF_obs_mm_yr=j.baseflow_mm_day.sum() / n, BF_model_mm_yr=j.baseflow.sum() / n,
            BF_model_filter_mm_yr=j.q_model_bf_filter.sum() / n,
            QF_obs_mm_yr=j.quickflow_mm_day.sum() / n,
            QF_model_mm_yr=(j.runoff + j.interflow).sum() / n,
            AET_model_mm_yr=j.aet.sum() / n, recharge_model_mm_yr=j.recharge.sum() / n,
            BFI_obs=j.baseflow_mm_day.sum() / j.q_mm_day.sum(),
            BFI_model=j.baseflow.sum() / j.q_model.sum(),
            BFI_model_filter=j.q_model_bf_filter.sum() / j.q_model.sum(),
            r_daily=np.corrcoef(j.q_model, j.q_mm_day)[0, 1],
            r_log_daily=np.corrcoef(np.log(j.q_model + 0.01), np.log(j.q_mm_day + 0.01))[0, 1],
            KGE_daily=kge(j.q_model.to_numpy(), j.q_mm_day.to_numpy()),
            KGE_baseflow=kge(j.baseflow.to_numpy(), j.baseflow_mm_day.to_numpy()),
            k_rec_obs=recession_k(j.q_mm_day.to_numpy(), j.date),
            k_rec_model=recession_k(j.q_model.to_numpy(), j.date),
            Aug_Sep_Q_obs=j[j.date.dt.month.isin([8, 9])].q_mm_day.mean(),
            Aug_Sep_Q_model=j[j.date.dt.month.isin([8, 9])].q_model.mean(),
            Dec_Q_obs=j[j.date.dt.month == 12].q_mm_day.mean(),
            Dec_Q_model=j[j.date.dt.month == 12].q_model.mean(),
        ))
    return m, pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True, help="filter run directory (its summary.json sets members, seed)")
    ap.add_argument("--manifest", default="data/processed/soil_state_inputs.json")
    ap.add_argument("--start", default="2025-01-01")
    ap.add_argument("--end", default="2026-06-30")
    ap.add_argument("--score-start", default="2025-01-01")
    ap.add_argument("--score-end", default="2025-12-31")
    ap.add_argument("--min-coverage", type=float, default=0.9)
    ap.add_argument("--members", type=int, default=None)
    ap.add_argument("--bbox", type=float, nargs=4, default=[-2000000, 2900000, -1925000, 2985000],
                    metavar=("XMIN", "YMIN", "XMAX", "YMAX"),
                    help="EPSG:5070 box; default the Rainier-Tacoma corridor, as in cal2025_nosmap")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    run = Path(a.run)
    out = run / "gauge_budget"
    out.mkdir(parents=True, exist_ok=True)
    summ = json.loads((run / "summary.json").read_text()) if (run / "summary.json").exists() else {}
    members = a.members or summ.get("members") or summ.get("n_members") or 16
    seed = summ.get("seed", 0)
    # rebuild the run's model: its starting water table and drainage law (summary "water_table")
    wt_cfg = summ.get("water_table") or {}
    wt0_zarr = (wt_cfg.get("wt0_info") or {}).get("path")
    tau_sig = (summ.get("perturbations") or {}).get("gw_tau_log_sigma", 0.0)

    bas = basins(ROOT / "data/processed/gauge_basins_corridor.gpkg")
    inp = load_inputs(a.manifest, a.start, a.end, bbox=a.bbox, smap=False,
                      wt0_zarr=wt0_zarr, wt0_var=(wt_cfg.get("wt0_info") or {}).get("var", "dtw_m"))
    B, cov = basin_matrix(bas, inp)
    bas["coverage"] = cov
    for r in bas.itertuples():
        log.info("%s %-36s %7.0f km2 coverage %.2f", r.site_no, r.name, r.area_km2, r.coverage)
    keep = bas["coverage"].to_numpy() >= a.min_coverage
    dropped = list(bas.site_no[~keep])
    bas, B = bas[keep].reset_index(drop=True), B[keep]
    bas.drop(columns="geometry").to_csv(out / "basins.csv", index=False)

    q = discharge(list(bas.site_no), a.start, a.end,
                  ROOT / f"data/processed/usgs_discharge_daily_corridor_{a.start[:7]}_{a.end[:7]}.parquet")
    fl = open_loop_fluxes(inp, members, seed, B, wt_cfg=wt_cfg, gw_tau_log_sigma=tau_sig)
    fl["site_no"] = bas["site_no"].to_numpy()[fl["basin"]]
    fl.to_parquet(out / "basin_fluxes_members.parquet", index=False)
    m, sc = score(fl, q, bas, pd.Timestamp(a.score_start), pd.Timestamp(a.score_end))
    m.to_parquet(out / "basin_fluxes_mean.parquet", index=False)
    sc.to_csv(out / "scores.csv", index=False, float_format="%.4g")
    (out / "meta.json").write_text(json.dumps(dict(
        run=str(run), bbox=a.bbox, members=members, seed=seed, window=[a.start, a.end],
        water_table=wt_cfg, gw_tau_log_sigma=tau_sig,
        score_window=[a.score_start, a.score_end], min_coverage=a.min_coverage,
        gauges_dropped=dropped,
        note="open loop; model streamflow = runoff + interflow + baseflow, same day, no routing; "
             "no glacier store. Produced with AI assistance (Claude Code)."), indent=2))
    with pd.option_context("display.width", 250, "display.max_columns", 40):
        print(sc.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
