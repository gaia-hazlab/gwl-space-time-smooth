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
from scipy import stats

N_BOOT = 10_000


def crps_ensemble(x, y):
    """Empirical CRPS of ensemble ``x`` (n_members,) for observation ``y``."""
    x = np.asarray(x, float)
    return float(np.mean(np.abs(x - y)) - 0.5 * np.mean(np.abs(x[:, None] - x[None, :])))


def assimilated_wells(run_dir):
    """site_no of the wells the run's filter could assimilate (its training wells)."""
    p = Path(run_dir) / "sites.csv"
    if not p.exists() or p.stat().st_size < 10:
        return set()
    s = pd.read_csv(p, dtype={"site": str})
    s = s[(s["kind"] == "well") & (s["role"] == "assimilated")]
    return {x.split(":", 1)[1] for x in s["site"]}


def well_table(run_dir, wells, window="year2025", pas="da"):
    m = pd.read_parquet(Path(run_dir) / "well_scores_members.parquet")
    if window not in set(m["window"]):
        raise SystemExit(f"{run_dir}: no window {window!r} in well_scores_members.parquet "
                         f"(has {sorted(set(m['window']))})")
    m = m[(m["window"] == window) & (m["run"] == pas)].copy()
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


def dry_season_drop(run_dir, wells, pas="da", wet="year2025", dry="augsep2025"):
    """Median over wells of the ensemble-mean depth in the dry window minus that over the year (m;
    > 0: the table is deeper in late summer). A proxy for the seasonal amplitude of the model."""
    m = pd.read_parquet(Path(run_dir) / "well_scores_members.parquet")
    m = m[(m["run"] == pas) & m["site_no"].astype(str).isin(set(wells["site_no"]))]
    e = m.groupby(["window", "site_no"])["wt_depth_mean"].mean().unstack(0)
    if wet not in e or dry not in e:
        return None
    d = (e[dry] - e[wet]).dropna()
    return dict(median=float(d.median()), p10=float(d.quantile(0.1)), p90=float(d.quantile(0.9)),
                n=int(len(d)))


def basin_extras(run_dir, s0="2025-01-01", s1="2025-12-31"):
    """Per gauge basin, mm/yr over the score year of capillary rise and return flow, when the
    gauge scorer kept them."""
    p = Path(run_dir) / "gauge_budget" / "basin_fluxes_mean.parquet"
    if not p.exists():
        return {}
    m = pd.read_parquet(p)
    m = m[(m["date"] >= s0) & (m["date"] <= s1)]
    cols = [c for c in ("cap_rise", "exfiltration", "baseflow", "recharge") if c in m]
    yrs = m["date"].nunique() / 365.25
    return {g: {c: float(v) for c, v in (sub[cols].sum() / yrs).items()}
            for g, sub in m.groupby("site_no")}


def static_map_errors(maps, wells, bbox, manifest="data/processed/soil_state_inputs.json"):
    """Starting depth alone (no model) at the wells: {name: DataFrame(site_no, block, obs, err)}.
    ``maps`` is {name: zarr path or "terrain" for the default TOPMODEL start}."""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts.run_soil_state_enkf import site_cells
    from scripts.soil_state_inputs import load_inputs
    out = {}
    for name, path in maps.items():
        inp = load_inputs(manifest, "2025-01-01", "2025-01-02", bbox=bbox, smap=False,
                          wt0_zarr=None if path == "terrain" else path)
        c = site_cells(inp, wells).to_numpy()
        ok = c >= 0
        hand = inp.hand.ravel()[c[ok]]
        wt0 = inp.wt0.ravel()[c[ok]]
        out[name] = pd.DataFrame({"site_no": wells["site_no"].to_numpy()[ok],
                                  "block": wells["block"].to_numpy()[ok],
                                  "obs": wells["median_dtw_m"].to_numpy()[ok],
                                  "err": wt0 - wells["median_dtw_m"].to_numpy()[ok],
                                  "hand_le_wt0": hand <= wt0})
    return out


def well_metrics(t):
    return dict(n_wells=int(len(t)), n_blocks=int(t["block"].nunique()),
                rmse=float(np.sqrt(np.mean(t.err ** 2))), bias=float(t.err.mean()),
                median_err=float(t.err.median()), mae_median=float(t.err.abs().median()),
                crps=float(t.crps.mean()), spread_rms=float(np.sqrt(np.mean(t.spread ** 2))),
                spread_skill=float(np.sqrt(np.mean(t.err ** 2)) / np.sqrt(np.mean(t.spread ** 2))),
                # the error left after removing the mean bias, and how well the run ranks the wells
                crmse=float(t.err.std(ddof=0)), corr=float(np.corrcoef(t["mean"], t.obs)[0, 1]),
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
    return [float(np.nanpercentile(out, 2.5)), float(np.nanpercentile(out, 97.5))]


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

    def d_crmse(idx):
        return j.err_alt.to_numpy()[idx].std() - j.err_ref.to_numpy()[idx].std()

    def d_corr(idx):
        o = j.obs.to_numpy()[idx]                    # model depth = observed depth + error
        return (np.corrcoef(o + j.err_alt.to_numpy()[idx], o)[0, 1]
                - np.corrcoef(o + j.err_ref.to_numpy()[idx], o)[0, 1])

    out = {}
    for name, f in (("d_rmse", d_rmse), ("d_bias", d_bias), ("d_crps", d_crps), ("d_abs_err", d_abs),
                    ("d_crmse", d_crmse), ("d_corr", d_corr)):
        out[name] = float(f(sites))
        out[name + "_ci_block"] = boot_ci(f, blocks, rng)
        out[name + "_ci_well"] = boot_ci(f, sites, rng, n=2000)
        out[name + "_ci_jackknife"] = jackknife_ci(f, blocks)
    out["n_wells"] = int(len(j))
    out["wells_abs_err_smaller"] = int((j.err_alt.abs() < j.err_ref.abs()).sum())
    # per block, so a reader can see whether one block carries the change
    pb = j.assign(d_abs=j.err_alt.abs() - j.err_ref.abs()).groupby("block").agg(
        n=("d_abs", "size"), mean_d_abs_err=("d_abs", "mean"))
    out["per_block"] = {str(k): v for k, v in pb.round(3).to_dict("index").items()}
    nb, k = int((pb.mean_d_abs_err < 0).sum()), len(pb)
    out["blocks_abs_err_smaller"] = nb
    out["sign_test_p_blocks"] = float(stats.binomtest(nb, k, 0.5).pvalue) if k else None
    return out, j


def jackknife_ci(stat, groups, level=0.95):
    """Delete-one-group jackknife interval with k-1 degrees of freedom, followed by the smallest and
    largest leave-one-group-out value: [lo, hi, loo_min, loo_max]. A percentile bootstrap over a
    handful of clusters runs narrow; this is the cruder, wider check."""
    g = np.unique(groups)
    k = len(g)
    if k < 3:
        return None
    th = np.array([stat(np.flatnonzero(groups != b)) for b in g])
    se = np.sqrt((k - 1) / k * np.sum((th - th.mean()) ** 2))
    full = stat(np.arange(len(groups)))
    t = stats.t.ppf(0.5 + level / 2, k - 1)
    return [float(full - t * se), float(full + t * se), float(th.min()), float(th.max())]


GAUGE_METRICS = {
    "k_rec_abs_err": lambda s: (s.k_rec_model - s.k_rec_obs).abs(),
    # Lyne-Hollick on model flow against Lyne-Hollick on observed flow: the same separation on both
    # sides. The model's own baseflow component (BFI_model) is not comparable across the laws,
    # because the linear law moves return flow from baseflow to runoff.
    "BFI_abs_err": lambda s: (s.BFI_model_filter - s.BFI_obs).abs(),
    # the model's own baseflow component against the separated observed baseflow, for comparison
    "BFI_component_abs_err": lambda s: (s.BFI_model - s.BFI_obs).abs(),
    "augsep_abs_log_ratio": lambda s: np.log(s.Aug_Sep_Q_model / s.Aug_Sep_Q_obs).abs(),
    "dec_abs_log_ratio": lambda s: np.log(s.Dec_Q_model / s.Dec_Q_obs).abs(),
    "annual_abs_log_ratio": lambda s: np.log(s.Q_model_mm_yr / s.Q_obs_mm_yr).abs(),
    "neg_KGE_daily": lambda s: -s.KGE_daily,
    "neg_r_daily": lambda s: -s.r_daily,
    "neg_r_log_daily": lambda s: -s.r_log_daily,
}


def gauge_table(run_dir):
    s = pd.read_csv(Path(run_dir) / "gauge_budget" / "scores.csv", dtype={"site_no": str})
    t = s[["site_no", "name", "k_rec_obs", "k_rec_model", "BFI_obs", "BFI_model", "BFI_model_filter",
           "Aug_Sep_Q_obs",
           "Aug_Sep_Q_model", "Dec_Q_obs", "Dec_Q_model", "Q_obs_mm_yr", "Q_model_mm_yr",
           "KGE_daily", "r_daily", "r_log_daily"]].copy()
    for k, f in GAUGE_METRICS.items():
        t[k] = f(s)
    return t


def paired_gauges(ref, alt, rng):
    j = ref.merge(alt, on=["site_no", "name"], suffixes=("_ref", "_alt"))
    out = {"n_gauges": int(len(j))}
    for k in GAUGE_METRICS:
        d = (j[k + "_alt"] - j[k + "_ref"]).to_numpy()
        dd = d[np.isfinite(d)]          # a gauge with no recession constant or zero flow is left out
        out[k] = dict(n=int(len(dd)), mean_diff=float(dd.mean()) if len(dd) else None,
                      ci=(boot_ci(lambda i: dd[i].mean(), np.arange(len(dd)), rng) if len(dd) > 1
                          else None),
                      improved=int((dd < 0).sum()),
                      per_gauge={g: (float(v) if np.isfinite(v) else None) for g, v in zip(j.site_no, d)})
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
    ap.add_argument("--static-maps", nargs="*", default=[],
                    help="NAME=ZARR (or NAME=terrain): score these starting maps alone at the wells")
    ap.add_argument("--bbox", type=float, nargs=4, default=None,
                    help="grid box for --static-maps; default: bbox_5070 of the reference run")
    ap.add_argument("--train-wells", default=None,
                    help="map-building wells; their median depth is scored as a constant")
    ap.add_argument("--exclude-near-train-m", type=float, default=0.0,
                    help="drop held-out wells closer than this to any map-building well "
                         "(needs --train-wells); a check on how much the score owes to neighbours")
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
    if a.exclude_near_train_m > 0:
        if not a.train_wells:
            raise SystemExit("--exclude-near-train-m needs --train-wells")
        tw = pd.read_parquet(a.train_wells)
        from scipy.spatial import cKDTree
        dist, _ = cKDTree(tw[["x", "y"]].to_numpy()).query(wells[["x", "y"]].to_numpy())
        wells = wells[dist >= a.exclude_near_train_m]
    rng = np.random.default_rng(a.seed)

    res = {"runs": runs, "window": a.window, "reference": names[0],
           "wells_dropped_as_filter_training_wells": dropped,
           "exclude_near_train_m": a.exclude_near_train_m, "n_wells_scored": int(len(wells)),
           "wells": {}, "gauges": {},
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
        res.setdefault("dry_season_drop_m", {})[n] = dry_season_drop(d, wells)
        res.setdefault("basin_mm_yr", {})[n] = basin_extras(d)
    ref = names[0]
    for n in names[1:]:
        res["paired_wells"][n], j = paired_wells(wt[ref], wt[n], rng)
        j.to_csv(out / f"paired_wells_{n}_vs_{ref}.csv", index=False)
        if ref in gt and n in gt:
            res["paired_gauges"][n] = paired_gauges(gt[ref], gt[n], rng)
    if a.static_maps:
        bbox = a.bbox
        if bbox is None:
            bbox = json.loads((Path(runs[ref]) / "summary.json").read_text()).get("bbox_5070")
            if bbox is None:
                raise SystemExit("--static-maps needs --bbox: the reference run has no bbox_5070")
        res["static_maps_bbox"] = list(bbox)
        st = static_map_errors(dict(m.split("=", 1) for m in a.static_maps), wells, bbox)
        res["static_maps"] = {}
        for n, t in st.items():
            e = t["err"].to_numpy()
            res["static_maps"][n] = dict(n_wells=int(len(t)), rmse=float(np.sqrt(np.mean(e ** 2))),
                                         bias=float(e.mean()), median_err=float(np.median(e)),
                                         mae_median=float(np.median(np.abs(e))), crmse=float(e.std()),
                                         corr=float(np.corrcoef(t["obs"] + t["err"], t["obs"])[0, 1]),
                                         frac_wells_hand_le_wt0=float(t["hand_le_wt0"].mean()))
    if a.train_wells and a.static_maps and "terrain" in [m.split("=", 1)[1] for m in a.static_maps]:
        # the terrain rule shifted by its mean error at the map-building wells: a level fitted on
        # the training wells, with no other information from them
        tw = pd.read_parquet(a.train_wells)
        tw["site_no"] = tw["site_no"].astype(str)
        et = static_map_errors({"terrain": "terrain"}, tw, bbox)["terrain"]["err"].to_numpy()
        n_terr = [m.split("=", 1)[0] for m in a.static_maps if m.split("=", 1)[1] == "terrain"][0]
        e = st[n_terr]["err"].to_numpy() - et.mean()
        res["static_maps"]["terrain_plus_train_offset"] = dict(
            offset_m=float(-et.mean()), n_wells=int(len(e)), rmse=float(np.sqrt(np.mean(e ** 2))),
            bias=float(e.mean()), median_err=float(np.median(e)), mae_median=float(np.median(np.abs(e))),
            crmse=float(e.std()), corr=res["static_maps"][n_terr]["corr"],
            frac_wells_hand_le_wt0=float("nan"))
    if a.train_wells:
        # error by distance from each held-out well to the nearest map-building well
        from scipy.spatial import cKDTree
        tw = pd.read_parquet(a.train_wells)
        dist, _ = cKDTree(tw[["x", "y"]].to_numpy()).query(wells[["x", "y"]].to_numpy())
        dcls = pd.Series(pd.cut(dist, [0, 1000, 3000, np.inf], right=False,
                                labels=["<1 km", "1-3 km", ">=3 km"]), index=wells["site_no"].to_numpy())
        tabs = {f"{n}_da": wt[n] for n in names}
        if a.static_maps:
            tabs.update({f"map_{n}": t for n, t in st.items()})
        res["by_distance_to_train"] = {}
        for n, t in tabs.items():
            c = dcls.reindex(t["site_no"].to_numpy()).to_numpy()
            res["by_distance_to_train"][n] = {
                str(k): dict(n=int((c == k).sum()), rmse=float(np.sqrt(np.mean(t["err"].to_numpy()[c == k] ** 2))),
                             bias=float(t["err"].to_numpy()[c == k].mean()))
                for k in ["<1 km", "1-3 km", ">=3 km"] if (c == k).sum()}
        k = float(pd.read_parquet(a.train_wells)["median_dtw_m"].median())
        e = k - wells["median_dtw_m"].to_numpy()
        res["constant_train_median"] = dict(value_m=k, rmse=float(np.sqrt(np.mean(e ** 2))),
                                            bias=float(e.mean()), crmse=float(e.std()))
    res["note"] = ("wells: analysis (da) pass, mean over the window per member; err = model - "
                   "observed depth (m). Block bootstrap over held-out 10 km blocks, 10,000 draws. "
                   "Gauges: open loop, 2025; bootstrap over gauges. Produced with AI assistance "
                   "(Claude Code).")
    (out / "ablation.json").write_text(json.dumps(res, indent=2, default=float))

    # the one table
    lines = ["| run | wells RMSE (m) | bias (m) | CRMSE (m) | r | CRPS (m) | spread-skill | "
             "k_rec mean abs err | BFI (Lyne-Hollick) mean abs err | Aug-Sep mean abs log ratio | "
             "Dec mean abs log ratio | annual mean abs log ratio | in-situ ubRMSE (per station) |", "|" + "---|" * 13]
    for n in names:
        w = res["wells"][f"{n}_da"]
        g = gt.get(n)
        gs = (" | ".join(f"{g[k].mean():.{4 if k == 'k_rec_abs_err' else 3}f}" for k in ("k_rec_abs_err", "BFI_abs_err",
                                                        "augsep_abs_log_ratio", "dec_abs_log_ratio",
                                                        "annual_abs_log_ratio"))
              if g is not None else " | ".join(["n/a"] * 5))
        ins = ", ".join(f"{v['ubrmse_da']:.4f}" for v in res["insitu"][n].values())
        lines.append(f"| {n} | {w['rmse']:.2f} | {w['bias']:+.2f} | {w['crmse']:.2f} | {w['corr']:.3f} | "
                     f"{w['crps']:.2f} | {w['spread_skill']:.1f} | {gs} | {ins} |")
    lines += ["", "Paired differences against " + ref + " (negative = better), 95 % block-bootstrap "
              "interval for wells, gauge bootstrap for gauges:", ""]
    for n in names[1:]:
        p = res["paired_wells"][n]
        lines.append(f"- {n}: wells dRMSE {p['d_rmse']:+.2f} {fmt(p['d_rmse_ci_block'])}, "
                     f"dCRPS {p['d_crps']:+.2f} {fmt(p['d_crps_ci_block'])}, "
                     f"dbias {p['d_bias']:+.2f} {fmt(p['d_bias_ci_block'])}; "
                     f"|err| smaller at {p['wells_abs_err_smaller']}/{p['n_wells']} wells")
        lines.append(f"  - bias removed: dCRMSE {p['d_crmse']:+.2f} {fmt(p['d_crmse_ci_block'])}; "
                     f"correlation with observed depth {p['d_corr']:+.3f} {fmt(p['d_corr_ci_block'], 3)}")
        if p.get("d_rmse_ci_jackknife"):
            lines.append(f"  - block jackknife (k-1 df): dRMSE {fmt(p['d_rmse_ci_jackknife'])}, dCRPS "
                         f"{fmt(p['d_crps_ci_jackknife'])}; mean |err| smaller in "
                         f"{p['blocks_abs_err_smaller']}/{len(p['per_block'])} blocks "
                         f"(sign test p = {p['sign_test_p_blocks']:.3f})")
        if n in res["paired_gauges"]:
            pg = res["paired_gauges"][n]
            for k in GAUGE_METRICS:
                q = pg[k]
                if q["ci"] is None:
                    lines.append(f"  - {k}: n/a ({q['n']} gauges with a value)")
                    continue
                dg = 4 if k == "k_rec_abs_err" else 3      # k_rec is a daily ratio near 1
                lines.append(f"  - {k}: {q['mean_diff']:+.{dg}f} {fmt(q['ci'], dg)}, better at "
                             f"{q['improved']}/{q['n']} gauges")
    if "static_maps" in res:
        lines += ["", "Starting depth alone, no model, at the same wells:", ""]
        for n, v in res["static_maps"].items():
            extra = (f", offset {v['offset_m']:+.2f} m fitted on the map-building wells" if "offset_m" in v
                     else f", {100 * v['frac_wells_hand_le_wt0']:.0f}% of wells in cells with HAND <= wt0")
            lines.append(f"- {n}: RMSE {v['rmse']:.2f} m, bias {v['bias']:+.2f} m, CRMSE {v['crmse']:.2f} m, "
                         f"r {v['corr']:.3f}{extra}")
    if "constant_train_median" in res:
        v = res["constant_train_median"]
        lines.append(f"- constant {v['value_m']:.2f} m (median of the map-building wells): "
                     f"RMSE {v['rmse']:.2f} m, bias {v['bias']:+.2f} m, CRMSE {v['crmse']:.2f} m")
    (out / "ablation_table.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


def fmt(ci, d=2):
    return f"[{ci[0]:+.{d}f}, {ci[1]:+.{d}f}]"


if __name__ == "__main__":
    main()
