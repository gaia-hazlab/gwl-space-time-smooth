"""Numbers quoted in docs/soil_state_reanalysis.md about the water-table ablation (2026-12-07) that
``score_wt_ablation.py`` does not write: monthly flows, rain-fed against glacier-fed gauges, tau by
flow, starting-map statistics, the members' initial offsets, error by well depth and the
representativeness error of single wells. One JSON, so every number in the doc has a source.

    python scripts/wt_ablation_diagnostics.py --runs <runs> --split <wells_split> \
        --ablation <ablation> --out <dir>/doc_numbers.json

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.gauge_recession_tau import RAIN_GAUGES, recession_days  # noqa: E402

GLACIER = ("12082500", "12092000", "12093500", "12094000")     # Nisqually, Electron, Orting, Carbon
MIXED = ("12096500",)                                          # Alderton: glacier-fed and rain-fed
RUNS = {"i": "i_current", "ii": "ii_wt0", "iii": "iii_drain", "iv": "iv_both"}
BBOX = [-2000000, 2900000, -1925000, 2985000]
MANIFEST = "data/processed/soil_state_inputs.json"


def _scores(runs, r):
    return pd.read_csv(Path(runs) / RUNS[r] / "gauge_budget" / "scores.csv", dtype={"site_no": str}).set_index("site_no")


def gauges(runs, discharge):
    out = {}
    q = pd.read_parquet(discharge)
    q["site_no"] = q.site_no.astype(str)
    q["date"] = pd.to_datetime(q.date)
    # monthly means 2025: observed, and model flow, baseflow and recharge of (i) and (iv)
    fl = {}
    for r in ("i", "iv"):
        b = pd.read_parquet(Path(runs) / RUNS[r] / "gauge_budget" / "basin_fluxes_mean.parquet")
        b["site_no"] = b.site_no.astype(str)
        b["date"] = pd.to_datetime(b.date)
        fl[r] = b
    mon = {}
    for g in RAIN_GAUGES + GLACIER + MIXED:
        o = q[q.site_no == g].set_index("date").sort_index().q_mm_day.loc["2025-01-01":"2025-12-31"]
        d = {"obs_Q": o.resample("MS").mean()}
        for r, b in fl.items():
            bb = b[b.site_no == g].set_index("date").sort_index().loc["2025-01-01":"2025-12-31"]
            d[f"{r}_Q"] = bb.q_model.resample("MS").mean()
            d[f"{r}_baseflow"] = bb.baseflow.resample("MS").mean()
            d[f"{r}_recharge"] = bb.recharge.resample("MS").mean()
        mon[g] = {k: [round(float(x), 3) for x in v.to_numpy()] for k, v in d.items()}
    out["monthly_2025_mm_day"] = mon
    # |ln(model/obs)| by gauge group
    grp = {}
    for r in RUNS:
        s = _scores(runs, r)
        a = np.log(s.Aug_Sep_Q_model / s.Aug_Sep_Q_obs).abs()
        an = np.log(s.Q_model_mm_yr / s.Q_obs_mm_yr).abs()
        grp[r] = {"augsep_rain": float(a[list(RAIN_GAUGES)].mean()),
                  "augsep_rain_by_gauge": a[list(RAIN_GAUGES)].round(3).to_dict(),
                  "augsep_glacier": float(a[list(GLACIER)].mean()),
                  "augsep_glacier_and_alderton": float(a[list(GLACIER + MIXED)].mean()),
                  "annual_rain": float(an[list(RAIN_GAUGES)].mean()),
                  "annual_glacier": float(an[list(GLACIER)].mean()),
                  "r_daily": s.r_daily.round(3).to_dict(), "r_log_daily": s.r_log_daily.round(3).to_dict(),
                  "dec_ratio": (s.Dec_Q_model / s.Dec_Q_obs).round(3).to_dict(),
                  "augsep_ratio": (s.Aug_Sep_Q_model / s.Aug_Sep_Q_obs).round(3).to_dict(),
                  "recharge_minus_baseflow_mm": (s.recharge_model_mm_yr - s.BF_model_mm_yr).round(1).to_dict()}
    out["gauge_groups"] = grp
    s3, s4 = _scores(runs, "iii"), _scores(runs, "iv")
    num = s3.select_dtypes("number").columns
    rel = ((s3[num] - s4[num]).abs() / s4[num].abs().replace(0, np.nan)).max()
    out["iii_vs_iv_max_rel_diff"] = {k: float(v) for k, v in rel.sort_values(ascending=False).head(5).items()}
    return out


def tau_by_flow(discharge, precip):
    q = pd.read_parquet(discharge)
    q["site_no"] = q.site_no.astype(str)
    P = pd.read_parquet(precip)
    P["site_no"] = P.site_no.astype(str)
    res = {}
    for g in RAIN_GAUGES:
        sub = q[q.site_no == g]
        s = pd.Series(sub.q_mm_day.values, index=pd.DatetimeIndex(sub.date)).sort_index().asfreq("D")
        s = s[(s.index >= "2026-01-01") & (s.index <= "2026-06-30")]
        pg = P[P.site_no == g]
        pg = pd.Series(pg.precip_obs.values, index=pd.DatetimeIndex(pg.date)).reindex(s.index).to_numpy()
        v = s.to_numpy()
        idx = np.array([i for i in recession_days(v) if np.all(pg[max(i - 2, 0):i + 2] < 1.0)], int)
        tau, qq = -1 / np.log(v[idx + 1] / v[idx]), v[idx]
        res[g] = {f"{lo}-{hi} mm/d": dict(n=int(((qq >= lo) & (qq < hi)).sum()),
                                          median_tau_d=float(np.median(tau[(qq >= lo) & (qq < hi)])))
                  for lo, hi in ((0, 1), (1, 2), (2, 4), (4, 100)) if ((qq >= lo) & (qq < hi)).any()}
        res[g]["min_flow_on_recession_days"] = float(qq.min())
    return res


def maps(split, full_map):
    from scripts.soil_state_inputs import load_inputs
    out = {}
    W = {}
    for name, z in (("terrain", None), ("train_map", str(Path(split) / "baseline_train_90m.zarr")),
                    ("full_map", full_map)):
        inp = load_inputs(MANIFEST, "2025-01-01", "2025-01-02", bbox=BBOX, smap=False, wt0_zarr=z)
        v = inp.valid
        hill = v & (inp.hand > 20)
        W[name] = inp.wt0
        out[name] = dict(valid_cells=int(v.sum()), share_hand_le_wt0=float((inp.hand[v] <= inp.wt0[v]).mean()),
                         wt0_min=float(inp.wt0[v].min()), wt0_median=float(np.median(inp.wt0[v])),
                         hill_cells=int(hill.sum()),
                         hill_wt0_p5_p50_p95=[float(x) for x in np.percentile(inp.wt0[hill], [5, 50, 95])])
    v = inp.valid
    d = W["train_map"][v] - W["full_map"][v]
    out["train_minus_full"] = dict(median=float(np.median(d)), p5=float(np.percentile(d, 5)),
                                   p95=float(np.percentile(d, 95)))
    return out


def offsets():
    """The 16 initial water-table offsets of the runs (seed 0): one number per member."""
    from scripts.soil_state_inputs import load_inputs
    from scripts.run_soil_state_enkf import make_constants
    from src.models.soil_state_enkf import FilterConfig, PerturbationSpec, SoilStateEnKF
    inp = load_inputs(MANIFEST, "2025-01-01", "2025-01-02", bbox=BBOX, smap=False)
    c = make_constants(inp, None)
    f = SoilStateEnKF(c, inp.valid, inp.res, inp.x0, inp.y0, FilterConfig(n_members=16), PerturbationSpec(seed=0))
    v = inp.valid
    off = np.array([-np.nanmedian(f.h[m][v]) for m in range(16)])
    above = np.array([(f.h[m][v] > np.broadcast_to(c.wt0, f.shape)[v]).mean() for m in range(16)])
    return dict(depth_offset_m=off.round(3).tolist(), mean=float(off.mean()), sd=float(off.std(ddof=1)),
                share_cells_drawn_above_ground=above.round(4).tolist())


def wells(runs, split, ablation):
    out = {}
    h = pd.read_parquet(Path(split) / "wells_heldout.parquet")
    h["site_no"] = h.site_no.astype(str)
    tr = pd.read_parquet(Path(split) / "wells_train.parquet")
    # error by well depth (total depth of the well, m)
    cls = pd.cut(h.set_index("site_no").well_depth, [0, 10, 20, 30.01])
    for r in RUNS:
        t = pd.read_csv(Path(ablation) / f"wells_{r}.csv", dtype={"site_no": str})
        t["cls"] = cls.reindex(t.site_no).astype(str).to_numpy()
        out.setdefault("by_well_depth", {})[r] = {
            k: dict(n=int(len(g)), bias=float(g.err.mean()), rmse=float(np.sqrt(np.mean(g.err ** 2))),
                    obs_median=float(g.obs.median())) for k, g in t.groupby("cls")}
    # open-loop member-wells above ground, by member
    for r in ("i", "ii"):
        m = pd.read_parquet(Path(runs) / RUNS[r] / "well_scores_members.parquet")
        m = m[(m.window == "year2025") & (m.run == "ol")]
        neg = m[m.wt_depth_mean < 0]
        out.setdefault("above_ground_ol", {})[r] = dict(n=int(len(neg)), of=int(len(m)),
                                                        by_member=neg.groupby("member").size().to_dict(),
                                                        min_depth=float(neg.wt_depth_mean.min()) if len(neg) else None)
    # representativeness: half the mean squared difference of median depths at wells < 500 m apart
    allw = pd.concat([h, tr], ignore_index=True)
    xy = allw[["x", "y"]].to_numpy()
    pairs = np.array(sorted(cKDTree(xy).query_pairs(500.0)))
    dd = allw.median_dtw_m.to_numpy()
    srep2 = 0.5 * np.mean((dd[pairs[:, 0]] - dd[pairs[:, 1]]) ** 2)
    ab = json.loads((Path(ablation) / "ablation.json").read_text())
    out["representativeness"] = dict(n_pairs=int(len(pairs)), sigma_rep_m=float(np.sqrt(srep2)),
                                     spread_skill_target={r: float(np.sqrt(1 + srep2 / ab["wells"][f"{r}_da"]["spread_rms"] ** 2))
                                                          for r in RUNS})
    dist, _ = cKDTree(tr[["x", "y"]].to_numpy()).query(h[["x", "y"]].to_numpy())
    out["nearest_train_well_m"] = dict(median=float(np.median(dist)), n_lt_1km=int((dist < 1000).sum()),
                                       n_lt_500m=int((dist < 500).sum()), n=int(len(dist)))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", required=True)
    ap.add_argument("--split", required=True)
    ap.add_argument("--ablation", required=True)
    ap.add_argument("--full-map", default="data/processed/baseline_wt_corridor_90m.zarr")
    ap.add_argument("--discharge", default="data/processed/usgs_discharge_daily_corridor_2025-01_2026-06.parquet")
    ap.add_argument("--precip", default="data/processed/soil_state_enkf/cal2025_nosmap/gauge_budget/basin_fluxes_mean.parquet")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    res = {"gauges": gauges(a.runs, a.discharge), "tau_by_flow": tau_by_flow(a.discharge, a.precip),
           "maps": maps(a.split, a.full_map), "initial_offsets": offsets(),
           "wells": wells(a.runs, a.split, a.ablation),
           "note": "Produced with AI assistance (Claude Code)."}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, indent=1, default=float))
    print(json.dumps(res, indent=1, default=float)[:200])


if __name__ == "__main__":
    main()
