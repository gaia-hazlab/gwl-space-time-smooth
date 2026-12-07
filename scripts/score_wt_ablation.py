"""One table for a set of soil-state runs that differ in their water-table set-up (wt0, drainage).

Each run is a directory written by ``scripts/run_soil_state_enkf.py --score-wells <held-out wells>``
and scored by ``scripts/score_gauge_budget.py --run <dir>``. The first run named is the reference;
every other run is compared with it, paired.

Held-out wells (``well_scores_members.parquet``): each member's mean water-table depth over a window
(default ``year2025``) at the well's cell, against the well's median measured depth to water
(``median_dtw_m``, positive down; mostly single readings at drilling, 1980-2025). Per run: RMSE,
bias (model minus observed; > 0 means the model table is too deep), median absolute error, CRPS of
the member ensemble, and spread-skill (RMSE over the root-mean-square member spread). Paired
differences against the reference, per well, with 95 % intervals from a bootstrap that resamples
the held-out 10 km blocks (the wells' unit of independence; a well-level bootstrap is also given,
and is too narrow wherever neighbouring wells share an error).

Gauges (``gauge_budget/scores.csv``, open loop, calendar 2025): absolute errors of the July-September
recession constant k, the baseflow index, log ratios of Aug-Sep and December mean flow and of the
annual total, and daily KGE. Paired differences per gauge, with a bootstrap over gauges and the
count of gauges that improve. Eight gauges, four of them nested in the Puyallup at Alderton: the
interval says how consistent the change is across these gauges, not how it would generalize.

In-situ soil moisture (``scores_heldout.csv``): RMSE, ubRMSE and r at the held-out stations, as a
no-harm check.

    python scripts/score_wt_ablation.py --runs i=<dir> ii=<dir> iii=<dir> iv=<dir> \\
        --wells <wells_heldout.parquet> --out <dir>
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

N_BOOT = 10_000


def crps_ensemble(x, y):
    """Empirical CRPS of ensemble ``x`` (n_members,) for observation ``y``."""
    x = np.asarray(x, float)
    return float(np.mean(np.abs(x - y)) - 0.5 * np.mean(np.abs(x[:, None] - x[None, :])))


def assimilated_wells(run_dir):
    """site_no of the wells the run's filter could assimilate (its training wells)."""
    p = Path(run_dir) / "sites.csv"
    if not p.exists():
        return set()
    s = pd.read_csv(p, dtype={"site": str})
    s = s[(s["kind"] == "well") & (s["role"] == "assimilated")]
    return {x.split(":", 1)[1] for x in s["site"]}


def well_table(run_dir, wells, window="year2025", pas="da"):
    m = pd.read_parquet(Path(run_dir) / "well_scores_members.parquet")
    m = m[(m["window"] == window) & (m["run"] == pas)]
    m["site_no"] = m["site_no"].astype(str)
    rows = []
    obs = wells.set_index("site_no")
    for site, g in m.groupby("site_no"):
        if site not in obs.index:
            continue
        x = g["wt_depth_mean"].to_numpy()
        if not np.all(np.isfinite(x)):
            continue
        y = float(obs.loc[site, "median_dtw_m"])
        rows.append(dict(site_no=site, block=int(obs.loc[site, "block"]), obs=y, mean=x.mean(),
                         spread=x.std(ddof=1), err=x.mean() - y, crps=crps_ensemble(x, y)))
    return pd.DataFrame(rows)


def well_metrics(t):
    return dict(n_wells=int(len(t)), n_blocks=int(t["block"].nunique()),
                rmse=float(np.sqrt(np.mean(t.err ** 2))), bias=float(t.err.mean()),
                median_err=float(t.err.median()), mae_median=float(t.err.abs().median()),
                crps=float(t.crps.mean()), spread_rms=float(np.sqrt(np.mean(t.spread ** 2))),
                spread_skill=float(np.sqrt(np.mean(t.err ** 2)) / np.sqrt(np.mean(t.spread ** 2))),
                model_median_depth=float(t["mean"].median()), obs_median_depth=float(t.obs.median()))


def boot_ci(stat, groups, rng, n=N_BOOT):
    """Percentile 95 % interval of ``stat(idx)`` over a bootstrap of ``groups`` (one label per
    row); rows are resampled by group."""
    labels = np.unique(groups)
    rows_of = {g: np.flatnonzero(groups == g) for g in labels}
    out = np.empty(n)
    for b in range(n):
        pick = rng.choice(labels, len(labels), replace=True)
        idx = np.concatenate([rows_of[g] for g in pick])
        out[b] = stat(idx)
    return [float(np.percentile(out, 2.5)), float(np.percentile(out, 97.5))]


def paired_wells(ref, alt, rng):
    j = ref.merge(alt, on=["site_no", "block", "obs"], suffixes=("_ref", "_alt"))
    blocks = j["block"].to_numpy()
    sites = np.arange(len(j))

    def d_rmse(idx):
        return np.sqrt(np.mean(j.err_alt.to_numpy()[idx] ** 2)) - np.sqrt(np.mean(j.err_ref.to_numpy()[idx] ** 2))

    def d_bias(idx):
        return np.mean(j.err_alt.to_numpy()[idx] - j.err_ref.to_numpy()[idx])

    def d_crps(idx):
        return np.mean(j.crps_alt.to_numpy()[idx] - j.crps_ref.to_numpy()[idx])

    def d_abs(idx):
        return np.mean(np.abs(j.err_alt.to_numpy()[idx]) - np.abs(j.err_ref.to_numpy()[idx]))

    out = {}
    for name, f in (("d_rmse", d_rmse), ("d_bias", d_bias), ("d_crps", d_crps), ("d_abs_err", d_abs)):
        out[name] = float(f(sites))
        out[name + "_ci_block"] = boot_ci(f, blocks, rng)
        out[name + "_ci_well"] = boot_ci(f, sites, rng, n=2000)
    out["n_wells"] = int(len(j))
    out["wells_abs_err_smaller"] = int((j.err_alt.abs() < j.err_ref.abs()).sum())
    # per block, so a reader can see whether one block carries the change
    pb = j.assign(d_abs=j.err_alt.abs() - j.err_ref.abs()).groupby("block").agg(
        n=("d_abs", "size"), mean_d_abs_err=("d_abs", "mean"))
    out["per_block"] = {str(k): v for k, v in pb.round(3).to_dict("index").items()}
    return out, j


GAUGE_METRICS = {
    "k_rec_abs_err": lambda s: (s.k_rec_model - s.k_rec_obs).abs(),
    "BFI_abs_err": lambda s: (s.BFI_model - s.BFI_obs).abs(),
    "augsep_abs_log_ratio": lambda s: np.log(s.Aug_Sep_Q_model / s.Aug_Sep_Q_obs).abs(),
    "dec_abs_log_ratio": lambda s: np.log(s.Dec_Q_model / s.Dec_Q_obs).abs(),
    "annual_abs_log_ratio": lambda s: np.log(s.Q_model_mm_yr / s.Q_obs_mm_yr).abs(),
    "neg_KGE_daily": lambda s: -s.KGE_daily,
}


def gauge_table(run_dir):
    s = pd.read_csv(Path(run_dir) / "gauge_budget" / "scores.csv", dtype={"site_no": str})
    t = s[["site_no", "name", "k_rec_obs", "k_rec_model", "BFI_obs", "BFI_model", "Aug_Sep_Q_obs",
           "Aug_Sep_Q_model", "Dec_Q_obs", "Dec_Q_model", "Q_obs_mm_yr", "Q_model_mm_yr",
           "KGE_daily"]].copy()
    for k, f in GAUGE_METRICS.items():
        t[k] = f(s)
    return t


def paired_gauges(ref, alt, rng):
    j = ref.merge(alt, on=["site_no", "name"], suffixes=("_ref", "_alt"))
    out = {"n_gauges": int(len(j))}
    idx_all = np.arange(len(j))
    for k in GAUGE_METRICS:
        d = (j[k + "_alt"] - j[k + "_ref"]).to_numpy()
        out[k] = dict(mean_diff=float(d.mean()), ci=boot_ci(lambda i: d[i].mean(), idx_all, rng),
                      improved=int((d < 0).sum()), per_gauge={g: float(v) for g, v in zip(j.site_no, d)})
    return out


def insitu(run_dir):
    p = Path(run_dir) / "scores_heldout.csv"
    if not p.exists() or p.stat().st_size < 10:
        return {}
    s = pd.read_csv(p)
    s = s[s["kind"] == "insitu"]
    return {r.site: dict(n=int(r.n), rmse_da=float(r.rmse_da), ubrmse_da=float(r.ubrmse_da),
                         r_da=float(r.r_da), rmse_ol=float(r.rmse_ol), ubrmse_ol=float(r.ubrmse_ol))
            for r in s.itertuples()}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", nargs="+", required=True, help="NAME=DIR, the reference first")
    ap.add_argument("--wells", required=True, help="held-out wells (wt_well_holdout.py)")
    ap.add_argument("--window", default="year2025")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    wells = pd.read_parquet(a.wells)
    wells["site_no"] = wells["site_no"].astype(str)
    runs = dict(r.split("=", 1) for r in a.runs)
    names = list(runs)
    # a held-out well that is also one of the filter's training wells is not held out
    train = set().union(*(assimilated_wells(d) for d in runs.values()))
    dropped = sorted(set(wells["site_no"]) & train)
    wells = wells[~wells["site_no"].isin(train)]
    rng = np.random.default_rng(a.seed)

    res = {"runs": runs, "window": a.window, "reference": names[0],
           "wells_dropped_as_filter_training_wells": dropped, "wells": {}, "gauges": {},
           "insitu": {}, "paired_wells": {}, "paired_gauges": {}}
    wt, gt = {}, {}
    for n, d in runs.items():
        for pas in ("da", "ol"):
            t = well_table(d, wells, a.window, pas)
            res["wells"][f"{n}_{pas}"] = well_metrics(t)
            if pas == "da":
                wt[n] = t
                t.to_csv(out / f"wells_{n}.csv", index=False)
        if (Path(d) / "gauge_budget" / "scores.csv").exists():
            gt[n] = gauge_table(d)
            gt[n].to_csv(out / f"gauges_{n}.csv", index=False)
        res["insitu"][n] = insitu(d)
    ref = names[0]
    for n in names[1:]:
        res["paired_wells"][n], j = paired_wells(wt[ref], wt[n], rng)
        j.to_csv(out / f"paired_wells_{n}_vs_{ref}.csv", index=False)
        if ref in gt and n in gt:
            res["paired_gauges"][n] = paired_gauges(gt[ref], gt[n], rng)
    res["note"] = ("wells: analysis (da) pass, mean over the window per member; err = model - "
                   "observed depth (m). Block bootstrap over held-out 10 km blocks, 10,000 draws. "
                   "Gauges: open loop, 2025; bootstrap over gauges. Produced with AI assistance "
                   "(Claude Code).")
    (out / "ablation.json").write_text(json.dumps(res, indent=2, default=float))

    # the one table
    lines = ["| run | wells RMSE (m) | bias (m) | CRPS (m) | spread-skill | "
             "k_rec mean abs err | BFI mean abs err | Aug-Sep |log ratio| | Dec |log ratio| | "
             "annual |log ratio| | in-situ ubRMSE (per station) |", "|" + "---|" * 11]
    for n in names:
        w = res["wells"][f"{n}_da"]
        g = gt.get(n)
        gs = (" | ".join(f"{g[k].mean():.3f}" for k in ("k_rec_abs_err", "BFI_abs_err",
                                                        "augsep_abs_log_ratio", "dec_abs_log_ratio",
                                                        "annual_abs_log_ratio"))
              if g is not None else " | ".join(["n/a"] * 5))
        ins = ", ".join(f"{v['ubrmse_da']:.4f}" for v in res["insitu"][n].values())
        lines.append(f"| {n} | {w['rmse']:.2f} | {w['bias']:+.2f} | {w['crps']:.2f} | "
                     f"{w['spread_skill']:.1f} | {gs} | {ins} |")
    lines += ["", "Paired differences against " + ref + " (negative = better), 95 % block-bootstrap "
              "interval for wells, gauge bootstrap for gauges:", ""]
    for n in names[1:]:
        p = res["paired_wells"][n]
        lines.append(f"- {n}: wells dRMSE {p['d_rmse']:+.2f} {fmt(p['d_rmse_ci_block'])}, "
                     f"dCRPS {p['d_crps']:+.2f} {fmt(p['d_crps_ci_block'])}, "
                     f"dbias {p['d_bias']:+.2f} {fmt(p['d_bias_ci_block'])}; "
                     f"|err| smaller at {p['wells_abs_err_smaller']}/{p['n_wells']} wells")
        if n in res["paired_gauges"]:
            pg = res["paired_gauges"][n]
            for k in GAUGE_METRICS:
                q = pg[k]
                lines.append(f"  - {k}: {q['mean_diff']:+.3f} {fmt(q['ci'], 3)}, better at "
                             f"{q['improved']}/{pg['n_gauges']} gauges")
    (out / "ablation_table.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


def fmt(ci, d=2):
    return f"[{ci[0]:+.{d}f}, {ci[1]:+.{d}f}]"


if __name__ == "__main__":
    main()
