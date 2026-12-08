"""Leave-one-block-out check of the well-based water-table map against simpler starts.

The ablation of 2026-12-07 scores the starting maps on the wells of 10 held-out 10 km blocks, which
sit in a few touching clumps. This script uses every block instead. For each of the 10 km blocks of
the shallow corridor wells, it refits the map's random forest on the other blocks
(``src.models.baseline_wt_domain``: same covariates, same forest, same confidence blend with the
TOPMODEL prior) and predicts the left-out wells. It does the same for three simpler starts:

  * ``constant``: the median depth of the other blocks' wells;
  * ``constant_mean``: their mean depth, which, unlike the median, carries no bias by construction;
  * ``terrain``: the filter's default start (TOPMODEL spread around 5 m, ``soil_state_inputs``);
  * ``terrain_offset``: the terrain start shifted by its mean error on the other blocks' wells.

It writes per-well predictions and, per method, RMSE, bias, the RMSE with the bias removed and the
correlation with observed depth. Each difference against the map comes with a 95% bootstrap over the
blocks and a delete-one-block jackknife. Only the map's prediction at the wells is rebuilt, not the
grid.

    python scripts/wt_map_block_cv.py --out <dir>

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from pyproj import Transformer
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config.domain import DOMAIN  # noqa: E402
from src.models import baseline_wt_domain as bw  # noqa: E402
from scripts.score_wt_ablation import boot_ci, jackknife_ci  # noqa: E402

METHODS = ("map", "rf_only", "constant", "constant_mean", "terrain", "terrain_offset")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--wells", default="data/processed/well_baseline_corridor/sites_shallow_for_baseline.parquet")
    ap.add_argument("--bbox", type=float, nargs=4, default=[-2000000, 2900000, -1925000, 2985000],
                    help="filter box for the terrain start")
    ap.add_argument("--n-jobs", type=int, default=16)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    from sklearn.ensemble import RandomForestRegressor
    from scripts.soil_state_inputs import load_inputs
    from scripts.run_soil_state_enkf import site_cells

    # wells and covariates, exactly as the map builds them
    tmpl, grids = bw._grid()
    rows, cols = tmpl.shape
    x0, y0, x1, y1 = DOMAIN.bounds()
    w = pd.read_parquet(a.wells).dropna(subset=["median_dtw_m"])
    w = w[w.median_dtw_m > 0]
    wx, wy = Transformer.from_crs("EPSG:4326", DOMAIN.crs, always_xy=True).transform(w.lon.values, w.lat.values)
    ix = ((wx - x0) / DOMAIN.res_m).astype(int)
    iy = ((y1 - wy) / DOMAIN.res_m).astype(int)
    keep = (ix >= 0) & (ix < cols) & (iy >= 0) & (iy < rows)
    w, ix, iy, wx, wy = w[keep].copy(), ix[keep], iy[keep], wx[keep], wy[keep]
    X = np.column_stack([grids[f][iy, ix] for f in bw.FEATURES])
    good = np.isfinite(X).all(axis=1)
    w, X, wx, wy = w[good].copy(), X[good], wx[good], wy[good]
    w["x"], w["y"] = wx, wy
    y = w.median_dtw_m.to_numpy()
    block = (np.floor(wx / 10000.0) * 1000 + np.floor(wy / 10000.0)).astype(int)
    twi_mean = float(np.nanmean(grids["twi"]))
    twi_w = X[:, bw.FEATURES.index("twi")]

    # the filter's default start at each well
    inp = load_inputs("data/processed/soil_state_inputs.json", "2025-01-01", "2025-01-02", bbox=a.bbox, smap=False)
    cells = site_cells(inp, w.assign(kind="well")).to_numpy()
    terr = np.where(cells >= 0, inp.wt0.ravel()[np.clip(cells, 0, None)], np.nan)

    kw = dict(bw.RF_KWARGS, n_jobs=a.n_jobs)
    pred = {m: np.full(len(y), np.nan) for m in METHODS}
    for b in np.unique(block):
        te, tr = block == b, block != b
        rf = RandomForestRegressor(**kw).fit(X[tr], y[tr])
        p_rf = rf.predict(X[te])
        mu, sig = X[tr].mean(0), X[tr].std(0) + 1e-9
        Xs, Ts = (X[tr] - mu) / sig, (X[te] - mu) / sig
        tree = cKDTree(Xs)
        dist, _ = tree.query(Ts, k=1)
        d_ref = np.percentile(tree.query(Xs, k=2)[0][:, 1], 90)
        conf = np.clip(1.0 / (1.0 + (dist / max(d_ref, 1e-6)) ** 2), 0.0, 1.0)
        prior = np.clip(float(np.median(y[tr])) - bw.TOPMODEL_M * (twi_w[te] - twi_mean), 0.5, 120.0)
        pred["rf_only"][te] = p_rf
        pred["map"][te] = conf * p_rf + (1 - conf) * prior
        pred["constant"][te] = np.median(y[tr])
        pred["constant_mean"][te] = np.mean(y[tr])
        pred["terrain"][te] = terr[te]
        ok = tr & np.isfinite(terr)
        pred["terrain_offset"][te] = terr[te] + np.mean(y[ok] - terr[ok])

    ok = np.isfinite(pred["terrain"])
    df = pd.DataFrame({"site_no": w.site_no.astype(str).to_numpy(), "block": block, "obs": y,
                       **{m: pred[m] for m in METHODS}})[ok]
    df.to_csv(out / "block_cv_predictions.csv", index=False)

    g = df["block"].to_numpy()
    o = df["obs"].to_numpy()
    rng = np.random.default_rng(a.seed)
    res = {"n_wells": int(len(df)), "n_blocks": int(len(np.unique(g))), "methods": {}, "vs_map": {}}
    for m in METHODS:
        e = df[m].to_numpy() - o
        res["methods"][m] = dict(rmse=float(np.sqrt(np.mean(e ** 2))), bias=float(e.mean()),
                                 crmse=float(e.std()), corr=float(np.corrcoef(df[m], o)[0, 1])
                                 if np.std(df[m]) > 0 else None)
    em = df["map"].to_numpy() - o
    for m in METHODS[1:]:
        e = df[m].to_numpy() - o

        def d_rmse(i, e=e):
            return np.sqrt(np.mean(em[i] ** 2)) - np.sqrt(np.mean(e[i] ** 2))

        def d_crmse(i, e=e):
            return em[i].std() - e[i].std()

        res["vs_map"][m] = dict(
            d_rmse_map_minus=float(d_rmse(np.arange(len(o)))), d_rmse_ci_block=boot_ci(d_rmse, g, rng),
            d_rmse_jackknife=jackknife_ci(d_rmse, g),
            d_crmse_map_minus=float(d_crmse(np.arange(len(o)))), d_crmse_ci_block=boot_ci(d_crmse, g, rng),
            blocks_map_better=int((pd.DataFrame({"g": g, "d": np.abs(em) - np.abs(e)}).groupby("g").d.mean() < 0).sum()))
    ec = df["constant"].to_numpy() - o
    res["vs_constant"] = {}
    for m in ("map", "rf_only", "terrain_offset"):
        e = df[m].to_numpy() - o

        def d_rmse_c(i, e=e):
            return np.sqrt(np.mean(e[i] ** 2)) - np.sqrt(np.mean(ec[i] ** 2))

        res["vs_constant"][m] = dict(d_rmse=float(d_rmse_c(np.arange(len(o)))),
                                     d_rmse_ci_block=boot_ci(d_rmse_c, g, rng),
                                     d_rmse_jackknife=jackknife_ci(d_rmse_c, g))
    # the same against the mean constant
    em_ = df["constant_mean"].to_numpy() - o
    res["vs_constant_mean"] = {}
    for m in ("map", "rf_only", "terrain_offset"):
        e = df[m].to_numpy() - o

        def d_rmse_cm(i, e=e):
            return np.sqrt(np.mean(e[i] ** 2)) - np.sqrt(np.mean(em_[i] ** 2))

        res["vs_constant_mean"][m] = dict(d_rmse=float(d_rmse_cm(np.arange(len(o)))),
                                          d_rmse_ci_block=boot_ci(d_rmse_cm, g, rng),
                                          d_rmse_jackknife=jackknife_ci(d_rmse_cm, g))
    res["note"] = ("leave-one-10-km-block-out; map = the confidence blend of baseline_wt_domain; negative "
                   "d_* = the map is better. Produced with AI assistance (Claude Code).")
    (out / "block_cv.json").write_text(json.dumps(res, indent=2))
    for m, v in res["methods"].items():
        print(f"{m:15s} RMSE {v['rmse']:.2f}  bias {v['bias']:+.2f}  CRMSE {v['crmse']:.2f}  r {v['corr']}")
    for m, v in res["vs_map"].items():
        print(f"map - {m:14s} dRMSE {v['d_rmse_map_minus']:+.2f} {np.round(v['d_rmse_ci_block'], 2)} "
              f"jk {np.round(v['d_rmse_jackknife'][:2], 2)}  dCRMSE {v['d_crmse_map_minus']:+.2f} "
              f"{np.round(v['d_crmse_ci_block'], 2)}  map better in {v['blocks_map_better']}/{res['n_blocks']} blocks")
    for ref in ("vs_constant", "vs_constant_mean"):
        for m, v in res[ref].items():
            print(f"{m:15s} {ref[3:]:14s} dRMSE {v['d_rmse']:+.2f} {np.round(v['d_rmse_ci_block'], 2)} "
                  f"jk {np.round(v['d_rmse_jackknife'][:2], 2)}")


if __name__ == "__main__":
    main()
