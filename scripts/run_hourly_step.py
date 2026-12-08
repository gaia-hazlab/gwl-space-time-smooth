"""December 2025 soil-state runs at a daily or an hourly step, restarted from a reference run.

    PROJ_NETWORK=ON pixi run python scripts/run_hourly_step.py --step hourly --precip stage4 \\
        --subdaily stage4 --out <dir>

Every run starts from the same state: the reference run's checkpoint at the end of PRISM day
``--init-date`` (default 2025-11-30, i.e. 12:00 UTC on 30 November, the instant before the first
hour of PRISM day 1 December). It uses the reference's members, seed, area and site holdout, and
assimilates the reference's rescaled observations (``site_series.parquet``) of the days after
``--init-date`` up to ``--last-obs-day`` (30 December: the hourly runs end at 12 UTC on 31 December,
before that day's observation time, and every run gets the same observations): the rescaling was
fitted on January-June 2026, outside this window, so nothing here is tuned on the scored data.
[provisional, chosen by the agent: the hourly runs reuse the daily reference's rescaling; refitting
it for the hourly model needs an hourly run outside the scored window.] Observations of the start day are not
assimilated again; the checkpoint has them.

Step and forcing (each run differs from the one above it in one thing, except where noted):

  --step daily  --precip prism            the reference's own forcing, one step per PRISM day
  --step daily  --precip stage4           Stage IV summed over each PRISM day (24 h ending 12Z)
  --step hourly --subdaily flat           1/24 of those daily values every hour
  --step hourly --subdaily stage4-6h      Stage IV, each 6 h block (ending 00/06/12/18Z) flat
  --step hourly --subdaily stage4         Stage IV hours; daily-mean temperature, flat PET (the
                                         default and the main hourly configuration [provisional,
                                         chosen by the agent: the cosine day fits SNOTEL hourly
                                         temperature worse than the flat day])
  --step hourly --subdaily diurnal        + cosine temperature day and daylight PET (two changes)

(``--subdaily`` takes the keys of ``soil_state_clock.SHAPES``; hourly runs always use Stage IV.)
The forcing noise is drawn once per PRISM day in every run (``noise_dt_days`` = 1), so the
runs give each member the same perturbation factors; their differences come from the step and the
forcing. [provisional, chosen by the agent: an hourly AR(1) with the same 3-day memory is the other
option, ``--noise-step hourly``; it gives each member different noise from the daily run.]

A daily-mean observation of Pacific calendar day D is assimilated after the step ending
``--obs-hour-utc`` on D in hourly runs (default 20 = 12:00 PST, the middle of the day the mean
covers) and after PRISM day D (12:00 UTC on D) in daily runs.

Outputs in --out:
  summary.json             config, provenance, run times, checks, held-out scores
  site_steps.parquet       every step, every site: ensemble mean and spread, free run ("ol": no
                           assimilation; it starts from the reference's analysis checkpoint, so it
                           is not the reference's open loop) and analysis ("da")
  site_members.parquet     every member at every site and step (analysis run)
  basin_fluxes.parquet     every step, per gauge basin and member: basin-mean liquid input, runoff,
                           interflow, baseflow, recharge (mm per step) and the unperturbed precip
  forcing_daily.csv        corridor-mean daily precipitation, PRISM and Stage IV, per PRISM day
  state_daily.zarr         analysis ensemble mean and spread at the end of each PRISM day (no
                           hourly fields)
  scores_heldout.csv       held-out sites, free run and analysis

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.run_soil_state_enkf import run, score, site_cells, split_sites  # noqa: E402
from scripts.soil_state_clock import OBS_HOUR_UTC, SHAPES, DailyClock, HourlyClock  # noqa: E402
from scripts.soil_state_inputs import load_inputs  # noqa: E402
from src.data.stage4_regrid import Stage4Hourly  # noqa: E402
from src.models.soil_state_enkf import FilterConfig, PerturbationSpec  # noqa: E402
from src.models.subdaily_forcing import prism_day, prism_day_hours  # noqa: E402

log = logging.getLogger("run_hourly_step")
FLUXES = ("liquid", "runoff", "interflow", "baseflow", "recharge")


def probe_wells(path, inp, n):
    """``n`` wells from the corridor's shallow-well list, one nearest each HAND quantile
    (5%, 15%, ... 95% for n = 10) among those on valid cells: sample points, not observations."""
    from pyproj import Transformer
    w = pd.read_parquet(path)
    x, y = Transformer.from_crs(4326, 5070, always_xy=True).transform(w["lon"].to_numpy(),
                                                                      w["lat"].to_numpy())
    w = w.assign(x=x, y=y)
    cell = site_cells(inp, w)
    w = w[cell.to_numpy() >= 0].assign(cell=cell[cell >= 0].to_numpy())
    w["hand"] = inp.hand.ravel()[w["cell"].to_numpy()]
    w = w.drop_duplicates("cell").sort_values(["hand", "site_no"]).reset_index(drop=True)
    picks = []
    for q in (np.arange(n) + 0.5) / n:
        target = np.quantile(w["hand"], q)
        order = (w["hand"] - target).abs().sort_values(kind="stable").index
        picks.append(next(i for i in order if i not in picks))
    w = w.loc[picks]
    return pd.DataFrame({"kind": "probe", "var": "wt_depth", "x": w["x"].to_numpy(),
                         "y": w["y"].to_numpy(), "hand_m": w["hand"].to_numpy()},
                        index=pd.Index("probe:" + w["site_no"].astype(str), name="site"))


def basin_matrix(path, keep_csv, inp):
    import geopandas as gpd

    from scripts.score_gauge_budget import basin_matrix as bm
    bas = gpd.read_file(path)
    keep = pd.read_csv(keep_csv, dtype={"site_no": str})["site_no"]
    B, cov = bm(bas, inp)
    k = bas["site_no"].isin(set(keep)).to_numpy()
    return bas[k].reset_index(drop=True), B[k], cov[k]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ref", default="data/processed/soil_state_enkf/cal2025_nosmap")
    ap.add_argument("--manifest", default="data/processed/soil_state_inputs.json")
    ap.add_argument("--init-date", default="2025-11-30")
    ap.add_argument("--end-day", default="2025-12-31", help="last PRISM day of the run")
    ap.add_argument("--step", choices=("daily", "hourly"), required=True)
    ap.add_argument("--precip", choices=("prism", "stage4"), default="stage4")
    ap.add_argument("--subdaily", choices=sorted(SHAPES), default="stage4")
    ap.add_argument("--noise-step", choices=("daily", "hourly"), default="daily")
    ap.add_argument("--obs-hour-utc", type=int, default=OBS_HOUR_UTC)
    ap.add_argument("--last-obs-day", default="2025-12-30",
                    help="last observation day assimilated and scored, the same in every run; an "
                         "hourly run that ends at 12 UTC on --end-day cannot use that day's "
                         "observation (20 UTC)")
    ap.add_argument("--stage4-dir", default="data/raw/stage4")
    ap.add_argument("--wells", default="data/processed/well_baseline_corridor/"
                                       "sites_shallow_for_baseline.parquet")
    ap.add_argument("--n-wells", type=int, default=10)
    ap.add_argument("--basins", default="data/processed/gauge_basins_corridor.gpkg")
    ap.add_argument("--no-da", action="store_true")
    ap.add_argument("--seed", type=int, default=None,
                    help="seed of the forcing noise only (default: the reference's). The members' "
                         "parameters and the site holdout keep the reference's seed, so the "
                         "parameters still match the checkpoint states")
    ap.add_argument("--continue-noise", action="store_true",
                    help="advance the forcing noise by the daily draws the reference made before "
                         "the checkpoint, so it continues the reference's noise (needs the "
                         "reference's seed and daily noise)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    import pyproj
    ref, out = Path(a.ref), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    s = json.loads((ref / "summary.json").read_text())
    if a.step == "hourly" and a.precip != "stage4":
        raise SystemExit("hourly runs need hourly precipitation: --precip stage4")

    init = pd.Timestamp(a.init_date)
    end_day = pd.Timestamp(a.end_day)
    start_instant = init + pd.Timedelta(hours=12)                    # end of PRISM day init
    end_instant = end_day + pd.Timedelta(hours=12)
    last_pday = prism_day(end_instant)
    inp = load_inputs(a.manifest, str((init + pd.Timedelta(days=1)).date()), str(last_pday.date()),
                      bbox=s["bbox_5070"], smap=False)
    inp.sites["cell"] = site_cells(inp, inp.sites)
    inp.sites = inp.sites[inp.sites["cell"] >= 0]
    train, hold = set(), set()
    for kind in ("insitu", "well"):
        tr, ho = split_sites(inp.sites.index[inp.sites["kind"] == kind], s["holdout_fraction"],
                             s["seed"])
        train |= tr
        hold |= ho
    probes = probe_wells(a.wells, inp, a.n_wells)
    probes["cell"] = site_cells(inp, probes)
    inp.sites = pd.concat([inp.sites, probes[["kind", "var", "x", "y", "cell"]]])

    ck = np.load(ref / "checkpoints" / f"{init.date()}.npz")
    init_state = {k: ck[k] for k in ("S", "h", "swe")}
    if init_state["S"].shape[0] != s["members"]:
        raise SystemExit("checkpoint members differ from the reference summary")

    t0 = time.time()
    s4, checks = None, {}
    if a.precip == "stage4":
        hours = pd.date_range(start_instant + pd.Timedelta(hours=1),
                              last_pday + pd.Timedelta(hours=12), freq="h")
        s4 = Stage4Hourly(a.stage4_dir, hours, inp.xs, inp.ys, inp.res, inp.valid)
        worst, mean, n = s4.mass_check(inp.xs, inp.ys)
        checks["stage4_remap"] = {"window": list(s4.window), "sub_points_per_side": s4.sub,
                                  "area_rel_err_max": worst, "area_rel_err_mean": mean,
                                  "interior_stage4_cells": n, "missing_values": s4.n_missing}
    days = pd.date_range(init + pd.Timedelta(days=1), end_day, freq="D")
    rows, dmax = [], 0.0
    for d in days:
        p_prism = inp.field("precip_mm", d)
        r = {"day": d.date(), "prism_mm": float(p_prism[inp.valid].mean())}
        if s4 is not None:
            hrs = prism_day_hours(d)
            daily = s4.day_sum(hrs)
            summed = np.sum([s4.hour(t) for t in hrs], axis=0)
            dmax = max(dmax, float(np.abs(summed - daily).max()))
            r["stage4_mm"] = float(daily[inp.valid].mean())
        rows.append(r)
    forcing = pd.DataFrame(rows)
    forcing.to_csv(out / "forcing_daily.csv", index=False, float_format="%.4f")
    if s4 is not None:
        checks["stage4_daily_sum_of_hourly_vs_remapped_daily_sum_max_abs_mm"] = dmax
    log.info("forcing ready (%.0f s): %s", time.time() - t0, checks)

    if a.step == "daily":
        if a.precip == "prism":
            clock = DailyClock(inp, label="daily-prism")
        else:
            clock = DailyClock(inp, precip=lambda d: s4.day_sum(prism_day_hours(d)),
                               label="daily-stage4")
        clock.times = clock.days = days
    else:
        clock = HourlyClock(inp, s4, start_instant, end_instant, shape=a.subdaily,
                            noise_dt_days=1.0 if a.noise_step == "daily" else 1.0 / 24.0,
                            obs_hour_utc=a.obs_hour_utc)
    ser = pd.read_parquet(ref / "site_series.parquet")
    resc = ser[["site", "kind", "date", "raw", "value", "scale"]]
    resc = resc[(resc["date"] > init) & (resc["date"] <= pd.Timestamp(a.last_obs_day))]
    resc = resc.reset_index(drop=True)
    at = clock.obs_times(resc["date"])
    resc = resc[np.asarray((at > clock.times[0] - pd.Timedelta(seconds=1)) &
                           (at <= clock.times[-1]))].reset_index(drop=True)

    bas, B, cov = basin_matrix(a.basins, ref / "gauge_budget" / "basins.csv", inp)
    cols = np.unique(B.indices)            # valid cells inside some basin: the only ones B reads
    Bc = B[:, cols].tocsr()
    flux_rows = []

    # the unperturbed precipitation of each step, for the basin table
    forcing_fn = clock.forcing
    last = {}

    def forcing_keep(k):
        last["p"], tm, pet = forcing_fn(k)
        return last["p"], tm, pet
    clock.forcing = forcing_keep

    def on_step(run_label):
        def hook(k, t, f):
            n = cfg.n_members
            rec = {"time": np.repeat(t, B.shape[0] * n),
                   "site_no": np.tile(bas["site_no"].to_numpy(), n),
                   "member": np.repeat(np.arange(n, dtype="int16"), B.shape[0])}
            for name in FLUXES:
                v = f.fluxes[name].reshape(n, -1)[:, cols].astype("float64")
                rec[name] = np.asarray(Bc @ v.T).T.ravel()                # (members, basins)
            rec["precip_in"] = np.tile(np.asarray(Bc @ last["p"].ravel()[cols]), n)
            flux_rows.append(pd.DataFrame(rec).assign(run=run_label))
        return hook

    # --seed changes the forcing noise only: the members' parameters were drawn from the
    # reference's seed, and the checkpoint states have spent the reference's year settling to them
    seed = s["seed"] if a.seed is None else a.seed
    cfg, spec = FilterConfig(n_members=s["members"]), PerturbationSpec(seed=s["seed"])
    noise_seed = None if seed == s["seed"] else seed
    noise_skip = 0
    if a.continue_noise:
        if noise_seed is not None or clock.noise_dt_days != 1.0:
            raise SystemExit("--continue-noise needs the reference's seed and daily noise")
        # one draw per PRISM day of the reference's pass, from its first day to the checkpoint
        noise_skip = int((init - pd.Timestamp(s["window"][0])).days) + 1
    timings = {}

    def go(assimilate, label, writer=None):
        t1 = time.time()
        res = run(inp, cfg, spec, assimilate=assimilate, train=train,
                  rescaled=resc if assimilate else None, out_zarr=writer, clock=clock,
                  init_state=init_state, keep_fluxes=FLUXES, on_step=on_step(label),
                  noise_skip=noise_skip, noise_seed=noise_seed)
        timings[label] = time.time() - t1
        log.info("%s done in %.0f s", label, timings[label])
        return res

    ol, _, ol_mem = go(False, "ol")
    if a.no_da:
        da, diags, da_mem = ol.iloc[:0], pd.DataFrame(), ol_mem.iloc[:0]
    else:
        writer = inp.state_writer(out / "state_daily.zarr", days=clock.days)
        da, diags, da_mem = go(True, "da", writer)

    steps = ol.rename(columns={"date": "time", "model": "ol", "spread": "ol_spread"})
    if len(da):
        steps = steps.merge(da.rename(columns={"date": "time", "model": "da", "spread": "da_spread"}),
                            on=["site", "time"], how="left")
    steps.to_parquet(out / "site_steps.parquet", index=False)
    if len(da_mem):
        da_mem.rename(columns={"date": "time"}).to_parquet(out / "site_members.parquet", index=False)
    pd.concat(flux_rows, ignore_index=True).to_parquet(out / "basin_fluxes.parquet", index=False)
    if len(diags):
        diags.to_parquet(out / "assimilation_diagnostics.parquet", index=False)

    # held-out scores, on each observation's own day: the state at the step the observation is
    # assigned to (hourly: obs_hour_utc on D; daily: end of PRISM day D). Hourly runs also get the
    # Pacific-calendar-day mean of the model (steps ending 09 UTC on D to 08 UTC on D+1).
    sc = {}
    if len(da):
        def at_obs(df):
            """Rows at the step each observation is assigned to, relabelled with its date."""
            if a.step == "daily":
                return df
            t = pd.to_datetime(df["date"])
            sel = (t.dt.hour == a.obs_hour_utc).to_numpy()
            return df[sel].assign(date=(t[sel] - pd.Timedelta(hours=a.obs_hour_utc)).to_numpy())
        o1, d1 = at_obs(ol), at_obs(da)
        sc["at_obs_step"] = score(resc, o1, d1, hold)
        if a.step == "hourly":
            def cal_mean(df):
                d = df.copy()
                d["date"] = (pd.to_datetime(d["date"]) - pd.Timedelta(hours=9)).dt.floor("D")
                g = d.groupby(["site", "date"]).agg(model=("model", "mean"), n=("model", "size"))
                return g[g["n"] == 24].reset_index()
            sc["pacific_day_mean"] = score(resc, cal_mean(ol), cal_mean(da), hold)
        pd.concat([v.assign(model_value=k) for k, v in sc.items()], ignore_index=True) \
            .to_csv(out / "scores_heldout.csv", index=False)

    summary = {
        "label": clock.label, "step": a.step, "dt_days": clock.dt_days,
        "noise_dt_days": clock.noise_dt_days, "precip": a.precip,
        "subdaily": a.subdaily if a.step == "hourly" else None,
        "obs_hour_utc": a.obs_hour_utc if a.step == "hourly" else 12,
        "last_obs_day": a.last_obs_day,
        "start_instant_utc": str(start_instant), "end_instant_utc": str(end_instant),
        "n_steps": len(clock), "init_checkpoint": str(ref / "checkpoints" / f"{init.date()}.npz"),
        "ref_run": str(ref), "bbox_5070": s["bbox_5070"], "members": s["members"],
        "seed": s["seed"], "noise_seed": seed, "noise_skip_draws": noise_skip,
        "holdout_fraction": s["holdout_fraction"],
        "train_sites": sorted(train), "heldout_sites": sorted(hold),
        "probe_wells": probes.reset_index()[["site", "x", "y", "hand_m"]].to_dict("records"),
        "obs_assignment": (f"daily-mean observation of Pacific day D -> step ending "
                           f"{a.obs_hour_utc:02d}:00 UTC on D" if a.step == "hourly" else
                           "observation of day D -> end of PRISM day D (12:00 UTC on D)"),
        "obs_assimilated": int(diags["used"].sum()) if len(diags) else 0,
        "obs_offered": int(resc["site"].isin(train).sum()),      # training rows in the window
        "obs_rows_in_window": int(len(resc)),                    # training and held-out rows
        "filter": asdict(cfg), "perturbations": asdict(spec),
        "run_seconds": timings, "threads": {k: os.environ.get(k) for k in
                                            ("SOIL_STATE_THREADS", "OMP_NUM_THREADS",
                                             "OPENBLAS_NUM_THREADS")},
        "proj_network": pyproj.network.is_network_enabled(),
        "checks": checks,
        "forcing_corridor_mean_mm": {k: float(forcing[k].sum()) for k in forcing.columns
                                     if k.endswith("_mm")},
        "gauge_basins": bas.drop(columns="geometry").assign(coverage=cov).to_dict("records"),
        "heldout_scores": {k: v.to_dict("records") for k, v in sc.items()},
        "note": "Produced with AI assistance (Claude Code).",
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
    log.info("wrote %s", out)


if __name__ == "__main__":
    main()
