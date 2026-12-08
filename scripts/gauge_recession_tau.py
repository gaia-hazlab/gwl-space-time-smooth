"""Recession time constant of the corridor gauges, for the water-table drainage law.

The linear-reservoir drainage law in ``src.models.water_budget`` (``drainage="linear"``) drains the
water table at ``q = S_y * H / tau``, where H is the height of the table above its drainage base.
With no recharge that gives an exponential recession, ``Q(t+1)/Q(t) = exp(-1/tau)`` per day, which
is what a river shows on a falling limb once the quick runoff has passed. This script measures it.

Method:

  * Window: 2026-01-01 to 2026-06-30 by default. The gauge score of the filter runs
    (``scripts/score_gauge_budget.py``) covers calendar 2025, including the July-September
    recession constant, so tau is not fitted on any scored day.
  * Recession days: runs of at least ``--min-run`` (5) consecutive days of falling discharge; the
    first ``--drop`` (2) days of each run are dropped as quickflow (Vogel & Kroll 1992;
    Brutsaert & Nieber 1977 style selection). With ``--precip`` (basin-mean PRISM precipitation per
    gauge and day, as ``score_gauge_budget.py`` writes it), a day is kept only if the basin had
    less than ``--wet-mm`` (1 mm) on each of days t-2 .. t+1, so storm and interflow recessions
    drop out.
  * Per day ``k = Q(t+1)/Q(t)`` and ``tau = -1/ln k``. Per gauge: the median tau, the 10th and
    90th percentiles, the median over the lower-flow half of the recession days, and the
    Brutsaert-Nieber exponent b from an OLS fit of log(-dQ/dt) on log(Q); b = 1 is a linear
    reservoir.
  * Corridor tau: the geometric mean of the per-gauge medians of the two rain-fed gauges, South
    Prairie Cr and Newaukum Cr. Clarks Cr is excluded: it is spring-fed from beyond its surface
    basin (baseflow index 0.93, more flow than precipitation) and its recessions do not follow a
    storage-discharge relation (b = 11.7 on 2026-01..06 without the rain screen, 10.5 with it).
    The member spread is the standard
    deviation of ln(tau) over every gauge that is neither spring-fed nor regulated (the two
    rain-fed gauges and the five glacier-fed ones), so it stands for how tau varies between basins
    of the corridor.

History: the first version (2026-12-07, before the filter runs that use it) had no precipitation
screen and took the median over South Prairie, Newaukum and Clarks: tau 27.5 d, spread 0.95, the
spread set almost entirely by Clarks Cr. A hydrogeology review pointed out both problems; the
revision gives tau 28.7 d and spread 0.29. No 2025 score was looked at in either version.

    python scripts/gauge_recession_tau.py --out /data/.../recession_tau.json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAIN_GAUGES = ("12095000", "12108500")   # rain-fed, not spring-fed, not regulated: set tau
# set the member spread: the rain-fed gauges plus the glacier-fed, unregulated ones
SPREAD_GAUGES = RAIN_GAUGES + ("12092000", "12093500", "12094000", "12082500", "12096500")


def recession_days(q, min_run=5, drop=2):
    """Indices t where Q falls on t -> t+1 inside a run of >= min_run falling days, after the
    first ``drop`` days of the run. ``q`` is a 1-D array with NaN for missing days."""
    q = np.asarray(q, float)
    fall = np.zeros(len(q), bool)
    fall[:-1] = (q[1:] < q[:-1]) & np.isfinite(q[1:]) & np.isfinite(q[:-1]) & (q[1:] > 0)
    out, t = [], 0
    while t < len(q):
        if not fall[t]:
            t += 1
            continue
        s = t
        while t < len(q) and fall[t]:
            t += 1
        if t - s >= min_run:
            out.extend(range(s + drop, t))
    return np.array(out, int)


def gauge_tau(dates, q, start, end, min_run=5, drop=2, precip=None, wet_mm=1.0):
    """``precip``: optional Series of basin precipitation (mm/day) indexed by date."""
    s = pd.Series(np.asarray(q, float), index=pd.DatetimeIndex(dates)).sort_index()
    s = s.asfreq("D")
    s = s[(s.index >= start) & (s.index <= end)]
    v = s.to_numpy()
    idx = recession_days(v, min_run, drop)
    if precip is not None:
        p = precip.reindex(s.index).to_numpy()
        idx = np.array([i for i in idx if np.all(p[max(i - 2, 0):i + 2] < wet_mm)], int)
    if len(idx) < 10:
        return dict(n_days=int(len(idx)))
    k = v[idx + 1] / v[idx]
    tau = -1.0 / np.log(k)
    dq = v[idx] - v[idx + 1]
    qm = 0.5 * (v[idx] + v[idx + 1])
    b, loga = np.polyfit(np.log(qm), np.log(dq), 1)
    low = v[idx] < np.median(v[idx])
    return dict(n_days=int(len(idx)), k_median=float(np.median(k)),
                tau_median_d=float(np.median(tau)), tau_p90_d=float(np.percentile(tau, 90)),
                tau_p10_d=float(np.percentile(tau, 10)),
                tau_median_lowflow_d=float(np.median(tau[low])) if low.sum() >= 5 else None,
                b_brutsaert=float(b))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--discharge", default="data/processed/usgs_discharge_daily_corridor_2025-01_2026-06.parquet")
    ap.add_argument("--start", default="2026-01-01")
    ap.add_argument("--end", default="2026-06-30")
    ap.add_argument("--min-run", type=int, default=5)
    ap.add_argument("--drop", type=int, default=2)
    ap.add_argument("--precip", default=None,
                    help="parquet with site_no, date, precip_obs (basin-mean PRISM, mm/day), e.g. "
                         "<run>/gauge_budget/basin_fluxes_mean.parquet; turns on the rain screen")
    ap.add_argument("--wet-mm", type=float, default=1.0)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    p = Path(a.discharge)
    q = pd.read_parquet(p if p.is_absolute() else ROOT / p)
    start, end = pd.Timestamp(a.start), pd.Timestamp(a.end)
    P = None
    if a.precip:
        pp = Path(a.precip)
        P = pd.read_parquet(pp if pp.is_absolute() else ROOT / pp)
        P["site_no"] = P["site_no"].astype(str)
    rows = {}
    for g, sub in q.groupby("site_no"):
        pg = None
        if P is not None:
            pg = P[P.site_no == g].set_index(pd.DatetimeIndex(P[P.site_no == g]["date"]))["precip_obs"]
            if pg.empty:
                rows[g] = dict(name=sub["name"].iloc[0], n_days=0, note="no basin precipitation")
                continue
        r = gauge_tau(sub.date, sub.q_mm_day, start, end, a.min_run, a.drop, pg, a.wet_mm)
        r["name"] = sub["name"].iloc[0]
        r["sets_tau"] = g in RAIN_GAUGES
        r["sets_spread"] = g in SPREAD_GAUGES
        rows[g] = r
    used = [rows[g]["tau_median_d"] for g in RAIN_GAUGES if "tau_median_d" in rows.get(g, {})]
    spread = [rows[g]["tau_median_d"] for g in SPREAD_GAUGES if "tau_median_d" in rows.get(g, {})]
    res = dict(window=[a.start, a.end], min_run=a.min_run, drop=a.drop,
               rain_screen=(dict(precip=str(a.precip), wet_mm=a.wet_mm, days="t-2..t+1")
                            if a.precip else None),
               gauges=rows,
               tau_days=float(np.exp(np.mean(np.log(used)))) if used else None,
               tau_log_sigma=float(np.log(spread).std(ddof=1)) if len(spread) > 1 else None,
               gauges_tau=[g for g in RAIN_GAUGES if "tau_median_d" in rows.get(g, {})],
               gauges_spread=[g for g in SPREAD_GAUGES if "tau_median_d" in rows.get(g, {})],
               discharge=str(a.discharge),
               note="tau_days = geometric mean of the rain-fed gauges' median recession tau; "
                    "tau_log_sigma = sample SD of ln(tau) over the unregulated, not spring-fed "
                    "gauges. Produced with AI assistance (Claude Code).")
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, indent=2))
    df = pd.DataFrame(rows).T
    with pd.option_context("display.width", 200):
        print(df.to_string())
    print("tau_days", res["tau_days"], "tau_log_sigma", res["tau_log_sigma"])


if __name__ == "__main__":
    main()
