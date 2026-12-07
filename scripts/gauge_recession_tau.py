"""Recession time constant of the corridor gauges, for the water-table drainage law.

The linear-reservoir drainage law in ``src.models.water_budget`` (``drainage="linear"``) drains the
water table at ``q = S_y * H / tau``, where H is the height of the table above its drainage base.
With no recharge that gives an exponential recession, ``Q(t+1)/Q(t) = exp(-1/tau)`` per day, which
is what a river shows on a falling limb once the quick runoff has passed. This script measures it.

Method (fixed before looking at the numbers):

  * Window: 2026-01-01 to 2026-06-30 by default. The gauge score of the filter runs
    (``scripts/score_gauge_budget.py``) covers calendar 2025, including the July-September
    recession constant, so tau is not fitted on any scored day.
  * Recession days: runs of at least ``--min-run`` (5) consecutive days of falling discharge; the
    first ``--drop`` (2) days of each run are dropped as quickflow (Vogel & Kroll 1992;
    Brutsaert & Nieber 1977 style selection, hydrograph only, no precipitation screen).
  * Per day ``k = Q(t+1)/Q(t)`` and ``tau = -1/ln k``. Per gauge: the median tau, the 90th
    percentile (the slow lower envelope of -dQ/dt), and the Brutsaert-Nieber exponent b from an
    OLS fit of log(-dQ/dt) on log(Q); b = 1 is a linear reservoir.
  * Corridor tau: the median of the per-gauge medians over the gauges without glacier melt or
    regulation (South Prairie Cr, Newaukum Cr, Clarks Cr). Glacier gauges are listed, not used:
    melt holds up their recessions. The member spread is the standard deviation of ln(tau) over
    the same gauges.

    python scripts/gauge_recession_tau.py --out /data/.../recession_tau.json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAIN_GAUGES = ("12095000", "12108500", "12102078")   # no glacier, not regulated (score_gauge_budget)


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


def gauge_tau(dates, q, start, end, min_run=5, drop=2):
    s = pd.Series(np.asarray(q, float), index=pd.DatetimeIndex(dates)).sort_index()
    s = s.asfreq("D")
    s = s[(s.index >= start) & (s.index <= end)]
    v = s.to_numpy()
    idx = recession_days(v, min_run, drop)
    if len(idx) < 10:
        return dict(n_days=int(len(idx)))
    k = v[idx + 1] / v[idx]
    tau = -1.0 / np.log(k)
    dq = v[idx] - v[idx + 1]
    qm = 0.5 * (v[idx] + v[idx + 1])
    b, loga = np.polyfit(np.log(qm), np.log(dq), 1)
    return dict(n_days=int(len(idx)), k_median=float(np.median(k)),
                tau_median_d=float(np.median(tau)), tau_p90_d=float(np.percentile(tau, 90)),
                tau_p10_d=float(np.percentile(tau, 10)), b_brutsaert=float(b))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--discharge", default="data/processed/usgs_discharge_daily_corridor_2025-01_2026-06.parquet")
    ap.add_argument("--start", default="2026-01-01")
    ap.add_argument("--end", default="2026-06-30")
    ap.add_argument("--min-run", type=int, default=5)
    ap.add_argument("--drop", type=int, default=2)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    p = Path(a.discharge)
    q = pd.read_parquet(p if p.is_absolute() else ROOT / p)
    start, end = pd.Timestamp(a.start), pd.Timestamp(a.end)
    rows = {}
    for g, sub in q.groupby("site_no"):
        r = gauge_tau(sub.date, sub.q_mm_day, start, end, a.min_run, a.drop)
        r["name"] = sub["name"].iloc[0]
        r["used"] = g in RAIN_GAUGES
        rows[g] = r
    used = [rows[g]["tau_median_d"] for g in RAIN_GAUGES if "tau_median_d" in rows.get(g, {})]
    lt = np.log(used)
    res = dict(window=[a.start, a.end], min_run=a.min_run, drop=a.drop, gauges=rows,
               tau_days=float(np.exp(np.median(lt))) if used else None,
               tau_log_sigma=float(lt.std(ddof=1)) if len(used) > 1 else None,
               n_gauges_used=len(used), discharge=str(a.discharge),
               note="tau_days = median over the rain-fed gauges of each gauge's median recession "
                    "tau; tau_log_sigma = sample SD of ln(tau) over them. Produced with AI "
                    "assistance (Claude Code).")
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, indent=2))
    df = pd.DataFrame(rows).T
    with pd.option_context("display.width", 200):
        print(df.to_string())
    print("tau_days", res["tau_days"], "tau_log_sigma", res["tau_log_sigma"])


if __name__ == "__main__":
    main()
