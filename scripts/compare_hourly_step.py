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
  heldout_r_bootstrap.csv held-out stations: open-loop correlation at the observation step, and
                          a 5-day block bootstrap 95% interval of its difference from daily-stage4
  innovations.csv         per run and assimilated site: n, mean innovation with a 5-day block
                          standard error, and mean d^2 / (var_y + R)
  obs_time_offset.csv     per station and hourly run: open-loop theta at 20:00 UTC on D and at
                          12:00 UTC on D minus the daily-stage4 open loop of day D (12:00 UTC)
  basin_water.csv         per run and gauge basin: December totals (mm, ensemble mean, open loop)
                          of Stage IV or PRISM precipitation, liquid input (rain + melt), runoff,
                          interflow, baseflow and recharge
  restart_vs_reference.csv  daily-prism against the reference run's December at its sites
  discharge_lag.csv       per gauge: lag (h) of the best correlation between the model's
                          streamflow generation and observed discharge, hourly runs; same at
                          daily resolution for every run
  discharge_peaks.csv     per gauge and observed December peak (scipy find_peaks): model peak
                          time in a window bounded by the neighbouring peaks, the difference,
                          and whether the model peak sits on the window edge
  runtimes.csv            wall-clock seconds per pass
  station_timing.csv      per SNOTEL station and run: correlation of 6-hour changes in observed
                          soil moisture (hourly AWDB readings, mean of the depths used by the
                          filter) with 6-hour changes in model theta, at lags -12..+48 h; hourly
                          runs only, open loop
  figures/*.png

Model streamflow generation is runoff + interflow + baseflow over the gauge's basin, ensemble
mean, open loop, the same step it is made: there is no channel routing, so a positive lag (the
river peaks after the model) is expected and measures travel time through the network.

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
          "hourly-diurnal": "#f2a600", "hourly-stage4-6h": "#ee7fac", "daily-prism": "#6a4ce2",
          "obs": "#191919", "precip": "#666666"}
MAX_LAG_H = 72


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
    """Ensemble-mean basin streamflow generation and rain, open loop: (time, site_no) rows."""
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


def lag_corr(model, obs, max_lag):
    """Correlation of obs(t) with model(t - lag), lag = 0..max_lag steps; returns (lags, r)."""
    out = []
    for lag in range(0, max_lag + 1):
        m = model.shift(lag)
        ok = m.notna() & obs.notna()
        out.append(np.corrcoef(m[ok], obs[ok])[0, 1] if ok.sum() > 10 else np.nan)
    return np.arange(max_lag + 1), np.array(out)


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
    v = np.asarray(q)[w]
    i = int(np.argmax(v))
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
    rows = []
    ref_series = Path(a.ref) / "site_series.parquet"
    if "daily-prism" in runs and ref_series.exists():
        ref = pd.read_parquet(ref_series)
        ref["date"] = pd.to_datetime(ref["date"])
        x = runs["daily-prism"]["steps"].rename(columns={"time": "date"})
        m = x.merge(ref[["site", "date", "ol", "da"]], on=["site", "date"],
                    suffixes=("", "_ref"))
        for site, g in m.groupby("site"):
            for col in ("ol", "da"):
                d = g[col] - g[f"{col}_ref"]
                rows.append({"site": site, "pass": col, "n_days": int(d.notna().sum()),
                             "mean_restart_minus_ref": d.mean(), "max_abs_diff": d.abs().max()})
    pd.DataFrame(rows).to_csv(out / "restart_vs_reference.csv", index=False, float_format="%.5g")

    # ---- discharge timing ---------------------------------------------------------------------
    qo = pd.read_parquet(a.discharge)
    qo["time"] = pd.to_datetime(qo["time"])
    qo = qo[(qo["time"] > t_lo) & (qo["time"] <= t_hi)]
    od = obs_daily(qo)
    lag_rows, peak_rows = [], []
    for g in sorted(qo["site_no"].unique()):
        o = qo[qo["site_no"] == g].set_index("time")["q_mm_h"]
        pk = obs_peaks(o)
        wins = peak_windows(pk)
        for k, r in runs.items():
            m = bq[k][bq[k]["site_no"] == g].set_index("time")
            if m.empty:
                continue
            if not is_daily(r):
                mq = m["q"].reindex(o.index)
                lags, rr = lag_corr(mq, o, MAX_LAG_H)
                _, rr_rain = lag_corr(m["precip_in"].reindex(o.index), o, MAX_LAG_H)
                i, j = best(rr), best(rr_rain)
                lag_rows.append({"site_no": g, "run": k, "resolution": "hourly",
                                 "best_lag_h": lags[i] if i is not None else np.nan,
                                 "r_best": rr[i] if i is not None else np.nan, "r_lag0": rr[0],
                                 "rain_to_obs_best_lag_h": j if j is not None else np.nan})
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
                peak_rows.append({"site_no": g, "run": k, "obs_peak_utc": p,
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
            ok = pk[pk["model_peak_on_window_edge"] != True]  # noqa: E712 (None: daily)
            print(ok.groupby("run")["obs_minus_model_h"].describe().round(1))


def held_out_r(runs, ref, out, base="daily-stage4", n_boot=2000, block_days=5, seed=0):
    """Correlation of each run's open loop at the observation step with the held-out stations'
    observations, and a paired block bootstrap (``block_days`` blocks, resampled with
    replacement) of the difference from ``base``. Correlation does not change under the linear
    rescaling the observations carry, so it can compare runs the rescaled RMSE cannot."""
    f = ref / "site_series.parquet"
    if base not in runs or not f.exists():
        return
    obs = pd.read_parquet(f)
    obs["date"] = pd.to_datetime(obs["date"])
    obs = obs[obs["heldout"] & obs["site"].str.startswith("sm:")][["site", "date", "value"]]

    def at_obs(k, hour=None):
        r = runs[k]
        st = r["steps"]
        if is_daily(r):
            st = st.assign(date=st["time"])
        else:
            hh = r["summary"].get("obs_hour_utc", 20) if hour is None else hour
            st = st[st["time"].dt.hour == hh].assign(date=lambda d: d["time"].dt.normalize())
        return st[["site", "date", "ol"]]

    rng = np.random.default_rng(seed)
    rows = []
    b = at_obs(base)
    cases = [(k, None) for k in runs] + [(k, 12) for k in runs if not is_daily(runs[k])]
    for k, hour in cases:
        m = at_obs(k, hour).merge(b, on=["site", "date"], suffixes=("", "_base")) \
            .merge(obs, on=["site", "date"])
        for site, g in m.groupby("site"):
            g = g.sort_values("date").reset_index(drop=True)
            if len(g) < 10:
                continue
            blk = ((g["date"] - g["date"].min()) // pd.Timedelta(days=block_days)).to_numpy()
            ids = np.unique(blk)
            idx = [np.flatnonzero(blk == i) for i in ids]
            r = lambda x, y: np.corrcoef(x, y)[0, 1]
            r_run, r_base = r(g["ol"], g["value"]), r(g["ol_base"], g["value"])
            diffs = []
            for _ in range(n_boot):
                j = np.concatenate([idx[i] for i in rng.integers(0, len(ids), len(ids))])
                diffs.append(r(g["ol"].to_numpy()[j], g["value"].to_numpy()[j]) -
                             r(g["ol_base"].to_numpy()[j], g["value"].to_numpy()[j]))
            lo, hi = np.nanpercentile(diffs, [2.5, 97.5])
            rows.append({"run": k, "model_hour_utc": 12 if is_daily(runs[k]) else
                         (hour or runs[k]["summary"].get("obs_hour_utc", 20)),
                         "site": site, "n": len(g), "r_ol": r_run, "r_ol_base": r_base,
                         "diff": r_run - r_base, "diff_ci95_lo": lo, "diff_ci95_hi": hi,
                         "base": base, "block_days": block_days})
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


def station_timing(runs, path, daily_path, out, step_h=6, lags=range(-12, 49)):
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
                      "ensemble mean, open loop", loc="left", fontsize=11)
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
            ax.set_title(f"{site}: open loop, ensemble mean (daily run at 12:00 UTC)", loc="left",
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
        ax.set_title(f"{g} Puyallup R nr Electron basin, December 2025, ensemble mean, open loop",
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
            d = c[(c["scenario"] == sc) & (c["n_steps_per_day"] < 24)]
            ax.loglog(24.0 / d["n_steps_per_day"], d["S_mm"], "o-", color=col, lw=1.6, ms=6, label=sc)
        ax.set_xticks([3, 6, 12, 24])
        ax.set_xticklabels(["3", "6", "12", "24"])
        ax.minorticks_off()
        ax.set_xlabel("step length (h)")
        ax.set_ylabel("largest |S(step) - S(1 h)| after one day (mm)")
        ax.set_title("root-zone storage, 8 corridor cells, constant forcing", loc="left", fontsize=11)
        ax.legend(frameon=False)
        fig.tight_layout()
        fig.savefig(fig_dir / "step_convergence.png", dpi=120)
        plt.close(fig)


if __name__ == "__main__":
    main()
