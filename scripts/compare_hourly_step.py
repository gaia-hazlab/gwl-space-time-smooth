"""Compare the December 2025 daily and hourly soil-state runs of ``scripts/run_hourly_step.py``.

    pixi run python scripts/compare_hourly_step.py --runs <dir>/daily-prism <dir>/daily-stage4 \\
        <dir>/hourly-flat <dir>/hourly-diurnal --discharge <hourly discharge parquet> --out <dir>

Each run directory is named by its label. Each pair of runs below differs in one thing:

  daily-prism      -> daily-stage4      precipitation source (PRISM vs Stage IV, both daily)
  daily-stage4     -> hourly-flat       step length (the same daily forcing, 1/24 per hour)
  hourly-flat      -> hourly-stage4-6h  Stage IV timing between 6 h blocks
  hourly-stage4-6h -> hourly-stage4     Stage IV timing within 6 h blocks
  hourly-stage4    -> hourly-diurnal    cosine temperature day and daylight PET (two changes)

Writes to --out:
  sites_daily_diff.csv    per site and pair of runs: mean and largest difference of theta
                          (stations) or water-table depth (wells) at the daily snapshots
                          (12:00 UTC). Open loop always; analysis only when both runs have the
                          same step (otherwise the snapshots are analyses of different age)
  sites_daily_range.csv   hourly runs: median and largest within-day range at each site
  scores.csv              held-out scores of every run (from each run's scores_heldout.csv)
  heldout_r_bootstrap.csv held-out stations: correlation of the free run at the observation step
                          and its difference from daily-stage4 (also daily-stage4 interpolated to
                          20 UTC, hourly runs at 12 UTC), block bootstrap intervals (3, 5, 7, 10
                          days) and leave-one-block-out range
  innovations.csv         per run and assimilated site: n, mean innovation with a 5-day block
                          standard error, and mean d^2 / (var_y + R)
  innovations_paired.csv  per run: the same observations' innovation minus daily-stage4's, mean
                          and 5-day block standard error
  obs_time_offset.csv     per station and hourly run: open-loop theta at 20:00 UTC on D and at
                          12:00 UTC on D minus the daily-stage4 free run of day D (12:00 UTC)
  basin_water.csv         per run and gauge basin: December totals (mm, ensemble mean, free run)
                          of Stage IV or PRISM precipitation, liquid input (rain + melt), runoff,
                          interflow, baseflow and recharge
  restart_vs_reference.csv  daily-prism runs (new noise; --continue-noise) against the reference
                          run's December analysis at its sites, ensemble mean and members
  discharge_lag.csv       per gauge: lag (h, -24..72) of the best correlation between the model's
                          streamflow generation and observed discharge, hourly runs, with two
                          baselines (basin precipitation, and it through a 2-day linear
                          reservoir); and the correlation at daily resolution for every run
  discharge_peaks.csv     per gauge and observed December peak (scipy find_peaks): model peak
                          time in a window bounded by the neighbouring peaks, the difference,
                          and whether the model peak sits on the window edge
  runtimes.csv            wall-clock seconds per pass
  station_timing.csv      per SNOTEL station and run: correlation of 6-hour changes in observed
                          soil moisture (hourly AWDB readings, mean of the depths used by the
                          filter) with 6-hour changes in model theta, at lags -24..+48 h; hourly
                          runs only, free run
  figures/*.png

Model streamflow generation is runoff + interflow + baseflow over the gauge's basin, ensemble
mean, free run, the same step it is made. There is no channel routing; a positive lag (the river
peaks after the model) would be travel time through the network.

"Free run" is the pass the files call ``ol``: no assimilation from the first December step on.
It starts from the reference's analysis ensemble at 30 November (the checkpoint), so it is not
the reference's open loop.

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

PAIRS = [("daily-prism", "daily-stage4", "precipitation source"),
         ("daily-stage4", "hourly-flat", "step length"),
         ("hourly-flat", "hourly-stage4-6h", "Stage IV timing between 6 h blocks"),
         ("hourly-stage4-6h", "hourly-stage4", "Stage IV timing within 6 h blocks"),
         ("hourly-flat", "hourly-stage4", "Stage IV hourly timing"),
         ("hourly-stage4", "hourly-diurnal", "diurnal temperature and daylight PET")]
# categorical slots in a fixed order; a colour follows its run in every figure
COLORS = {"daily-stage4": "#257de0", "hourly-stage4": "#f47230", "hourly-flat": "#00b894",
          "hourly-diurnal": "#6a4ce2", "hourly-stage4-6h": "#ee7fac", "daily-prism": "#008a17",
          "obs": "#191919", "precip": "#666666"}
MAX_LAG_H = 72
MIN_LAG_H = -24


def load_run(d):
    d = Path(d)
    s = json.loads((d / "summary.json").read_text())
    steps = pd.read_parquet(d / "site_steps.parquet")
    steps["time"] = pd.to_datetime(steps["time"])
    fl = pd.read_parquet(d / "basin_fluxes.parquet")
    fl["time"] = pd.to_datetime(fl["time"])
    f = d / "assimilation_diagnostics.parquet"
    dg = pd.read_parquet(f) if f.exists() else pd.DataFrame()
    if len(dg):
        dg["date"] = pd.to_datetime(dg["date"])
    return {"summary": s, "steps": steps, "fluxes": fl, "diags": dg, "dir": d}


def is_daily(run):
    return run["summary"]["step"] == "daily"


def step_end(run, t):
    """UTC instant at which a step labelled ``t`` ends (daily labels are PRISM days)."""
    t = pd.to_datetime(t)
    return t + pd.Timedelta(hours=12) if is_daily(run) else t


def daily_snapshots(run):
    """Site values at the end of each PRISM day (12:00 UTC), labelled by the PRISM day."""
    st = run["steps"]
    if is_daily(run):
        return st.assign(day=st["time"].dt.normalize())
    st = st[st["time"].dt.hour == 12]
    return st.assign(day=st["time"].dt.normalize())


def site_kind(site):
    return "station theta (m3/m3)" if site.startswith("sm:") else "water-table depth (m)"


def basin_q(run):
    """Ensemble-mean basin streamflow generation and rain, free run: (time, site_no) rows."""
    fl = run["fluxes"]
    fl = fl[fl["run"] == "ol"]
    g = fl.groupby(["time", "site_no"])[["runoff", "interflow", "baseflow", "recharge",
                                          "liquid", "precip_in"]].mean().reset_index()
    g["q"] = g["runoff"] + g["interflow"] + g["baseflow"]
    return g


def obs_daily(q):
    """Observed discharge summed over each PRISM day (hours ending 13:00 UTC D-1 .. 12:00 D)."""
    q = q.assign(day=(q["time"] - pd.Timedelta(hours=12)).dt.ceil("D"))
    g = q.groupby(["site_no", "day"]).agg(q=("q_mm_h", "sum"), n=("q_mm_h", "count")).reset_index()
    return g[g["n"] == 24]


def lag_corr(model, obs, max_lag, min_lag=0):
    """Correlation of obs(t) with model(t - lag), lag = min_lag..max_lag steps; returns
    (lags, r). A positive lag: the observation comes after the model."""
    lags = np.arange(min_lag, max_lag + 1)
    out = []
    for lag in lags:
        m = model.shift(lag)
        ok = m.notna() & obs.notna()
        out.append(np.corrcoef(m[ok], obs[ok])[0, 1] if ok.sum() > 10 else np.nan)
    return lags, np.array(out)


def reservoir(x, tau_steps):
    """Linear reservoir: y_t = a y_(t-1) + (1 - a) x_t, a = exp(-1 / tau_steps)."""
    from scipy.signal import lfilter
    a = np.exp(-1.0 / tau_steps)
    return pd.Series(lfilter([1 - a], [1, -a], np.nan_to_num(x.to_numpy())), index=x.index)


def best(r):
    """Index of the largest finite value, or None when there is none."""
    r = np.asarray(r, float)
    return None if not np.isfinite(r).any() else int(np.nanargmax(r))


def obs_peaks(series, rel_prominence=0.25, min_sep_h=24):
    """Observed storm peaks: maxima whose prominence is at least ``rel_prominence`` of the
    series' range, at least ``min_sep_h`` apart (scipy.signal.find_peaks)."""
    from scipy.signal import find_peaks
    s = series.dropna()
    if len(s) < 3:
        return []
    v = s.to_numpy()
    i, _ = find_peaks(v, prominence=rel_prominence * (v.max() - v.min()), distance=min_sep_h)
    return list(s.index[i])


def peak_windows(pk, before_h=48, after_h=24):
    """For each peak, the window (lo, hi] its model peak is sought in: at most ``before_h``
    before and ``after_h`` after, and never past the midpoint to a neighbouring peak."""
    out = []
    for j, p in enumerate(pk):
        lo, hi = p - pd.Timedelta(hours=before_h), p + pd.Timedelta(hours=after_h)
        if j > 0:
            lo = max(lo, pk[j - 1] + (p - pk[j - 1]) / 2)
        if j + 1 < len(pk):
            hi = min(hi, p + (pk[j + 1] - p) / 2)
        out.append((lo, hi))
    return out


def model_peak(t_end, q, lo, hi, min_steps=6):
    """(time, value, on_edge) of the model maximum with step end in (lo, hi]. ``on_edge`` (the
    maximum is the window's first or last step, so the model peak may lie outside it) is None
    when the window holds fewer than ``min_steps`` steps, as for daily runs."""
    t_end = pd.DatetimeIndex(t_end)
    w = (t_end > lo) & (t_end <= hi)
    if not w.any():
        return pd.NaT, np.nan, None
    v = np.asarray(q, dtype="float64")[w]
    if not np.isfinite(v).any():
        return pd.NaT, np.nan, None
    i = int(np.nanargmax(v))
    return t_end[w][i], float(v[i]), (i in (0, len(v) - 1)) if len(v) >= min_steps else None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", nargs="+", required=True)
    ap.add_argument("--discharge", required=True)
    ap.add_argument("--ref", default="data/processed/soil_state_enkf/cal2025_nosmap",
                    help="reference run, for restart_vs_reference.csv")
    ap.add_argument("--convergence", default=None, help="convergence_maxabs.csv to plot")
    ap.add_argument("--snotel-hourly", default=None,
                    help="hourly SMS readings (src.data.fetch_snotel.fetch_sms_hourly)")
    ap.add_argument("--insitu-daily", default="data/processed/insitu_sm_daily_per_depth.parquet",
                    help="daily per-depth table, for the depths the filter used (qc_ok, <= 1 m)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    (out / "figures").mkdir(parents=True, exist_ok=True)
    runs = {Path(d).name: load_run(d) for d in a.runs}
    # the hours every run covers: (start, end], UTC
    t_lo = max(pd.Timestamp(r["summary"]["start_instant_utc"]) for r in runs.values())
    t_hi = min(pd.Timestamp(r["summary"]["end_instant_utc"]) for r in runs.values())

    # ---- sites: daily snapshots, pair differences -------------------------------------------
    snaps = {k: daily_snapshots(r) for k, r in runs.items()}
    rows = []
    for a_, b_, what in PAIRS:
        if a_ not in snaps or b_ not in snaps:
            continue
        same_step = runs[a_]["summary"]["step"] == runs[b_]["summary"]["step"]
        m = snaps[a_].merge(snaps[b_], on=["site", "day"], suffixes=("_a", "_b"))
        for site, g in m.groupby("site"):
            for col in ("ol", "da") if same_step else ("ol",):
                if f"{col}_a" not in g or g[f"{col}_a"].isna().all():
                    continue
                d = g[f"{col}_b"] - g[f"{col}_a"]
                rows.append({"run_a": a_, "run_b": b_, "change": what, "site": site,
                             "variable": site_kind(site), "pass": col,
                             "n_days": int(d.notna().sum()), "mean_b_minus_a": d.mean(),
                             "max_abs_diff": d.abs().max(), "sd_a": g[f"{col}_a"].std()})
    sd = pd.DataFrame(rows)
    sd.to_csv(out / "sites_daily_diff.csv", index=False, float_format="%.5g")

    rows = []
    for k, r in runs.items():
        if is_daily(r):
            continue
        st = r["steps"].assign(day=(r["steps"]["time"] - pd.Timedelta(hours=12)).dt.ceil("D"))
        g = st.groupby(["site", "day"])["ol"].agg(lambda x: x.max() - x.min()).reset_index()
        for site, h in g.groupby("site"):
            rows.append({"run": k, "site": site, "variable": site_kind(site),
                         "median_daily_range": h["ol"].median(), "max_daily_range": h["ol"].max(),
                         "day_of_max": h.loc[h["ol"].idxmax(), "day"].date()})
    pd.DataFrame(rows).to_csv(out / "sites_daily_range.csv", index=False, float_format="%.5g")

    sc = []
    for k, r in runs.items():
        f = r["dir"] / "scores_heldout.csv"
        if f.exists() and f.stat().st_size > 20:
            sc.append(pd.read_csv(f).assign(run=k))
    if sc:
        pd.concat(sc, ignore_index=True).to_csv(out / "scores.csv", index=False, float_format="%.5g")

    held_out_r(runs, Path(a.ref), out)

    pd.DataFrame([{"run": k, "n_steps": r["summary"]["n_steps"], **{f"{p}_s": v for p, v in
                   r["summary"]["run_seconds"].items()}} for k, r in runs.items()]) \
        .to_csv(out / "runtimes.csv", index=False, float_format="%.1f")

    # ---- innovations: is there a bias the daily rescaling carries into the hourly runs? ------
    rows = []
    for k, r in runs.items():
        dg = r["diags"]
        if not len(dg):
            continue
        dg = dg[dg["used"]]
        for site, g in dg.groupby("site"):
            blk = ((g["date"] - g["date"].min()) // pd.Timedelta(days=5)).to_numpy()
            bm = g.groupby(blk)["innov"].mean()
            rows.append({"run": k, "site": site, "n": len(g), "mean_innov": g["innov"].mean(),
                         "se_5day_blocks": bm.std(ddof=1) / np.sqrt(len(bm)) if len(bm) > 1
                         else np.nan, "n_blocks": len(bm),
                         "mean_d2_over_vary_plus_R": float((g["innov"] ** 2 /
                                                            (g["var_y"] + g["R"])).mean()),
                         "mean_spread_over_R": float((g["var_y"] / g["R"]).mean())})
    pd.DataFrame(rows).to_csv(out / "innovations.csv", index=False, float_format="%.5g")
    # paired: the same observation in two runs, so the shared weather cancels
    rows = []
    base = runs.get("daily-stage4")
    if base is not None and len(base["diags"]):
        bd = base["diags"][base["diags"]["used"]].assign(day=lambda d: d["date"].dt.normalize())
        for k, r in runs.items():
            dg = r["diags"]
            if k == "daily-stage4" or not len(dg):
                continue
            dg = dg[dg["used"]].assign(day=lambda d: d["date"].dt.normalize())
            m = dg.merge(bd, on=["site", "day"], suffixes=("", "_base"))
            for site, g in m.groupby("site"):
                d = g["innov"] - g["innov_base"]
                blk = ((g["day"] - g["day"].min()) // pd.Timedelta(days=5)).to_numpy()
                bm = d.groupby(blk).mean()
                rows.append({"run": k, "base": "daily-stage4", "site": site, "n": len(g),
                             "mean_innov_minus_base": d.mean(),
                             "se_5day_blocks": bm.std(ddof=1) / np.sqrt(len(bm)),
                             "n_blocks": len(bm)})
    pd.DataFrame(rows).to_csv(out / "innovations_paired.csv", index=False, float_format="%.5g")

    # open-loop theta at the hourly runs' observation time vs the daily run's (station sites)
    rows = []
    if "daily-stage4" in runs:
        dref = snaps["daily-stage4"].set_index(["site", "day"])["ol"]
        for k, r in runs.items():
            if is_daily(r):
                continue
            st = r["steps"][r["steps"]["site"].str.startswith("sm:")]
            hh = r["summary"].get("obs_hour_utc", 20)
            for hour in (12, 20):
                x = st[st["time"].dt.hour == hour].assign(day=lambda d: d["time"].dt.normalize())
                x = x.set_index(["site", "day"])["ol"]
                d = (x - dref.reindex(x.index)).dropna()
                for site, v in d.groupby(level="site"):
                    rows.append({"run": k, "site": site, "hour_utc": hour, "n_days": len(v),
                                 "mean_minus_daily_stage4": v.mean(), "sd": v.std(),
                                 "is_obs_hour": hour == hh})
    pd.DataFrame(rows).to_csv(out / "obs_time_offset.csv", index=False, float_format="%.5g")

    # ---- basin water: December totals per run (the snow test of the diurnal temperature) -----
    bq = {k: basin_q(r) for k, r in runs.items()}
    rows = []
    for k, r in runs.items():
        g = bq[k].copy()
        te = step_end(r, g["time"])
        g = g[(te > t_lo) & (te <= t_hi)]
        tot = g.groupby("site_no")[["precip_in", "liquid", "runoff", "interflow", "baseflow",
                                    "recharge"]].sum().reset_index()
        rows.append(tot.assign(run=k, n_steps=g["time"].nunique()))
    bw = pd.concat(rows, ignore_index=True)
    bw.to_csv(out / "basin_water.csv", index=False, float_format="%.3f")

    # ---- the restart: daily-prism vs the reference run's own December -----------------------
    # The December free run starts from the reference's analysis, so only the analysis pass is
    # comparable with the reference's December; daily-prism draws new noise, a run made with
    # --continue-noise continues the reference's.
    rows = []
    ref_series = Path(a.ref) / "site_series.parquet"
    ref_members = Path(a.ref) / "site_members.parquet"
    for k in [k for k in runs if k.startswith("daily-prism")]:
        if not ref_series.exists():
            break
        if "da" not in runs[k]["steps"]:          # made with --no-da: no analysis to compare
            continue
        ref = pd.read_parquet(ref_series)
        ref["date"] = pd.to_datetime(ref["date"])
        x = runs[k]["steps"].rename(columns={"time": "date"})
        m = x.merge(ref[["site", "date", "da"]], on=["site", "date"], suffixes=("", "_ref"))
        mem = None
        if ref_members.exists() and (runs[k]["dir"] / "site_members.parquet").exists():
            rm = pd.read_parquet(ref_members)
            rm = rm[rm["run"] == "da"].rename(columns={"value": "ref"})
            rm["date"] = pd.to_datetime(rm["date"])
            xm = pd.read_parquet(runs[k]["dir"] / "site_members.parquet")
            xm = xm.rename(columns={"time": "date"})
            xm["date"] = pd.to_datetime(xm["date"])
            mem = xm.merge(rm[["site", "date", "member", "ref"]], on=["site", "date", "member"])
        # the December runs assimilate up to their last observation day; the reference also
        # assimilated 31 December
        dg = runs[k]["diags"]
        last = dg["date"].max().normalize() if len(dg) else m["date"].max()
        for site, g in m.groupby("site"):
            d = g["da"] - g["da_ref"]
            upto = g["date"] <= last
            row = {"run": k, "noise_skip_draws": runs[k]["summary"].get("noise_skip_draws", 0),
                   "site": site, "pass": "da", "n_days": int(d.notna().sum()),
                   "last_obs_day": last.date(), "mean_restart_minus_ref": d.mean(),
                   "max_abs_diff_mean": d.abs().max(),
                   "max_abs_diff_mean_to_last_obs_day": d[upto].abs().max()}
            if mem is not None:
                gm = mem[mem["site"] == site]
                dm = (gm["value"] - gm["ref"]).abs()
                row["n_member_values"] = len(gm)
                row["max_abs_diff_member"] = float(dm.max())
                row["max_abs_diff_member_to_last_obs_day"] = float(dm[gm["date"] <= last].max())
            rows.append(row)
    pd.DataFrame(rows).to_csv(out / "restart_vs_reference.csv", index=False, float_format="%.5g")

    # ---- discharge timing ---------------------------------------------------------------------
    qo = pd.read_parquet(a.discharge)
    qo["time"] = pd.to_datetime(qo["time"])
    qo = qo[(qo["time"] > t_lo) & (qo["time"] <= t_hi)]
    od = obs_daily(qo)
    lag_rows, peak_rows = [], []
    for g in sorted(qo["site_no"].unique()):
        # a regular hourly index, so that a shift of one row in lag_corr is one hour
        o = qo[qo["site_no"] == g].set_index("time")["q_mm_h"].asfreq("h")
        pk = obs_peaks(o)
        wins = peak_windows(pk)
        for k, r in runs.items():
            m = bq[k][bq[k]["site_no"] == g].set_index("time")
            if m.empty:
                continue
            if not is_daily(r):
                mq = m["q"].reindex(o.index)
                rain = m["precip_in"].reindex(o.index)
                row = {"site_no": g, "run": k, "resolution": "hourly"}
                # the model, and two baselines from the run's own precipitation: the rain itself
                # and the rain through a 2-day linear reservoir
                for name, x in (("", mq), ("rain_", rain), ("reservoir2d_", reservoir(rain, 48))):
                    lags, rr = lag_corr(x, o, MAX_LAG_H, MIN_LAG_H)
                    i = best(rr)
                    row[f"{name}best_lag_h"] = lags[i] if i is not None else np.nan
                    row[f"{name}r_best"] = rr[i] if i is not None else np.nan
                    row[f"{name}r_lag0"] = rr[list(lags).index(0)]
                    row[f"{name}best_lag_on_edge"] = i in (0, len(lags) - 1)
                lag_rows.append(row)
            # daily resolution, every run: model daily total vs observed PRISM-day total
            md = m["q"].groupby(pd.to_datetime(m.index) if is_daily(r)
                                else (m.index - pd.Timedelta(hours=12)).ceil("D")).sum()
            ob = od[od["site_no"] == g].set_index("day")["q"].reindex(md.index)
            for lag in (0, 1):
                mm = md.shift(lag)
                ok = mm.notna() & ob.notna()
                lag_rows.append({"site_no": g, "run": k, "resolution": f"daily, model lag {lag} d",
                                 "r_best": np.corrcoef(mm[ok], ob[ok])[0, 1] if ok.sum() > 3
                                 else np.nan})
            t_end = step_end(r, m.index)
            for p, (lo, hi) in zip(pk, wins):
                tm, qm, edge = model_peak(t_end, m["q"], lo, hi)
                # a daily run's peak is labelled at the end of its 24 h step, so its time is
                # known to a day only; model_step_h says which
                peak_rows.append({"site_no": g, "run": k, "model_step_h": 24 if is_daily(r) else 1,
                                  "obs_peak_utc": p,
                                  "obs_peak_mm_h": float(o[p]), "model_peak_utc": tm,
                                  "model_peak_mm_per_step": qm,
                                  "obs_minus_model_h": (p - tm) / pd.Timedelta(hours=1),
                                  "model_peak_on_window_edge": edge,
                                  "window_lo": lo, "window_hi": hi})
    lag = pd.DataFrame(lag_rows)
    lag.to_csv(out / "discharge_lag.csv", index=False, float_format="%.4g")
    pk = pd.DataFrame(peak_rows)
    pk.to_csv(out / "discharge_peaks.csv", index=False, float_format="%.4g")

    if a.snotel_hourly:
        station_timing(runs, a.snotel_hourly, a.insitu_daily, out)
    figures(runs, bq, qo, out / "figures", a.convergence)
    with pd.option_context("display.width", 250, "display.max_columns", 30, "display.max_rows", 200):
        if len(sd):
            print(sd[sd["pass"] == "ol"].groupby(["change", "variable"])
                  [["mean_b_minus_a", "max_abs_diff"]].agg(["median", "max"]).round(4))
        if len(lag):
            print(lag[lag["resolution"] == "hourly"].round(3).to_string(index=False))
        if len(pk):
            ok = pk[(pk["model_peak_on_window_edge"] != True)  # noqa: E712 (None: daily)
                    & (pk["model_step_h"] == 1)]
            if len(ok):
                print(ok.groupby("run")["obs_minus_model_h"].describe().round(1))


def held_out_r(runs, ref, out, base="daily-stage4", n_boot=2000, blocks=(3, 5, 7, 10), seed=0):
    """Correlation of each run's free run at the observation step with the held-out stations'
    observations, and its paired difference from ``base``: a block bootstrap 95% interval for
    each block length in ``blocks`` (days), and the smallest and largest difference when one
    5-day block is left out. All cases use the same days (those every case has). Correlation does
    not change under the linear rescaling the observations carry, so it can compare runs the
    rescaled RMSE cannot. With 6-10 blocks the intervals are rough; read them as descriptive.

    Cases: every run at its observation step (daily: 12 UTC on D; hourly: obs_hour_utc on D),
    every hourly run at 12 UTC on D, and ``base`` interpolated in time to 20 UTC on D
    (2/3 of D and 1/3 of D + 1), which separates the sampling hour from the step."""
    f = ref / "site_series.parquet"
    if base not in runs or not f.exists():
        return
    obs = pd.read_parquet(f)
    obs["date"] = pd.to_datetime(obs["date"])
    obs = obs[obs["heldout"] & obs["site"].str.startswith("sm:")][["site", "date", "value"]]

    def at(k, hour=None):
        r = runs[k]
        st = r["steps"][["site", "time", "ol"]]
        if is_daily(r):
            if hour is None or hour == 12:
                return st.rename(columns={"time": "date"})
            # linear in time between the 12 UTC snapshots of D and D + 1
            w = (hour - 12) / 24.0
            nxt = st.assign(time=st["time"] - pd.Timedelta(days=1))
            m = st.merge(nxt, on=["site", "time"], suffixes=("", "_next"))
            return m.assign(ol=(1 - w) * m["ol"] + w * m["ol_next"]) \
                .rename(columns={"time": "date"})[["site", "date", "ol"]]
        hh = r["summary"].get("obs_hour_utc", 20) if hour is None else hour
        st = st[st["time"].dt.hour == hh]
        return st.assign(date=st["time"].dt.normalize())[["site", "date", "ol"]]

    cases = [(k, None) for k in runs] + [(k, 12) for k in runs if not is_daily(runs[k])] + \
        [(base, 20)]
    series = {}
    for k, hour in cases:
        hh = (12 if hour is None else hour) if is_daily(runs[k]) else \
            (runs[k]["summary"].get("obs_hour_utc", 20) if hour is None else hour)
        series[(k, hh, "interpolated" if is_daily(runs[k]) and hh != 12 else "")] = at(k, hour)
    b = series[(base, 12, "")]
    common = obs
    for v in series.values():
        common = common.merge(v[["site", "date"]], on=["site", "date"])
    rng = np.random.default_rng(seed)
    r = lambda x, y: np.corrcoef(x, y)[0, 1]
    rows = []
    for (k, hh, note), v in series.items():
        m = common.merge(v, on=["site", "date"]).merge(b, on=["site", "date"],
                                                         suffixes=("", "_base"))
        for site, g in m.groupby("site"):
            g = g.sort_values("date").reset_index(drop=True)
            x, xb, y = (g[c].to_numpy() for c in ("ol", "ol_base", "value"))
            row = {"run": k, "model_hour_utc": hh, "note": note, "site": site, "n": len(g),
                   "first_day": g["date"].min().date(), "last_day": g["date"].max().date(),
                   "r": r(x, y), "r_base": r(xb, y), "diff": r(x, y) - r(xb, y), "base": base}
            for L in blocks:
                blk = ((g["date"] - g["date"].min()) // pd.Timedelta(days=L)).to_numpy()
                ids = [np.flatnonzero(blk == i) for i in np.unique(blk)]
                diffs = []
                for _ in range(n_boot):
                    j = np.concatenate([ids[i] for i in rng.integers(0, len(ids), len(ids))])
                    diffs.append(r(x[j], y[j]) - r(xb[j], y[j]))
                lo, hi = np.nanpercentile(diffs, [2.5, 97.5])
                row[f"ci95_lo_{L}d"], row[f"ci95_hi_{L}d"], row[f"n_blocks_{L}d"] = lo, hi, len(ids)
            blk = ((g["date"] - g["date"].min()) // pd.Timedelta(days=5)).to_numpy()
            lobo = [r(x[blk != i], y[blk != i]) - r(xb[blk != i], y[blk != i])
                    for i in np.unique(blk)]
            row["leave_one_5d_block_out_min"], row["leave_one_5d_block_out_max"] = \
                min(lobo), max(lobo)
            rows.append(row)
    pd.DataFrame(rows).to_csv(out / "heldout_r_bootstrap.csv", index=False, float_format="%.4g")


def station_theta_hourly(path, daily_path):
    """Hourly station theta: mean of the depths the daily observations used in December 2025
    (qc_ok on every December day, at or above 1 m), only at hours where all of them report."""
    h = pd.read_parquet(path)
    d = pd.read_parquet(daily_path)
    d = d[(pd.to_datetime(d["date"]) >= "2025-12-01") & (pd.to_datetime(d["date"]) <= "2025-12-31")]
    use = d[d["depth_m"] <= 1.0 + 1e-6].groupby(["station", "depth_m"])["qc_ok"].all()
    use = use[use].reset_index()
    out = {}
    for st, g in h.groupby("station"):
        # the daily table stores depths as float32: compare in float64 after rounding
        depths = use.loc[use["station"] == st, "depth_m"].astype("float64").round(4).tolist()
        g = g[g["depth_m"].astype("float64").round(4).isin(depths)]
        w = g.pivot_table(index="time_utc", columns="depth_m", values="theta")
        w = w.dropna()
        out["sm:" + st] = (w.mean(axis=1), depths)
    return out


def station_timing(runs, path, daily_path, out, step_h=6, lags=range(-24, 49)):
    obs = station_theta_hourly(path, daily_path)
    rows = []
    for k, r in runs.items():
        if is_daily(r):
            continue
        st = r["steps"]
        for site, (o, depths) in obs.items():
            m = st[st["site"] == site].set_index("time")["ol"]
            o = o.reindex(m.index)
            do = o - o.shift(step_h)
            dm = m - m.shift(step_h)
            rs = []
            for lag in lags:
                x = dm.shift(lag)
                ok = x.notna() & do.notna()
                rs.append(np.corrcoef(x[ok], do[ok])[0, 1] if ok.sum() > 50 else np.nan)
            rs = np.array(rs)
            i = best(rs)
            rows.append({"site": site, "run": k, "depths_m": ",".join(f"{x:.2f}" for x in depths),
                         "n_hours": int(o.notna().sum()),
                         "best_lag_h": list(lags)[i] if i is not None else np.nan,
                         "r_best": rs[i] if i is not None else np.nan,
                         "best_lag_on_edge": i in (0, len(rs) - 1),
                         "r_lag0": rs[list(lags).index(0)],
                         "r_lag24": rs[list(lags).index(24)]})
    df = pd.DataFrame(rows)
    df.to_csv(out / "station_timing.csv", index=False, float_format="%.4g")
    print(df.round(3).to_string(index=False))


def figures(runs, bq, qo, fig_dir, convergence):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 11, "axes.spines.top": False, "axes.spines.right": False,
                         "axes.grid": True, "grid.color": "#e6e6e6", "grid.linewidth": 0.6})
    rain_run = next((k for k in ("hourly-stage4", "hourly-diurnal") if k in runs), None)

    # hydrographs: rain (own panel) above discharge; observed, one daily and one hourly run
    hyd = [k for k in ("daily-stage4", "hourly-stage4") if k in runs]
    for g, name in (("12092000", "Puyallup R nr Electron"), ("12095000", "South Prairie Cr")):
        if not hyd:
            break
        fig, (ax0, ax1) = plt.subplots(2, 1, figsize=(11, 6), sharex=True,
                                       gridspec_kw={"height_ratios": [1, 2.4]})
        if rain_run:
            m = bq[rain_run]
            m = m[m["site_no"] == g]
            ax0.bar(m["time"] - pd.Timedelta(minutes=30), m["precip_in"], width=1 / 24,
                    color=COLORS["precip"], lw=0)
        ax0.set_ylabel("precipitation\n(mm/h)")
        ax0.set_title(f"{g} {name}: Stage IV basin-mean precipitation, hourly", loc="left",
                      fontsize=11)
        o = qo[qo["site_no"] == g]
        ax1.plot(o["time"], o["q_mm_h"], color=COLORS["obs"], lw=1.6, label="observed (USGS, hourly)")
        for k in hyd:
            m = bq[k]
            m = m[m["site_no"] == g]
            if is_daily(runs[k]):
                # mm per PRISM day shown as its mean rate over the 24 h ending 12:00 UTC
                ax1.step(step_end(runs[k], m["time"]), m["q"] / 24.0, where="pre",
                         color=COLORS[k], lw=1.4, label=f"{k} (daily mean rate)")
            else:
                ax1.plot(m["time"], m["q"], color=COLORS[k], lw=1.2, label=k)
        ax1.set_ylabel("mm/h over the basin")
        ax1.set_title("model streamflow generation (runoff + interflow + baseflow, no routing), "
                      "ensemble mean, free run", loc="left", fontsize=11)
        ax1.legend(frameon=False, fontsize=9, loc="upper right")
        fig.autofmt_xdate()
        fig.tight_layout()
        fig.savefig(fig_dir / f"hydrograph_{g}.png", dpi=120)
        plt.close(fig)

    # site series: a station (theta) and the shallowest probe well (water-table depth)
    order = [k for k in ("daily-stage4", "hourly-flat", "hourly-stage4") if k in runs]
    if order:
        st = {k: runs[k]["steps"] for k in order}
        sites = sorted(st[order[0]]["site"].unique())
        pick = [s for s in sites if s.startswith("sm:1085")] + \
            [s for s in sites if s.startswith("probe:")][:1]
        fig, axes = plt.subplots(len(pick), 1, figsize=(11, 3.2 * len(pick)), sharex=True,
                                 squeeze=False)
        for ax, site in zip(axes[:, 0], pick):
            for k in order:
                d = st[k][st[k]["site"] == site]
                kw = dict(marker="o", ms=3, lw=1.2) if is_daily(runs[k]) else dict(lw=1.0)
                ax.plot(step_end(runs[k], d["time"]), d["ol"], color=COLORS[k], label=k, **kw)
            ax.set_ylabel(site_kind(site))
            ax.set_title(f"{site}: free run, ensemble mean (daily run at 12:00 UTC)", loc="left",
                         fontsize=11)
            if site_kind(site).startswith("water"):
                ax.invert_yaxis()
        axes[0, 0].legend(frameon=False, fontsize=9)
        fig.autofmt_xdate()
        fig.tight_layout()
        fig.savefig(fig_dir / "sites_hourly_vs_daily.png", dpi=120)
        plt.close(fig)

    # liquid input (rain + melt) through December: daily-mean vs diurnal temperature
    pair = [k for k in ("hourly-stage4", "hourly-diurnal") if k in runs]
    if pair:
        fig, ax = plt.subplots(figsize=(9, 4.5))
        g = "12092000"
        m0 = bq[pair[0]][bq[pair[0]]["site_no"] == g]
        ax.plot(m0["time"], m0["precip_in"].cumsum(), color=COLORS["precip"], lw=1.4, ls="--",
                label="precipitation (Stage IV)")
        for k in pair:
            m = bq[k][bq[k]["site_no"] == g]
            ax.plot(m["time"], m["liquid"].cumsum(), color=COLORS[k], lw=1.6,
                    label=f"{k}: rain + melt")
        ax.set_ylabel("cumulative mm over the basin")
        ax.set_title(f"{g} Puyallup R nr Electron basin, December 2025, ensemble mean, free run",
                     loc="left", fontsize=11)
        ax.legend(frameon=False, fontsize=9, loc="upper left")
        fig.autofmt_xdate()
        fig.tight_layout()
        fig.savefig(fig_dir / "liquid_input_12092000.png", dpi=120)
        plt.close(fig)

    if convergence:
        c = pd.read_csv(convergence)
        fig, ax = plt.subplots(figsize=(6.5, 4.5))
        for (sc, col) in zip(("storm", "mixed", "dry"), ("#257de0", "#f47230", "#00b894")):
            d = c[(c["scenario"] == sc) & (c["n_steps_per_day"] < c["n_steps_per_day"].max())]
            if "group" in d:
                d = d[d["group"] == "stations+wells"]
            ax.loglog(24.0 / d["n_steps_per_day"], d["S_mm"], "o-", color=col, lw=1.6, ms=6, label=sc)
        ticks = sorted(set(24.0 / d["n_steps_per_day"]))
        ax.set_xticks(ticks)
        ax.set_xticklabels([f"{t:g}" for t in ticks])
        ax.minorticks_off()
        ax.set_xlabel("step length (h)")
        ax.set_ylabel(f"largest |S(step) - S({24 / c['n_steps_per_day'].max() * 60:g} min)| "
                      "after one day (mm)")
        ax.set_title("root-zone storage, 8 corridor cells, constant forcing", loc="left", fontsize=11)
        ax.legend(frameon=False)
        fig.tight_layout()
        fig.savefig(fig_dir / "step_convergence.png", dpi=120)
        plt.close(fig)


if __name__ == "__main__":
    main()
