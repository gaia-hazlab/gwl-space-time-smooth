"""Run the cycling soil-state filter over the MVP window and score it on held-out sites.

Two runs with the same ensemble and the same seed:

  1. open loop  -- the ensemble forecast with no assimilation. Its ensemble mean at each site sets
                   the climatology each observation series is rescaled to (soil_state_enkf docs).
  2. analysis   -- the same, assimilating the training sites each day they report.

Sites are split once, by a seeded random draw per kind (in-situ, wells), into training and held-out
sets. SMAP is assimilated everywhere and scored nowhere (it has no held-out truth of its own); its
effect is measured on the held-out in-situ sites and wells.

Scores per held-out site, open loop vs analysis, on the site's rescaled observations:
RMSE, unbiased RMSE and anomaly correlation. A site counts only with >= MIN_OBS values. The
correlation is unchanged by the rescaling (it is affine per site), so it is also the correlation
with the raw observations. When the rescaling is fitted on the scored days (the default), RMSE
equals ubRMSE for the open loop by construction; ``--rescale-start/--rescale-end`` fit it on a
separate period, and the scores then use only days outside it. Each held-out site also carries
``max_taper``: the largest localization weight any assimilated site of its kind puts on it. Zero
means the analysis cannot differ from the open loop there, and the score tests nothing.

    pixi run python scripts/run_soil_state_enkf.py --out data/processed/soil_state_enkf
    pixi run python scripts/run_soil_state_enkf.py --bbox -1960000 2940000 -1900000 3000000 --members 16

Outputs: ``summary.json`` (config, counts, scores), ``site_series.parquet`` (daily obs and both
runs at every site), ``state_daily.zarr`` (daily ensemble mean and spread of theta and wt_depth).
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.models.soil_state_enkf import (FilterConfig, Obs, PerturbationSpec,  # noqa: E402
                                        SoilStateEnKF, rescale_to_model)
from src.models.water_budget import (GW_TAU_DAYS, GW_TAU_LOG_SIGMA,  # noqa: E402
                                     budget_constants)
from scripts.soil_state_inputs import load_inputs  # noqa: E402

log = logging.getLogger("soil_state_enkf")
MIN_OBS = 10
# Observation-error standard deviations IN OBSERVATION UNITS (m3/m3, m), nominal. The rescaling
# multiplies anomalies by k = model std / obs std, and the error by the same k, so the error the
# filter uses is SIGMA * k; it is written per site to summary.json ("obs_sigma_effective").
SIGMA = {"insitu": 0.03, "smap": 0.04, "well": 0.25}


def split_sites(sites, frac_holdout, seed):
    rng = np.random.default_rng(seed)
    sites = np.array(sorted(sites))
    hold = rng.random(len(sites)) < frac_holdout
    return set(sites[~hold]), set(sites[hold])


def site_cells(inp, df):
    """Flat cell index for each point site; drops sites off the grid or on invalid cells."""
    col = np.round((df["x"].to_numpy() - inp.x0) / inp.res).astype(int)
    row = np.round((inp.y0 - df["y"].to_numpy()) / inp.res).astype(int)
    ny, nx = inp.valid.shape
    ok = (row >= 0) & (row < ny) & (col >= 0) & (col < nx)
    flat = np.where(ok, row * nx + col, -1)
    ok[ok] = inp.valid.ravel()[flat[ok]]
    return pd.Series(np.where(ok, flat, -1), index=df.index)


def make_constants(inp, wt=None, dt_days=1.0):
    """Budget constants for a run. ``wt`` is the run's ``water_table`` config (summary.json):
    ``drainage`` ("hand_anchored" or "linear"), ``gw_tau_days`` and ``cap_debit``. None or
    "hand_anchored" gives the constants every run before 2026-12-07 used."""
    wt = wt or {}
    kw = {}
    if wt.get("drainage", "hand_anchored") == "linear":
        kw = dict(drainage="linear", gw_tau_days=wt.get("gw_tau_days", GW_TAU_DAYS),
                  cap_debit=wt.get("cap_debit"))
    return budget_constants(inp.theta_wp, inp.theta_fc, inp.theta_sat, inp.wt0, inp.valid.shape,
                            root_depth_m=inp.root_depth_m, dt_days=dt_days, hand_m=inp.hand,
                            slope_tan=inp.slope_tan, **kw)


def run(inp, cfg, spec, assimilate, train, rescaled, out_zarr=None, checkpoints=None, ckpt_dir=None,
        wt_cfg=None, score_cells=None, score_windows=None):
    """One pass over the window. Returns a long DataFrame of the ensemble mean at every site, the
    assimilation diagnostics, a long DataFrame of every member's value at every point site
    (for rank histograms and spread-skill), and the per-member mean water-table depth at
    ``score_cells`` over each of ``score_windows`` ({name: (start, end)}), an array
    (n_windows, n_members, n_cells), or None."""
    c = make_constants(inp, wt_cfg)
    f = SoilStateEnKF(c, inp.valid, inp.res, inp.x0, inp.y0, cfg, spec)
    score_windows = score_windows or {}
    if score_cells is not None:
        acc = np.zeros((len(score_windows), cfg.n_members, len(score_cells)))
        cnt = np.zeros(len(score_windows))
    rec, diags, mem = [], [], []
    sites = inp.sites                      # one row per point site: site, kind, var, cell, x, y
    smap_blocks = inp.smap_blocks          # one row per SMAP pixel: pixel, cells, x, y
    writer = out_zarr if out_zarr else None
    B = smap_averaging_matrix(smap_blocks, inp.valid.size)
    t0 = time.time()
    for k, day in enumerate(inp.days):
        p, tm, pet = inp.forcing(day)
        f.forecast(p, tm, pet)
        th = f.theta.reshape(cfg.n_members, -1)
        wt = f.wt_depth.reshape(cfg.n_members, -1)
        if assimilate:
            obs = []
            todays = rescaled[rescaled["date"] == day]
            for r in todays.itertuples():
                if r.kind != "smap" and r.site not in train:
                    continue
                if r.kind == "smap":
                    b = smap_blocks.loc[r.site]
                    obs.append(Obs("smap", "theta", r.value, SIGMA["smap"] * r.scale, b.cells,
                                   b.x, b.y, r.site))
                else:
                    s = sites.loc[r.site]
                    obs.append(Obs(r.kind, s["var"], r.value, SIGMA[r.kind] * r.scale,
                                   np.array([s.cell]), s.x, s.y, r.site))
            # point sites first, then SMAP: the precise observations set the structure
            obs.sort(key=lambda o: o.kind == "smap")
            for dgn in f.assimilate(obs):
                dgn["date"] = day
                diags.append(dgn)
            th = f.theta.reshape(cfg.n_members, -1)
            wt = f.wt_depth.reshape(cfg.n_members, -1)
        cells = sites["cell"].to_numpy()
        is_th = (sites["var"] == "theta").to_numpy()
        mean = np.where(is_th, th[:, cells].mean(0), wt[:, cells].mean(0))
        sd = np.where(is_th, th[:, cells].std(0), wt[:, cells].std(0))
        rec.append(pd.DataFrame({"site": sites.index, "date": day, "model": mean, "spread": sd}))
        vals = np.where(is_th[None], th[:, cells], wt[:, cells]).astype("float32")   # (n, sites)
        mem.append(pd.DataFrame({"site": np.tile(sites.index.to_numpy(), cfg.n_members),
                                 "date": day,
                                 "member": np.repeat(np.arange(cfg.n_members, dtype="int16"),
                                                     len(cells)),
                                 "value": vals.ravel()}))
        if B is not None:
            bt = np.asarray(B @ np.nan_to_num(th.T))                  # (n_pixels, n_members)
            rec.append(pd.DataFrame({"site": smap_blocks.index, "date": day,
                                     "model": bt.mean(1), "spread": bt.std(1)}))
        if score_cells is not None:
            wsc = wt[:, score_cells]
            for i, (w0, w1) in enumerate(score_windows.values()):
                if w0 <= day <= w1:
                    acc[i] += wsc
                    cnt[i] += 1
        if writer is not None:
            writer(k, day, f)
        if checkpoints is not None and day in checkpoints:
            # full analysis ensemble at the end of this day: the start state of a forecast
            ckpt_dir.mkdir(parents=True, exist_ok=True)
            np.savez(ckpt_dir / f"{day.date()}.npz", S=f.S.astype("float32"),
                     h=f.h.astype("float32"), swe=f.swe.astype("float32"))
        if k % 10 == 0:
            log.info("%s day %d/%d %s (%.0f s)", "DA" if assimilate else "OL", k + 1,
                     len(inp.days), day.date(), time.time() - t0)
    wells = None
    if score_cells is not None:
        wells = acc / np.maximum(cnt, 1)[:, None, None]
        wells[cnt == 0] = np.nan
        wells = (wells, {k: int(n) for k, n in zip(score_windows, cnt)})
    return (pd.concat(rec, ignore_index=True), pd.DataFrame(diags), pd.concat(mem, ignore_index=True),
            wells)


def write_site_tables(inp, obs, hold, out):
    """sites.csv (where each observing site is, and its role) and obs_timeline.csv (how many
    observations of each kind exist on each day), for the sensor map and timeline."""
    from pyproj import Transformer
    tr = Transformer.from_crs(5070, 4326, always_xy=True)
    rows = []
    n = obs.groupby("site").size()
    for site, r in inp.sites.iterrows():
        lon, lat = tr.transform(r.x, r.y)
        rows.append(dict(site=site, kind=r.kind, x=r.x, y=r.y, lon=lon, lat=lat,
                         role="held out" if site in hold else "assimilated", n_obs=int(n.get(site, 0))))
    for site, b in inp.smap_blocks.iterrows():
        lon, lat = tr.transform(b.x, b.y)
        rows.append(dict(site=site, kind="smap", x=b.x, y=b.y, lon=lon, lat=lat,
                         role="assimilated", n_obs=int(n.get(site, 0))))
    pd.DataFrame(rows).to_csv(out / "sites.csv", index=False)
    t = obs.groupby([obs["date"].dt.strftime("%Y-%m-%d"), "kind"]).size().rename("n").reset_index()
    t.to_csv(out / "obs_timeline.csv", index=False)


def smap_averaging_matrix(blocks, n_cells):
    """Sparse (n_pixels, n_cells) matrix whose rows average theta over each SMAP footprint."""
    if blocks is None or len(blocks) == 0:
        return None
    from scipy import sparse
    rows = np.concatenate([np.full(len(c), i) for i, c in enumerate(blocks["cells"])])
    cols = np.concatenate(list(blocks["cells"]))
    vals = np.concatenate([np.full(len(c), 1.0 / len(c)) for c in blocks["cells"]])
    return sparse.csr_matrix((vals, (rows, cols)), shape=(len(blocks), n_cells))


def rescale_all(obs, ol, fit_window=None):
    """Rescale every observation series to the open-loop mean at its site (point sites) or its
    block (SMAP). Returns obs with ``value`` replaced and the anomaly ``scale`` kept.
    ``fit_window`` (start, end) restricts the days the mean and std are estimated from."""
    out = []
    m = obs.merge(ol[["site", "date", "model"]], on=["site", "date"], how="left")
    for site, g in m.groupby("site"):
        fit = None
        if fit_window is not None:
            fit = ((g["date"] >= fit_window[0]) & (g["date"] <= fit_window[1])).to_numpy()
        v, k = rescale_to_model(g["value"].to_numpy(), g["model"].to_numpy(), fit=fit)
        if not np.isfinite(k):
            continue
        gg = g[["site", "kind", "date"]].copy()
        gg["raw"] = g["value"].to_numpy()
        gg["value"] = v
        gg["scale"] = k if k > 0 else 1.0
        out.append(gg[np.isfinite(gg["value"])])
    return pd.concat(out, ignore_index=True) if out else obs.iloc[:0]


def head_updates(rescaled, train, update_vars):
    """Observations the analysis would use to update the head ``h``: kinds whose ``update_vars``
    include "h", at training sites, after rescaling (series that cannot be rescaled are dropped
    there and never reach the filter)."""
    kinds = [k for k, v in update_vars.items() if "h" in v]
    return rescaled[rescaled["kind"].isin(kinds) & rescaled["site"].isin(train)]


def max_taper(sites, train, hold, loc_c):
    """For each held-out point site, the largest Gaspari-Cohn weight from an assimilated site of
    the same kind, and the distance to the nearest one (km)."""
    from src.models.soil_state_enkf import gaspari_cohn
    out = {}
    for s in hold:
        if s not in sites.index:
            continue
        r = sites.loc[s]
        tr = sites[(sites["kind"] == r["kind"]) & sites.index.isin(train)]
        if tr.empty:
            out[s] = (0.0, np.nan)
            continue
        d = np.hypot(tr["x"].to_numpy() - r.x, tr["y"].to_numpy() - r.y)
        out[s] = (float(gaspari_cohn(d / loc_c[r["kind"]]).max()), float(d.min() / 1000.0))
    return out


def score(rescaled, ol, da, hold, exclude=None, taper=None):
    """Per held-out site: RMSE, ubRMSE and anomaly correlation for open loop and analysis.
    ``exclude`` (start, end) drops the days the rescaling was fitted on."""
    r = rescaled
    if exclude is not None:
        r = r[(r["date"] < exclude[0]) | (r["date"] > exclude[1])]
    m = (r[r["site"].isin(hold)]
         .merge(ol[["site", "date", "model"]].rename(columns={"model": "ol"}), on=["site", "date"])
         .merge(da[["site", "date", "model"]].rename(columns={"model": "da"}), on=["site", "date"]))
    rows = []
    for site, g in m.groupby("site"):
        if len(g) < MIN_OBS:
            continue
        o = g["value"].to_numpy()
        row = {"site": site, "kind": g["kind"].iloc[0], "n": len(g)}
        if taper is not None and site in taper:
            row["max_taper"], row["nearest_train_km"] = taper[site]
        for name in ("ol", "da"):
            x = g[name].to_numpy()
            e = x - o
            row[f"rmse_{name}"] = float(np.sqrt(np.mean(e ** 2)))
            row[f"ubrmse_{name}"] = float(np.sqrt(np.mean((e - e.mean()) ** 2)))
            row[f"r_{name}"] = float(np.corrcoef(x, o)[0, 1]) if x.std() > 0 and o.std() > 0 else np.nan
        rows.append(row)
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest", default="data/processed/soil_state_inputs.json")
    ap.add_argument("--out", default="data/processed/soil_state_enkf")
    ap.add_argument("--start", default="2025-09-01")
    ap.add_argument("--end", default="2026-06-30")
    ap.add_argument("--members", type=int, default=32)
    ap.add_argument("--holdout", type=float, default=0.3)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--bbox", type=float, nargs=4, metavar=("XMIN", "YMIN", "XMAX", "YMAX"),
                    help="EPSG:5070 subset of the domain, for a quick run")
    ap.add_argument("--no-smap", action="store_true")
    ap.add_argument("--no-state-zarr", action="store_true")
    ap.add_argument("--smap-sigma", type=float, default=None,
                    help="SMAP observation error in m3/m3, before rescaling (default %.2f); raise it "
                         "when assimilating retrievals flagged not-recommended" % SIGMA["smap"])
    ap.add_argument("--rescale-start", default=None,
                    help="fit the observation rescaling on days from here (default: whole window)")
    ap.add_argument("--rescale-end", default=None)
    ap.add_argument("--checkpoint-dates", nargs="*", default=[],
                    help="save the full analysis ensemble at the end of these days (forecast starts)")
    ap.add_argument("--wt0-zarr", default=None,
                    help="start the water table from this map (zarr on the 90 m domain grid, EPSG:5070, "
                         "depth below ground in m, positive down), e.g. "
                         "data/processed/baseline_wt_corridor_90m.zarr. Default: the manifest's "
                         "baseline_water_table if staged, else the TOPMODEL terrain rule.")
    ap.add_argument("--wt0-var", default="dtw_m", help="variable in --wt0-zarr (default dtw_m)")
    ap.add_argument("--drainage", choices=("hand_anchored", "linear"), default="hand_anchored",
                    help="water-table outflow law (src.models.water_budget.coupled_water_budget); "
                         "default hand_anchored, the law of every run before 2026-12-07")
    ap.add_argument("--gw-tau-days", type=float, default=GW_TAU_DAYS,
                    help="--drainage linear: recession time constant (default %.1f d, from gauge "
                         "recessions, scripts/gauge_recession_tau.py)" % GW_TAU_DAYS)
    ap.add_argument("--gw-tau-log-sigma", type=float, default=GW_TAU_LOG_SIGMA,
                    help="--drainage linear: per-member lognormal spread of tau (default %.2f)"
                         % GW_TAU_LOG_SIGMA)
    ap.add_argument("--no-cap-debit", action="store_true",
                    help="--drainage linear: do not take capillary rise out of the water table "
                         "(diagnostic; it then breaks the water balance as the old law does)")
    ap.add_argument("--score-wells", default=None,
                    help="parquet of wells (site_no, x, y in EPSG:5070) at which to keep every "
                         "member's mean water-table depth over --score-windows, for both passes "
                         "(well_scores_members.parquet)")
    ap.add_argument("--score-windows", nargs="*",
                    default=["year2025:2025-01-01:2025-12-31", "augsep2025:2025-08-01:2025-09-30"],
                    help="NAME:START:END windows for --score-wells")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if a.smap_sigma is not None:
        SIGMA["smap"] = a.smap_sigma

    inp = load_inputs(a.manifest, a.start, a.end, bbox=a.bbox, smap=not a.no_smap,
                      wt0_zarr=a.wt0_zarr, wt0_var=a.wt0_var)
    wt_cfg = {"drainage": a.drainage, "wt0": inp.provenance.get("wt0"),
              "wt0_info": inp.provenance.get("wt0_info")}
    if a.drainage == "linear":
        wt_cfg.update(gw_tau_days=a.gw_tau_days, gw_tau_log_sigma=a.gw_tau_log_sigma,
                      cap_debit=not a.no_cap_debit)
    score_cells = score_windows = wells_sc = None
    if a.score_wells:
        wells_sc = pd.read_parquet(a.score_wells)
        wells_sc["cell"] = site_cells(inp, wells_sc).to_numpy()
        wells_sc = wells_sc[wells_sc["cell"] >= 0].reset_index(drop=True)
        score_cells = wells_sc["cell"].to_numpy()
        score_windows = {}
        for w in a.score_windows:
            name, w0, w1 = w.split(":")
            score_windows[name] = (pd.Timestamp(w0), pd.Timestamp(w1))
    inp.sites["cell"] = site_cells(inp, inp.sites)
    inp.sites = inp.sites[inp.sites["cell"] >= 0]
    obs = inp.obs[inp.obs["site"].isin(set(inp.sites.index) | set(inp.smap_blocks.index))]

    train, hold = set(), set()
    for kind in ("insitu", "well"):
        s = inp.sites.index[inp.sites["kind"] == kind]
        tr, ho = split_sites(s, a.holdout, a.seed)
        train |= tr
        hold |= ho

    cfg = FilterConfig(n_members=a.members)
    if a.drainage == "linear":
        # early, before the hour-long open loop: a series needs two readings to be rescaled
        raw = head_updates(obs, train, cfg.update_vars)
        raw = raw[raw.groupby("site")["site"].transform("size") >= 2]
        if len(raw):
            raise SystemExit(f"--drainage linear cannot assimilate head observations: "
                             f"{raw['site'].nunique()} training well(s) with two or more readings "
                             "in the window. Hold the wells out or use --drainage hand_anchored.")
    spec = PerturbationSpec(seed=a.seed,
                            gw_tau_log_sigma=a.gw_tau_log_sigma if a.drainage == "linear" else 0.0)
    ol, _, ol_mem, ol_wells = run(inp, cfg, spec, assimilate=False, train=train, rescaled=None,
                                  wt_cfg=wt_cfg, score_cells=score_cells, score_windows=score_windows)
    fit_window = None
    if a.rescale_start or a.rescale_end:
        fit_window = (pd.Timestamp(a.rescale_start or a.start), pd.Timestamp(a.rescale_end or a.end))
    rescaled = rescale_all(obs, ol, fit_window)
    if a.drainage == "linear":
        hu = head_updates(rescaled, train, cfg.update_vars)
        if len(hu):
            # Under the linear law the long-term level h_eq is a per-member parameter, not state:
            # an analysis increment to h decays back to it in about tau, and an increment below the
            # drainage base shuts off outflow. Head data would be assimilated into the wrong state.
            raise SystemExit(f"--drainage linear cannot assimilate head observations: {len(hu)} "
                             f"at {hu['site'].nunique()} training site(s) "
                             f"({', '.join(sorted(hu['site'].unique())[:5])}). Hold the wells out "
                             "or use --drainage hand_anchored.")
    writer = None if a.no_state_zarr else inp.state_writer(out / "state_daily.zarr")
    ckpts = set(pd.to_datetime(a.checkpoint_dates)) if a.checkpoint_dates else None
    da, diags, da_mem, da_wells = run(inp, cfg, spec, assimilate=True, train=train, rescaled=rescaled,
                                      out_zarr=writer, checkpoints=ckpts, ckpt_dir=out / "checkpoints",
                                      wt_cfg=wt_cfg, score_cells=score_cells,
                                      score_windows=score_windows)
    if score_cells is not None:
        parts = []
        for pas, (arr, _) in (("ol", ol_wells), ("da", da_wells)):
            for i, name in enumerate(score_windows):
                parts.append(pd.DataFrame({
                    "site_no": np.tile(wells_sc["site_no"].astype(str).to_numpy(), cfg.n_members),
                    "member": np.repeat(np.arange(cfg.n_members), len(score_cells)),
                    "window": name, "run": pas, "wt_depth_mean": arr[i].ravel()}))
        pd.concat(parts, ignore_index=True).to_parquet(out / "well_scores_members.parquet")
        wells_sc.to_parquet(out / "well_scores_sites.parquet")
    taper = max_taper(inp.sites, train, hold, cfg.loc_c_m)
    sc = score(rescaled, ol, da, hold, exclude=fit_window, taper=taper)
    pd.concat([ol_mem.assign(run="ol"), da_mem.assign(run="da")],
              ignore_index=True).to_parquet(out / "site_members.parquet")

    series = (rescaled.merge(ol[["site", "date", "model", "spread"]]
                             .rename(columns={"model": "ol", "spread": "ol_spread"}),
                             on=["site", "date"], how="left")
              .merge(da[["site", "date", "model", "spread"]]
                     .rename(columns={"model": "da", "spread": "da_spread"}),
                     on=["site", "date"], how="left"))
    series["heldout"] = series["site"].isin(hold)
    write_site_tables(inp, obs, hold, out)
    series.to_parquet(out / "site_series.parquet")
    sc.to_csv(out / "scores_heldout.csv", index=False)
    if len(diags):
        diags.to_parquet(out / "assimilation_diagnostics.parquet")

    def agg(k):
        g = sc[sc["kind"] == k] if len(sc) else sc
        if g.empty:
            return {"n_sites": 0}
        return {"n_sites": int(len(g)), "n_obs": int(g["n"].sum()),
                **{f"median_{m}": float(g[m].median()) for m in
                   ("rmse_ol", "rmse_da", "ubrmse_ol", "ubrmse_da", "r_ol", "r_da")},
                "sites_improved_ubrmse": int((g["ubrmse_da"] < g["ubrmse_ol"]).sum())}

    used = diags[diags["used"]] if len(diags) else diags
    summary = {
        "window": [a.start, a.end], "bbox_5070": a.bbox, "grid_shape": list(inp.valid.shape),
        "members": a.members, "seed": a.seed, "holdout_fraction": a.holdout,
        "filter": asdict(cfg), "perturbations": asdict(spec), "obs_sigma_obs_units": SIGMA,
        "water_table": wt_cfg,
        "score_wells": ({"path": a.score_wells, "n_wells": int(len(score_cells)),
                         "windows": {k: [str(v[0].date()), str(v[1].date())]
                                     for k, v in score_windows.items()},
                         "days_in_window": da_wells[1]}
                        if score_cells is not None else None),
        "obs_sigma_effective": {s: float(SIGMA[g["kind"].iloc[0]] * g["scale"].iloc[0])
                                for s, g in rescaled.groupby("site")},
        "rescale_fit_window": ([str(fit_window[0].date()), str(fit_window[1].date())]
                               if fit_window else "whole window (scores are in-sample)"),
        "sites": {k: {"train": int(len(set(inp.sites.index[inp.sites["kind"] == k]) & train)),
                      "heldout": int(len(set(inp.sites.index[inp.sites["kind"] == k]) & hold))}
                  for k in ("insitu", "well")},
        "smap_pixels": int(len(inp.smap_blocks)),
        "assimilated": ({k: int((used["kind"] == k).sum()) for k in ("insitu", "smap", "well")}
                        if len(used) else {}),
        "rejected": (diags[~diags["used"]]["reason"].value_counts().to_dict()
                     if len(diags) and "reason" in diags else {}),
        "heldout_scores": {"insitu_theta": agg("insitu"), "well_dtw": agg("well")},
        "inputs": inp.provenance,
        "notes": "Scores are against observations rescaled to the open-loop climatology at each site, "
                 "so they measure anomaly skill, not bias. Observation sigmas are nominal, in "
                 "observation units, and multiplied by each site's rescaling factor. A held-out "
                 "site with max_taper 0 is out of reach of every assimilated site: its score "
                 "cannot change.",
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
    log.info("done: %s", json.dumps(summary["heldout_scores"], indent=1))


if __name__ == "__main__":
    main()
