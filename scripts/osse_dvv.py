"""dv/v observing-system simulation experiment (OSSE, issue #249), as pre-registered in
docs/reviews/2026-12-06-dvv-assimilation-design/osse_preregistration.md.

Four stages, each a sub-command, all writing under ``--out`` (never under data/):

    pixi run python scripts/osse_dvv.py setup  --out DIR   # stations, kernels, wells, withheld points
    pixi run python scripts/osse_dvv.py nature --out DIR   # synthetic truth, synthetic wells and dv/v
    pixi run python scripts/osse_dvv.py run    --out DIR --exp E3
    pixi run python scripts/osse_dvv.py score  --out DIR   # the pre-registered claim and the metrics

Everything here is synthetic. The nature run is a model the filter does not use (bucket parameters
at +2.5 sigma, a deeper start, its own forcing draw; n_s = 1/2 and a different Vs0 in the dv/v
operator). Written with AI assistance (Claude Code), task C of the overnight run of 2026-12-07.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.soil_state_inputs import load_inputs  # noqa: E402
from src.models import hydroseismic_operator as hso  # noqa: E402
from src.models import near_surface_mechanics as nsm  # noqa: E402
from src.models.soil_state_enkf import (DvvConfig, FilterConfig, Obs, PerturbationSpec,  # noqa: E402
                                        SoilStateEnKF)
from src.models.water_budget import budget_constants  # noqa: E402

log = logging.getLogger("osse_dvv")

# ---- pre-registered design (osse_preregistration.md); [provisional, chosen by the agent] ---------
MANIFEST = "data/processed/soil_state_inputs.json"
BBOX = (-2000000.0, 2900000.0, -1925000.0, 2985000.0)
START, END = "2025-09-01", "2026-01-31"
SCORE_START, SCORE_END = "2025-11-15", "2026-01-31"
REF_START, REF_END = "2025-09-01", "2025-09-30"          # dv/v reference stack period
N_MEMBERS = 16
X_KM, Y_KM, Z_FRAC = 10.0, 3.0, 0.10
NATURE = dict(theta_fc_k=2.5, drain_k=2.5, sy_k=-2.5, h0_m=-1.5, seed=101, n_s=0.5, vs30_factor=1.3)
FILTER_OP = {"base": dict(n_s=1 / 3, vs30_factor=1.0), "mis": dict(n_s=1 / 6, vs30_factor=0.6),
             "mis_ns": dict(n_s=1 / 6, vs30_factor=1.0), "mis_vs0": dict(n_s=1 / 3, vs30_factor=0.6)}
STACK_DAYS, OBS_EVERY, FIRST_OBS = 3, 3, 2
DVV_SD, DVV_TAU_D, DVV_COMMON_FRAC = 2e-4, 3.0, 0.5
THERMAL_PER_C, THERMAL_EMA_D = 5e-5, 15.0
ARTEFACT = dict(start="2025-12-08", end="2025-12-13", amp=(0.0, -2.5e-4, -5e-4),
                double=("PR01", "PR02", "PR03", "PR04", "PR05"))
ASSIM_BAND = 2                                            # 4-8 Hz
WELL_SD = 0.25
N_EXTRA_WELLS, WELL_SEED = 40, 0
WITHHELD_MIN_KM = 0.5
EXPERIMENTS = {"E1": dict(wells=False, dvv=False, op="base", net="real"),
               "E2": dict(wells=True, dvv=False, op="base", net="real"),
               "E3": dict(wells=True, dvv=True, op="base", net="real"),
               "E4": dict(wells=False, dvv=True, op="base", net="real"),
               "E5": dict(wells=True, dvv=True, op="mis", net="real"),
               "E5a": dict(wells=True, dvv=True, op="mis_ns", net="real"),
               "E5b": dict(wells=True, dvv=True, op="mis_vs0", net="real"),
               "E2d": dict(wells=True, dvv=False, op="base", net="dense"),
               "E3d": dict(wells=True, dvv=True, op="base", net="dense"),
               # Exploratory, NOT pre-registered: added 2026-12-07 15:30 PST after the claim had
               # failed, as the decisive test of the failure mechanism (osse_preregistration.md,
               # "Changes after the first run", item 2). E3 with the offset prior widened from
               # 1e-3 to 5e-3, about the prior water-table spread (1 m) times the 4-8 Hz sediment
               # response; chosen from the prior, not from any score. It does not change the verdict.
               "E3o": dict(wells=True, dvv=True, op="base", net="real", offset_sigma=5e-3,
                           exploratory=True),
               # Exploratory, NOT pre-registered: added 2026-12-07 after the pre-PR review
               # (osse_preregistration.md, "Changes after the first run", item 3), each E3 with one
               # change. E3r: the filter predicts dv/v relative to each member's own mean stack over
               # the September reference window, as the data are referenced (DvvConfig.reference =
               # "member_window"); dv/v is assimilated only after the window closes. E3c: the dv/v
               # data hold the clean signal and the correlated noise only, no thermal term and no
               # storm artefact. Neither changes the verdict.
               "E3r": dict(wells=True, dvv=True, op="base", net="real", reference="member_window",
                           exploratory=True),
               "E3c": dict(wells=True, dvv=True, op="base", net="real", obs="clean_noise",
                           exploratory=True)}
LITH_NAME = {0: "sediment", 1: "fractured bedrock", 2: "young volcanic", 3: "CRBG"}


def _inputs():
    return load_inputs(MANIFEST, START, END, bbox=BBOX, smap=False)


def _constants(inp):
    return budget_constants(inp.theta_wp, inp.theta_fc, inp.theta_sat, inp.wt0, inp.valid.shape,
                            root_depth_m=inp.root_depth_m, dt_days=1.0, hand_m=inp.hand,
                            slope_tan=inp.slope_tan)


def _rowcol(inp, x, y):
    return (np.round((inp.y0 - np.asarray(y)) / inp.res).astype(int),
            np.round((np.asarray(x) - inp.x0) / inp.res).astype(int))


def _dmin_km(ax, ay, bx, by):
    if len(bx) == 0:
        return np.full(len(ax), np.inf)
    d = np.hypot(np.asarray(ax)[:, None] - np.asarray(bx)[None], np.asarray(ay)[:, None] - np.asarray(by)[None])
    return d.min(axis=1) / 1e3


# --------------------------------------------------------------------------------------------------
# setup
# --------------------------------------------------------------------------------------------------

def _kernel_job(args):
    static_row, vs30, th, wt, cache = args
    st = nsm.ColumnStatic(*[np.asarray([v]) for v in static_row])
    return hso.cached_band_kernels(hso.reference_model(st, vs30, th, wt), cache)


def setup(out: Path, workers=8):
    from scripts.run_near_surface_mechanics import static_inputs
    inp = _inputs()
    ny, nx = inp.valid.shape
    st = pd.DataFrame(json.loads((ROOT / "docs/reviews/2026-12-06-dvv-assimilation-design/"
                                         "corridor_velocity_stations.json").read_text())["stations"])
    st = st[(st.x_5070 >= BBOX[0]) & (st.x_5070 <= BBOX[2]) & (st.y_5070 >= BBOX[1]) &
            (st.y_5070 <= BBOX[3])].reset_index(drop=True)
    r, c = _rowcol(inp, st.x_5070, st.y_5070)
    st["row"], st["col"] = r, c
    fps, keep = [], []
    for i, (ri, ci) in enumerate(zip(r, c)):
        cells = [(a, b) for a in range(ri - 1, ri + 2) for b in range(ci - 1, ci + 2)
                 if 0 <= a < ny and 0 <= b < nx and inp.valid[a, b]]
        ok = 0 <= ri < ny and 0 <= ci < nx and inp.valid[ri, ci]
        keep.append(ok)
        fps.append([a * nx + b for a, b in cells])
    st["footprint"] = fps
    dropped = st.loc[~np.array(keep), "station"].tolist()
    st = st[np.array(keep)].reset_index(drop=True)
    lit, soil, soil_m, vs30, meta = static_inputs(MANIFEST, inp.xs[st.col.to_numpy()], inp.ys[st.row.to_numpy()])
    dg = lambda a: np.diagonal(a).astype(float)
    st["lithology"] = np.nan_to_num(dg(lit), nan=0.0).astype(int)
    st["soil_m"], st["vs30"] = dg(soil_m), dg(vs30)
    for k in ("theta_sat", "theta_wp", "sand_pct", "clay_pct"):
        st[k] = dg(soil[k])
    st["theta_ref"] = inp.theta_fc[st.row, st.col]
    st["wt_ref"] = inp.wt0[st.row, st.col]
    static = nsm.ColumnStatic.from_solus(st.lithology, st.soil_m, st.theta_sat, st.theta_wp,
                                         st.sand_pct, st.clay_pct)
    rows = [(static.lithology[i], static.soil_thick_m[i], static.phi_soil[i], static.theta_r_soil[i],
             static.vga_soil[i], static.vgn_soil[i]) for i in range(len(st))]
    cache = out / "kernels"
    jobs = {}
    for name, fac in [("nature", NATURE["vs30_factor"])] + [(k, v["vs30_factor"]) for k, v in FILTER_OP.items()]:
        jobs[name] = [(rows[i], float(st.vs30[i] * fac), float(st.theta_ref[i]), float(st.wt_ref[i]), cache)
                      for i in range(len(st))]
    t0 = time.time()
    with ProcessPoolExecutor(workers) as ex:
        for name, js in jobs.items():
            ks = list(ex.map(_kernel_job, js))
            log.info("kernels %s: %d stations (%.0f s)", name, len(ks), time.time() - t0)
    # wells: the real well sites the inputs list for this window, on valid cells
    w = inp.sites[inp.sites.kind == "well"].copy()
    wr, wc = _rowcol(inp, w.x, w.y)
    okw = (wr >= 0) & (wr < ny) & (wc >= 0) & (wc < nx)
    okw[okw] = inp.valid[wr[okw], wc[okw]]
    w = w[okw]
    w["cell"] = (wr[okw] * nx + wc[okw])
    w = w.drop_duplicates("cell")
    w["source"] = "real 2025-26 site"
    # Only one listed site lies inside the zone, so the synthetic network adds a seeded random
    # N_EXTRA_WELLS of the deeper (non-shallow) historical well locations (pre-registration,
    # "Changes before the first run").
    allw = pd.read_parquet(ROOT / "data/processed/well_baseline_corridor/wells.parquet")
    deep = allw[~allw.shallow & (allw.x >= BBOX[0]) & (allw.x <= BBOX[2]) & (allw.y >= BBOX[1]) &
                (allw.y <= BBOX[3])].copy()
    dr, dc = _rowcol(inp, deep.x, deep.y)
    okd = (dr >= 0) & (dr < ny) & (dc >= 0) & (dc < nx)
    okd[okd] = inp.valid[dr[okd], dc[okd]]
    deep = deep[okd].copy()
    deep["cell"] = dr[okd] * nx + dc[okd]
    deep = deep.drop_duplicates("cell")
    deep = deep[~deep.cell.isin(w.cell)].sort_values("cell")
    pick = np.random.default_rng(WELL_SEED).choice(len(deep), N_EXTRA_WELLS, replace=False)
    extra = deep.iloc[np.sort(pick)]
    extra = pd.DataFrame({"kind": "well", "var": "wt_depth", "x": extra.x.to_numpy(),
                          "y": extra.y.to_numpy(), "cell": extra.cell.to_numpy(),
                          "source": "historical well location (synthetic site)"},
                         index=pd.Index("well:" + extra.site_no.astype(str), name="site"))
    w = pd.concat([w, extra])
    # withheld points: shallow-well locations, deduplicated by cell, away from assimilated wells
    sh = allw
    sh = sh[sh.shallow & (sh.x >= BBOX[0]) & (sh.x <= BBOX[2]) & (sh.y >= BBOX[1]) & (sh.y <= BBOX[3])]
    hr, hc = _rowcol(inp, sh.x, sh.y)
    ok = (hr >= 0) & (hr < ny) & (hc >= 0) & (hc < nx)
    ok[ok] = inp.valid[hr[ok], hc[ok]]
    sh = sh[ok].copy()
    sh["cell"] = hr[ok] * nx + hc[ok]
    sh = sh.drop_duplicates("cell")
    real = w[w.source == "real 2025-26 site"]
    sh["d_well_km"] = _dmin_km(sh.x, sh.y, real.x, real.y)          # primary network: real sites
    sh["d_well_dense_km"] = _dmin_km(sh.x, sh.y, w.x, w.y)          # secondary: + 40 locations
    sh = sh[sh.d_well_dense_km >= WITHHELD_MIN_KM]
    sh["d_sta_km"] = _dmin_km(sh.x, sh.y, st.x_5070, st.y_5070)
    pts = sh[["site_no", "x", "y", "cell", "d_well_km", "d_well_dense_km", "d_sta_km", "lith"]
             ].reset_index(drop=True)
    st.to_json(out / "stations.json", orient="records", indent=1)
    w.reset_index().to_json(out / "wells.json", orient="records", indent=1)
    pts.to_parquet(out / "withheld_points.parquet")
    q = (pts.d_well_km > X_KM) & (pts.d_sta_km < Y_KM)
    qd = (pts.d_well_dense_km > X_KM) & (pts.d_sta_km < Y_KM)
    info = dict(stations=len(st), stations_dropped_invalid=dropped, wells_real=len(real),
                wells_dense=len(w), withheld=len(pts), qualifying=int(q.sum()),
                qualifying_dense=int(qd.sum()), static_meta=meta, valid_cells=int(inp.valid.sum()),
                wt0=inp.provenance.get("wt0"), grid=list(inp.valid.shape))
    (out / "setup.json").write_text(json.dumps(info, indent=1))
    log.info("setup: %s", info)


def _load_setup(out: Path):
    st = pd.read_json(out / "stations.json", orient="records")
    w = pd.read_json(out / "wells.json", orient="records")
    pts = pd.read_parquet(out / "withheld_points.parquet")
    return st, w, pts


def _operator(st, out: Path, n_s, vs30_factor):
    static = nsm.ColumnStatic.from_solus(st.lithology, st.soil_m, st.theta_sat, st.theta_wp,
                                         st.sand_pct, st.clay_pct)
    ks = []
    for i in range(len(st)):
        stc = nsm.ColumnStatic(*[np.asarray([getattr(static, f)[i]]) for f in
                                 ("lithology", "soil_thick_m", "phi_soil", "theta_r_soil", "vga_soil", "vgn_soil")])
        ks.append(hso.cached_band_kernels(hso.reference_model(stc, float(st.vs30[i] * vs30_factor),
                                                              float(st.theta_ref[i]), float(st.wt_ref[i])),
                                          out / "kernels"))
    return hso.HydroSeismicObservationOperator(static, ks, st.theta_ref.to_numpy(), st.wt_ref.to_numpy(),
                                               n_s=n_s)


def _footprint_means(theta, wt, swe, st):
    """(n_sta,) footprint means of (theta, wt, swe) from one member's (ny, nx) fields."""
    f = lambda a: np.array([np.mean(a.ravel()[np.asarray(c, int)]) for c in st.footprint])
    return f(theta), f(wt), f(swe)


# --------------------------------------------------------------------------------------------------
# nature run and synthetic observations
# --------------------------------------------------------------------------------------------------

def nature(out: Path):
    inp = _inputs()
    st, w, pts = _load_setup(out)
    c = _constants(inp)
    spec = PerturbationSpec(seed=NATURE["seed"])
    nat = SoilStateEnKF(c, inp.valid, inp.res, inp.x0, inp.y0, FilterConfig(n_members=1), spec)
    shape = inp.valid.shape
    Swp = np.broadcast_to(c.Swp, shape)[None]
    Ssat = np.broadcast_to(c.Ssat, shape)[None]
    margin = 0.01 * c.z
    Sfc = np.clip(np.broadcast_to(c.Sfc, shape)[None] + NATURE["theta_fc_k"] * spec.theta_fc_sigma * c.z,
                  Swp + margin, Ssat - margin)
    m = np.exp(NATURE["drain_k"] * spec.drain_tau_log_sigma)
    drain = 1.0 - (1.0 - np.broadcast_to(np.asarray(c.drain_step, float), shape)[None]) ** (1.0 / m)
    sy0 = float(c.specific_yield)
    sy = np.full((1, *shape), np.clip(sy0 * np.exp(NATURE["sy_k"] * spec.sy_log_sigma), 0.02, 0.45))
    gw = np.clip(np.broadcast_to(np.asarray(c.gw_recess, float), shape)[None] * (sy0 / sy), 0.0, 1.0)
    nat.params = {"Sfc": Sfc, "drain_step": drain, "specific_yield": sy, "gw_recess": gw}
    nat.__dict__.pop("_consts_cache", None)
    nat.S = Sfc.copy()
    nat.h = np.full((1, *shape), NATURE["h0_m"])
    nat._fill_invalid()
    days = inp.days
    nd, ns = len(days), len(st)
    fp = {k: np.zeros((nd, ns)) for k in ("theta", "wt", "swe")}
    tmean_sta = np.zeros((nd, ns))
    wt_wells = np.zeros((nd, len(w)), "float32")
    wt_pts = np.zeros((nd, len(pts)), "float32")
    th_pts = np.zeros((nd, len(pts)), "float32")
    snaps = {}
    t0 = time.time()
    for k, day in enumerate(days):
        p, tm, pet = inp.forcing(day)
        nat.forecast(p, tm, pet)
        th, wt, swe = nat.theta[0], nat.wt_depth[0], nat.swe[0]
        fp["theta"][k], fp["wt"][k], fp["swe"][k] = _footprint_means(th, wt, swe, st)
        tmean_sta[k] = tm[st.row, st.col]
        wt_wells[k] = wt.ravel()[w.cell.to_numpy()]
        wt_pts[k] = wt.ravel()[pts.cell.to_numpy()]
        th_pts[k] = th.ravel()[pts.cell.to_numpy()]
        if str(day.date()) in ("2025-11-15", "2025-12-07", "2025-12-14", "2026-01-31"):
            snaps[str(day.date())] = wt.astype("float32")
        if k % 20 == 0:
            log.info("nature day %d/%d %s (%.0f s)", k + 1, nd, day.date(), time.time() - t0)
    np.savez_compressed(out / "nature_snapshots.npz", **snaps)
    # nature dv/v: daily operator output, 3-day stack, reference, thermal, artefact, noise
    op_nat = _operator(st, out, NATURE["n_s"], NATURE["vs30_factor"])
    nb = op_nat.n_bands
    daily = np.stack([op_nat.band_dvv(i, fp["theta"][:, i], fp["wt"][:, i], fp["swe"][:, i])
                      for i in range(ns)], axis=1)                            # (nd, ns, nb)
    stack = _trailing_mean(daily, STACK_DAYS)
    dts = pd.DatetimeIndex(days)
    ref = (dts >= REF_START) & (dts <= REF_END)
    clean = stack - stack[ref].mean(axis=0, keepdims=True)
    ema = np.zeros_like(tmean_sta)
    a = 1.0 - np.exp(-1.0 / THERMAL_EMA_D)
    ema[0] = tmean_sta[0]
    for k in range(1, nd):
        ema[k] = ema[k - 1] + a * (tmean_sta[k] - ema[k - 1])
    thermal = THERMAL_PER_C * (ema - ema.mean(axis=0, keepdims=True))         # (nd, ns)
    wgt = np.zeros(nd)
    s0, s1 = pd.Timestamp(ARTEFACT["start"]), pd.Timestamp(ARTEFACT["end"])
    wgt[(dts >= s0) & (dts <= s1)] = 1.0
    wgt[(dts == s0 - pd.Timedelta(days=1)) | (dts == s1 + pd.Timedelta(days=1))] = 0.5
    fac = np.where(st.station.isin(ARTEFACT["double"]).to_numpy(), 2.0, 1.0)
    artefact = wgt[:, None, None] * fac[None, :, None] * np.asarray(ARTEFACT["amp"])[None, None, :]
    rng = np.random.default_rng(202)
    phi = np.exp(-1.0 / DVV_TAU_D)
    com, ind = np.zeros(ns), np.zeros((ns, nb))
    com = rng.standard_normal(ns)
    ind = rng.standard_normal((ns, nb))
    noise = np.zeros((nd, ns, nb))
    for k in range(nd):
        if k:
            com = phi * com + np.sqrt(1 - phi ** 2) * rng.standard_normal(ns)
            ind = phi * ind + np.sqrt(1 - phi ** 2) * rng.standard_normal((ns, nb))
        noise[k] = DVV_SD * (np.sqrt(DVV_COMMON_FRAC) * com[:, None] + np.sqrt(1 - DVV_COMMON_FRAC) * ind)
    obs_dvv = clean + thermal[:, :, None] + artefact + noise
    obs_day = np.zeros(nd, bool)
    obs_day[FIRST_OBS::OBS_EVERY] = True
    wrng = np.random.default_rng(303)
    obs_wells = wt_wells + WELL_SD * wrng.standard_normal(wt_wells.shape)
    # effective true gain and offset of each filter operator, on the scoring days, assimilated band
    score = (dts >= SCORE_START) & (dts <= SCORE_END)
    eff = {}
    for name, cfg in FILTER_OP.items():
        op = _operator(st, out, cfg["n_s"], cfg["vs30_factor"])
        hf = _trailing_mean(np.stack([op.band_dvv(i, fp["theta"][:, i], fp["wt"][:, i], fp["swe"][:, i])
                                      for i in range(ns)], axis=1), STACK_DAYS)
        g, o = [], []
        for i in range(ns):
            A = np.column_stack([hf[score, i, ASSIM_BAND], np.ones(score.sum())])
            coef = np.linalg.lstsq(A, clean[score, i, ASSIM_BAND], rcond=None)[0]
            g.append(coef[0]); o.append(coef[1])
        eff[name] = dict(g=np.array(g), o=np.array(o), H_nature=hf)
    np.savez_compressed(out / "nature.npz", days=np.array(days, "datetime64[D]"), fp_theta=fp["theta"],
                        fp_wt=fp["wt"], fp_swe=fp["swe"], tmean=tmean_sta, wt_wells=wt_wells,
                        wt_pts=wt_pts, th_pts=th_pts, daily=daily, clean=clean, thermal=thermal,
                        artefact=artefact, noise=noise, obs_dvv=obs_dvv, obs_day=obs_day,
                        obs_wells=obs_wells,
                        **{f"g_eff_{k}": v["g"] for k, v in eff.items()},
                        **{f"o_eff_{k}": v["o"] for k, v in eff.items()},
                        **{f"Hf_nature_{k}": v["H_nature"] for k, v in eff.items()})
    log.info("nature done: clean 4-8 Hz sd per station median %.2e; obs days %d",
             np.median(clean[:, :, ASSIM_BAND].std(0)), obs_day.sum())


def _trailing_mean(a, n):
    """Mean over the last n days including today (fewer at the start), along axis 0."""
    cs = np.cumsum(a, axis=0)
    out = cs.copy()
    out[n:] = cs[n:] - cs[:-n]
    cnt = np.minimum(np.arange(1, a.shape[0] + 1), n).reshape((-1,) + (1,) * (a.ndim - 1))
    return out / cnt


# --------------------------------------------------------------------------------------------------
# one experiment
# --------------------------------------------------------------------------------------------------

def run(out: Path, exp: str):
    e = EXPERIMENTS[exp]
    inp = _inputs()
    st, w, pts = _load_setup(out)
    nat = np.load(out / "nature.npz")
    c = _constants(inp)
    cfg = FilterConfig(n_members=N_MEMBERS)
    f = SoilStateEnKF(c, inp.valid, inp.res, inp.x0, inp.y0, cfg, PerturbationSpec())
    opcfg = FILTER_OP[e["op"]]
    op = _operator(st, out, opcfg["n_s"], opcfg["vs30_factor"])
    dcfg = DvvConfig(stack_days=STACK_DAYS,
                     **({"offset_sigma": e["offset_sigma"]} if "offset_sigma" in e else {}),
                     **({"reference": e["reference"]} if "reference" in e else {}))
    f.attach_dvv(op, [np.asarray(x, int) for x in st.footprint], dcfg)
    nx = inp.valid.shape[1]
    days = inp.days
    member_ref = dcfg.reference == "member_window"
    dts = pd.DatetimeIndex(days)
    ref_idx = np.flatnonzero((dts >= REF_START) & (dts <= REF_END))
    obs_src = nat["obs_dvv"] if e.get("obs", "full") == "full" else nat["clean"] + nat["noise"]
    nd, ns, nb = len(days), len(st), op.n_bands
    ens_wt = np.zeros((nd, N_MEMBERS, len(pts)), "float32")
    ens_th = np.zeros((nd, N_MEMBERS, len(pts)), "float32")
    g_mean = np.zeros((nd, ns)); g_sd = np.zeros((nd, ns))
    o_mean = np.zeros((nd, ns, nb)); o_sd = np.zeros((nd, ns, nb))
    dvv_rec, well_rec = [], []
    t0 = time.time()
    for k, day in enumerate(days):
        p, tm, pet = inp.forcing(day)
        f.forecast(p, tm, pet)
        f.dvv_step()
        obs = []
        if e["wells"]:
            for j, r in enumerate(w.itertuples()):
                if e["net"] == "real" and r.source != "real 2025-26 site":
                    continue
                cell = int(r.cell)
                obs.append(Obs("well", "wt_depth", float(nat["obs_wells"][k, j]), WELL_SD,
                               np.array([cell]), inp.x0 + (cell % nx) * inp.res,
                               inp.y0 - (cell // nx) * inp.res, str(r.site)))
        dv_obs = []
        if nat["obs_day"][k] and (not member_ref or f.dvv_ref is not None):
            for i in range(ns):
                for b in range(nb):
                    ob = Obs("dvv", "dvv", float(obs_src[k, i, b]), DVV_SD,
                             np.asarray(st.footprint[i], int), float(st.x_5070[i]), float(st.y_5070[i]),
                             str(st.station[i]), station=i, band=b)
                    ye = f.predict(ob)
                    dv_obs.append(ob)
                    dvv_rec.append(dict(day=k, station=i, band=b, obs=ob.value, prior_mean=float(ye.mean()),
                                        prior_var=float(ye.var(ddof=1)), assim=bool(e["dvv"] and b == ASSIM_BAND)))
            if e["dvv"]:
                obs += [o for o in dv_obs if o.band == ASSIM_BAND]
        diags = f.assimilate(obs) if obs else []
        for dg in diags:
            if dg["kind"] == "dvv":
                dvv_rec.append(dict(day=k, station=int(st.index[st.station == dg["site"]][0]),
                                    band=ASSIM_BAND, used=dg["used"], innov=dg.get("innov", np.nan),
                                    var_y=dg.get("var_y", np.nan), R=dg.get("R", np.nan),
                                    reason=dg.get("reason", ""), analysis_diag=True))
            elif dg["kind"] == "well":
                well_rec.append(dict(day=k, used=dg["used"], innov=dg.get("innov", np.nan)))
        if member_ref and k == ref_idx[0]:
            f.dvv_reference_start()
        f.push_dvv_history()
        if member_ref and k == ref_idx[-1]:
            f.dvv_reference_end()
        wt, th = f.wt_depth.reshape(N_MEMBERS, -1), f.theta.reshape(N_MEMBERS, -1)
        ens_wt[k] = wt[:, pts.cell.to_numpy()]
        ens_th[k] = th[:, pts.cell.to_numpy()]
        g_mean[k], g_sd[k] = f.dvv_g.mean(0), f.dvv_g.std(0)
        o_mean[k], o_sd[k] = f.dvv_o.mean(0), f.dvv_o.std(0)
        if k % 20 == 0:
            log.info("%s day %d/%d %s (%.0f s)", exp, k + 1, nd, day.date(), time.time() - t0)
    np.savez_compressed(out / f"run_{exp}.npz", ens_wt=ens_wt, ens_th=ens_th, g_mean=g_mean, g_sd=g_sd,
                        o_mean=o_mean, o_sd=o_sd)
    pd.DataFrame(dvv_rec).to_parquet(out / f"dvv_{exp}.parquet")
    pd.DataFrame(well_rec).to_parquet(out / f"wells_{exp}.parquet")
    (out / f"run_{exp}.json").write_text(json.dumps(dict(exp=exp, design=e, filter=asdict(cfg),
                                                         dvv=asdict(f.dvv_cfg), seconds=time.time() - t0,
                                                         operator=opcfg), indent=1, default=str))
    log.info("%s done in %.0f s", exp, time.time() - t0)


# --------------------------------------------------------------------------------------------------
# scoring
# --------------------------------------------------------------------------------------------------

def crps_ensemble(ens, y, fair=False):
    """CRPS of an ensemble (..., m, n) against y (..., n), along the member axis -2. The default is
    the plain estimator (the pre-registered score); ``fair=True`` divides the spread term by
    m (m - 1) instead of m^2 (Ferro 2014), which removes its bias for a finite ensemble."""
    a = np.abs(ens - y[..., None, :]).mean(axis=-2)
    m = ens.shape[-2]
    s = np.sort(ens, axis=-2)
    i = np.arange(1, m + 1).reshape((1,) * (ens.ndim - 2) + (m, 1))
    b = (2 * (2 * i - m - 1) * s).sum(axis=-2) / (2 * m * (m - 1 if fair else m))   # 0.5 E|X - X'|
    return a - b


def _point_scores(run_npz, nat, score_mask):
    ew = run_npz["ens_wt"][score_mask].astype(float)
    eth = run_npz["ens_th"][score_mask].astype(float)
    y = nat["wt_pts"][score_mask].astype(float)
    yth = nat["th_pts"][score_mask].astype(float)
    crps = crps_ensemble(ew, y).mean(axis=0)
    crps_fair = crps_ensemble(ew, y, fair=True).mean(axis=0)
    mean = ew.mean(axis=1)
    rmse = np.sqrt(((mean - y) ** 2).mean(axis=0))
    spread = np.sqrt(ew.var(axis=1, ddof=1).mean(axis=0))
    th_rmse = np.sqrt(((eth.mean(axis=1) - yth) ** 2).mean(axis=0))
    return pd.DataFrame(dict(crps=crps, rmse=rmse, spread=spread, th_rmse=th_rmse, crps_fair=crps_fair))


def _compare(a, b, mask, seed=0, n_boot=2000):
    """Relative CRPS reduction of a against b on points ``mask``, with a bootstrap 95 % interval."""
    ca, cb = a.crps[mask].to_numpy(), b.crps[mask].to_numpy()
    if len(ca) == 0:
        return dict(n=0)
    rel = 1.0 - ca.mean() / cb.mean()
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(ca), (n_boot, len(ca)))
    boot = 1.0 - ca[idx].mean(1) / cb[idx].mean(1)
    lo, hi = np.percentile(boot, [2.5, 97.5])
    return dict(n=int(len(ca)), crps_a=float(ca.mean()), crps_b=float(cb.mean()), rel_reduction=float(rel),
                ci95=[float(lo), float(hi)], frac_points_better=float((ca < cb).mean()),
                rmse_a=float(a.rmse[mask].mean()), rmse_b=float(b.rmse[mask].mean()))


def _compare_cluster(a, b, mask, cluster, seed=0, n_boot=2000):
    """As ``_compare``, but the bootstrap resamples whole clusters (here: the nearest station) of the
    points in ``mask``, because points near one station are not independent. Exploratory."""
    ca, cb, cl = a.crps[mask].to_numpy(), b.crps[mask].to_numpy(), np.asarray(cluster)[mask]
    groups = [np.flatnonzero(cl == g) for g in np.unique(cl)]
    rng = np.random.default_rng(seed)
    boot = []
    for _ in range(n_boot):
        idx = np.concatenate([groups[i] for i in rng.integers(0, len(groups), len(groups))])
        boot.append(1.0 - ca[idx].mean() / cb[idx].mean())
    lo, hi = np.percentile(boot, [2.5, 97.5])
    return dict(n=int(len(ca)), n_clusters=len(groups), rel_reduction=float(1.0 - ca.mean() / cb.mean()),
                ci95_cluster=[float(lo), float(hi)])


def _o_eff(nat, e, days):
    """Effective true offset of run ``e``'s operator, per station, 4-8 Hz. The stored o_eff fits the
    clean data against the operator output itself (the fixed reference state); a member-referenced run
    predicts g (H - mean of H over the reference window) + o, whose offset is o_eff + g_eff x that mean."""
    opn = EXPERIMENTS[e]["op"]
    o = nat[f"o_eff_{opn}"]
    if EXPERIMENTS[e].get("reference") != "member_window":
        return o
    ref = np.asarray((days >= REF_START) & (days <= REF_END))
    return o + nat[f"g_eff_{opn}"] * nat[f"Hf_nature_{opn}"][ref][:, :, ASSIM_BAND].mean(axis=0)


def _q(a, ps=(50, 25, 75)):
    a = np.asarray(a, float)
    a = a[np.isfinite(a)]
    return [float(v) for v in np.percentile(a, ps)] if a.size else [np.nan] * len(ps)


def _diagnostics(out_dir, st, pts, nat, runs, S, q, near, days, sm):
    """Numbers quoted in docs/dvv_operator.md, Section 6 (added after the pre-PR review, so that each
    is traceable to scores.json). All exploratory; none is part of the pre-registered claim."""
    lith = st.lithology.to_numpy()
    clean = nat["clean"][sm][:, :, ASSIM_BAND].std(0)
    out = {"signal_4_8hz_sd_scoring_days": dict(
        median_all=float(np.median(clean)), n_stations=int(len(clean)), n_above_2e_4=int((clean > 2e-4).sum()),
        by_lithology={LITH_NAME.get(int(c), str(c)): dict(n=int((lith == c).sum()),
                                                         median=float(np.median(clean[lith == c])))
                      for c in np.unique(lith)}),
        "median_sd_per_station": {   # same statistic, two windows, for the signal and the thermal term
            "clean_4_8hz": dict(scoring_days=float(np.median(clean)),
                                all_days=float(np.median(nat["clean"][:, :, ASSIM_BAND].std(0)))),
            "thermal": dict(scoring_days=float(np.median(nat["thermal"][sm].std(0))),
                            all_days=float(np.median(nat["thermal"].std(0))))}}
    out["effective_truth"] = {
        k: dict(g_median_min_max=[float(np.median(nat[f"g_eff_{k}"])), float(nat[f"g_eff_{k}"].min()),
                                  float(nat[f"g_eff_{k}"].max())],
                o_median_min_max=[float(np.median(nat[f"o_eff_{k}"])), float(nat[f"o_eff_{k}"].min()),
                                  float(nat[f"o_eff_{k}"].max())])
        for k in FILTER_OP}
    strong = clean > 2e-4
    gt = {}
    for e, r in runs.items():
        if not EXPERIMENTS[e]["dvv"]:
            continue
        opn = EXPERIMENTS[e]["op"]
        g_eff = nat[f"g_eff_{opn}"][strong]
        o_eff = _o_eff(nat, e, days)[strong]
        g_est = r["g_mean"][-1][strong]
        g_prior = r["g_mean"][0][strong]          # the drawn prior's ensemble mean (no dv/v on day 0)
        o_est = r["o_mean"][-1][strong, ASSIM_BAND]
        ratio = g_est / g_eff
        gt[e] = dict(n_stations=int(strong.sum()), g_eff_median=float(np.median(g_eff)),
                     ratio_median_iqr=_q(ratio), frac_within_30pct=float((np.abs(ratio - 1) < 0.3).mean()),
                     prior_frac_within_30pct=float((np.abs(g_prior / g_eff - 1) < 0.3).mean()),
                     o_eff_median_min_max=[float(np.median(o_eff)), float(o_eff.min()), float(o_eff.max())],
                     o_est_median_min_max=[float(np.median(o_est)), float(o_est.min()), float(o_est.max())],
                     o_corr=float(np.corrcoef(o_eff, o_est)[0, 1]))
    out["gain_offset_last_day_strong_stations"] = gt
    # level and change at the qualifying points: filter ensemble mean minus nature (negative: too shallow)
    sep = np.asarray((days.year == 2025) & (days.month == 9))
    jan = np.asarray((days.year == 2026) & (days.month == 1))
    y = nat["wt_pts"].astype(float)
    mean = {e: r["ens_wt"].astype(float).mean(axis=1) for e, r in runs.items()}

    def _lv(m, mask):
        return dict(
            bias_sep=float((m[sep][:, mask] - y[sep][:, mask]).mean()),
            bias_jan=float((m[jan][:, mask] - y[jan][:, mask]).mean()),
            change_sep_to_scoring=float(m[sm][:, mask].mean() - m[sep][:, mask].mean()),
            change_sep_to_jan=float(m[jan][:, mask].mean() - m[sep][:, mask].mean()))
    out["level_and_change_qualifying"] = dict(
        nature=dict(change_sep_to_scoring=float(y[sm][:, q].mean() - y[sep][:, q].mean()),
                    change_sep_to_jan=float(y[jan][:, q].mean() - y[sep][:, q].mean())),
        **{e: _lv(m, q) for e, m in mean.items()})
    cl = {}
    for s_ in np.unique(near[q]):
        mk = q & (near == s_)
        name = str(st.station[s_])
        cl[name] = dict(lithology=LITH_NAME.get(int(lith[s_]), str(lith[s_])), n_points=int(mk.sum()),
                        nature_change_sep_to_jan=float(y[jan][:, mk].mean() - y[sep][:, mk].mean()),
                        nature_footprint_wt_sep_jan=[float(nat["fp_wt"][sep, s_].mean()),
                                                     float(nat["fp_wt"][jan, s_].mean())],
                        runs={e: dict(crps=float(S[e].crps[mk].mean()), **_lv(m, mk)) for e, m in mean.items()})
    out["qualifying_by_nearest_station"] = cl
    # Added after the pre-PR review, each a check a reviewer named.
    # (1) ensemble spread and level bias at the qualifying points, by month: does dv/v shrink the
    #     spread before the scoring window, i.e. read the September data as a level?
    months = [(2025, 9), (2025, 10), (2025, 11), (2025, 12), (2026, 1)]
    out["by_month_qualifying"] = {
        e: {f"{yy}-{mm:02d}": dict(
            spread=float(np.sqrt(r["ens_wt"][np.asarray((days.year == yy) & (days.month == mm))][:, :, q]
                                 .astype(float).var(axis=1, ddof=1).mean())),
            bias=float((mean[e][np.asarray((days.year == yy) & (days.month == mm))][:, q]
                        - y[np.asarray((days.year == yy) & (days.month == mm))][:, q]).mean()))
            for yy, mm in months} for e, r in runs.items()}
    # (2) whiteness of the assimilated band's prior innovations, per station (consecutive observation
    #     days, 3 days apart), and the per-station NIV; (3) does the offset follow the thermal term?
    wh = {}
    for e, r in runs.items():
        pth = out_dir / f"dvv_{e}.parquet"
        if not EXPERIMENTS[e]["dvv"] or not pth.exists():
            continue
        d = pd.read_parquet(pth)
        pri = d[(d.get("analysis_diag", pd.Series(False, index=d.index)).fillna(False) == False)  # noqa: E712
                & (d.band == ASSIM_BAND)].sort_values("day")
        lag1, niv, rth = [], [], []
        for s_, x in pri.groupby("station"):
            inn = (x.obs - x.prior_mean).to_numpy()
            if len(inn) > 5:
                lag1.append(np.corrcoef(inn[:-1], inn[1:])[0, 1])
                niv.append(float(np.mean(inn ** 2 / (x.prior_var.to_numpy() + DVV_SD ** 2))))
        for s_ in np.flatnonzero(strong):
            rth.append(np.corrcoef(r["o_mean"][sm][:, s_, ASSIM_BAND], nat["thermal"][sm][:, s_])[0, 1])
        wh[e] = dict(innov_lag1_autocorr_median_iqr=_q(lag1), niv_per_station_median_iqr=_q(niv),
                     corr_offset_thermal_scoring_days_median_iqr=_q(rth), n_stations=len(lag1))
    out["innovations_and_offsets"] = wh
    # (4) the signal under the material stress exponents (nature's Vs30 factor) instead of n_s = 1/2
    opm = _operator(st, out_dir, None, NATURE["vs30_factor"])        # nature's kernels, from the cache
    hm = _trailing_mean(np.stack([opm.band_dvv(i, nat["fp_theta"][:, i], nat["fp_wt"][:, i],
                                               nat["fp_swe"][:, i]) for i in range(len(st))], axis=1),
                        STACK_DAYS)[:, :, ASSIM_BAND]
    ref = np.asarray((days >= REF_START) & (days <= REF_END))
    sdm = (hm - hm[ref].mean(axis=0))[sm].std(0)
    out["signal_4_8hz_sd_material_ns"] = dict(
        n_above_2e_4=int((sdm > 2e-4).sum()), median_all=float(np.median(sdm)),
        by_lithology={LITH_NAME.get(int(c), str(c)): float(np.median(sdm[lith == c])) for c in np.unique(lith)})
    # (5) the operator clips depth to water at 0; how close does nature's footprint come?
    out["nature_footprint_wt"] = dict(min=float(nat["fp_wt"].min()),
                                      station_days_below_0p5m=int((nat["fp_wt"] < 0.5).sum()),
                                      station_days_below_1m=int((nat["fp_wt"] < 1.0).sum()))
    return out


def score(out: Path):
    st, w, pts = _load_setup(out)
    nat = np.load(out / "nature.npz")
    days = pd.DatetimeIndex(nat["days"])
    sm = np.asarray((days >= SCORE_START) & (days <= SCORE_END))
    runs = {e: np.load(out / f"run_{e}.npz") for e in EXPERIMENTS if (out / f"run_{e}.npz").exists()}
    S = {e: _point_scores(r, nat, sm) for e, r in runs.items()}
    q = ((pts.d_well_km > X_KM) & (pts.d_sta_km < Y_KM)).to_numpy()
    qd = ((pts.d_well_dense_km > X_KM) & (pts.d_sta_km < Y_KM)).to_numpy()
    allp = np.ones(len(pts), bool)
    res = dict(qualifying_points=int(q.sum()), scoring_days=int(sm.sum()), experiments=list(runs))
    summ = {}
    dense = {e: EXPERIMENTS[e]["net"] == "dense" for e in runs}
    for e, s in S.items():
        qq = qd if dense[e] else q
        summ[e] = {sub: dict(crps=float(s.crps[m].mean()), rmse=float(s.rmse[m].mean()),
                             spread=float(s.spread[m].mean()),
                             spread_skill=float(s.spread[m].mean() / s.rmse[m].mean()),
                             theta_rmse=float(s.th_rmse[m].mean()))
                   for sub, m in (("all", allp), ("qualifying", qq))}
    res["summary"] = summ
    comps = {}
    res["qualifying_points_dense"] = int(qd.sum())
    for a, b in (("E3", "E2"), ("E4", "E1"), ("E2", "E1"), ("E3", "E1"), ("E5", "E2"), ("E5", "E3"),
                 ("E5a", "E2"), ("E5b", "E2"), ("E3d", "E2d"), ("E2d", "E1"), ("E3d", "E3"),
                 ("E3o", "E2"), ("E3o", "E3"), ("E3r", "E2"), ("E3r", "E3"), ("E3c", "E2"), ("E3c", "E3")):
        if a in S and b in S:
            qq = qd if (dense[a] or dense[b]) else q
            comps[f"{a}_vs_{b}"] = {"qualifying": _compare(S[a], S[b], qq), "all": _compare(S[a], S[b], allp)}
    res["comparisons"] = comps
    if "E3_vs_E2" in comps:
        cq = comps["E3_vs_E2"]["qualifying"]
        if cq["n"] < 10:
            verdict = "untestable (fewer than 10 qualifying points)"
        else:
            c2 = cq["crps_a"] <= (1 - Z_FRAC) * cq["crps_b"]
            c3 = cq["ci95"][0] > 0
            verdict = "PASS" if (c2 and c3) else "FAIL: " + ", ".join(
                x for x, ok in (("CRPS reduction below 10 %", c2), ("bootstrap interval not entirely above zero", c3))
                if not ok)
        res["claim"] = dict(verdict=verdict, **cq)
    # distance bins
    bins = [0, 1, 2, 3, 5, 10, 100]
    rows = []
    for e, s in S.items():                        # "far" from the wells of the run's own network
        far = (pts.d_well_dense_km if dense[e] else pts.d_well_km).to_numpy() > X_KM
        for lo, hi in zip(bins[:-1], bins[1:]):
            m = far & (pts.d_sta_km >= lo).to_numpy() & (pts.d_sta_km < hi).to_numpy()
            rows.append(dict(exp=e, network="dense" if dense[e] else "real", d_sta_lo=lo, d_sta_hi=hi, n=int(m.sum()), crps=float(s.crps[m].mean()) if m.any() else np.nan,
                             rmse=float(s.rmse[m].mean()) if m.any() else np.nan))
    pd.DataFrame(rows).to_csv(out / "crps_by_station_distance.csv", index=False)
    res["crps_by_station_distance_far_from_wells"] = rows
    # dv/v innovations and parameters
    dv = {}
    for e in runs:
        p = out / f"dvv_{e}.parquet"
        if not p.exists():
            continue
        d = pd.read_parquet(p)
        pri = d[d.get("analysis_diag", pd.Series(False, index=d.index)).fillna(False) == False]  # noqa: E712
        pri = pri[(pri.day >= np.argmax(sm))]
        per_band = {}
        for b in range(3):
            x = pri[pri.band == b]
            inn = x.obs - x.prior_mean
            per_band[str(b)] = dict(n=int(len(x)), innov_mean=float(inn.mean()), innov_sd=float(inn.std()),
                                    niv=float((inn ** 2 / (x.prior_var + DVV_SD ** 2)).mean()))
        ad = d[d.get("analysis_diag", pd.Series(False, index=d.index)).fillna(False) == True]  # noqa: E712
        dv[e] = dict(prior_innovations_scoring_days=per_band,
                     assimilated=int(ad.used.sum()) if len(ad) else 0,
                     rejected=int((~ad.used.astype(bool)).sum()) if len(ad) else 0)
        r = runs[e]
        opn = EXPERIMENTS[e]["op"]
        g_eff, o_eff = nat[f"g_eff_{opn}"], _o_eff(nat, e, days)
        sig = nat["clean"][sm][:, :, ASSIM_BAND].std(0)
        g_last = r["g_mean"][-1]
        strong = sig > 2e-4
        ok = np.abs(g_last / g_eff - 1) < 0.3
        dv[e]["gain"] = dict(g_est_last=g_last.round(3).tolist(), g_eff=np.round(g_eff, 3).tolist(),
                             o_est_last=r["o_mean"][-1][:, ASSIM_BAND].round(5).tolist(),
                             o_eff=np.round(o_eff, 5).tolist(),
                             thermal_last=nat["thermal"][-1].round(5).tolist(),
                             signal_sd=sig.round(5).tolist(), n_strong=int(strong.sum()),
                             frac_strong_within_30pct=float(ok[strong].mean()) if strong.any() else None,
                             secondary_pass=bool(strong.any() and ok[strong].mean() >= 0.5))
    res["dvv"] = dv
    # Exploratory, NOT pre-registered (added 2026-12-07 15:30 PST, after the claim result): CRPS of
    # the water-table CHANGE since each run's own 2025-09 mean, per member, against nature's change.
    # dv/v is relative, so this asks whether it informs changes even where it degrades the level.
    ref = np.asarray(days.month == 9) & np.asarray(days.year == 2025)
    y = nat["wt_pts"].astype(float)
    yc = (y - y[ref].mean(0))[sm]
    chg = {}
    for e, r in runs.items():
        ens = r["ens_wt"].astype(float)
        ec = (ens - ens[ref].mean(0, keepdims=True))[sm]
        chg[e] = pd.DataFrame(dict(crps=crps_ensemble(ec, yc).mean(0),
                                   rmse=np.sqrt(((ec.mean(1) - yc) ** 2).mean(0))))
    near = np.argmin(np.hypot(pts.x.to_numpy()[:, None] - st.x_5070.to_numpy()[None],
                              pts.y.to_numpy()[:, None] - st.y_5070.to_numpy()[None]), axis=1)
    pairs = (("E3", "E2"), ("E4", "E1"), ("E5", "E2"), ("E5a", "E2"), ("E5b", "E2"), ("E3o", "E2"), ("E3o", "E3"),
             ("E3r", "E2"), ("E3r", "E3"), ("E3c", "E2"), ("E3c", "E3"))
    res["exploratory_cluster_bootstrap"] = {
        "note": ("not pre-registered; the claim's bootstrap resamples points, but the qualifying points "
                 "cluster near a few stations; this resamples nearest-station clusters instead"),
        "level": {f"{a}_vs_{b}": _compare_cluster(S[a], S[b], q, near) for a, b in pairs if a in S and b in S}}
    res["exploratory_change_since_sep"] = {
        "note": "not pre-registered; added after the claim result; does not change the verdict",
        "summary": {e: dict(crps_qualifying=float(c.crps[q].mean()), rmse_qualifying=float(c.rmse[q].mean()))
                    for e, c in chg.items()},
        "comparisons": {f"{a}_vs_{b}": _compare(chg[a], chg[b], q)
                        for a, b in pairs if a in chg and b in chg}}
    res["exploratory_cluster_bootstrap"]["change_since_sep"] = {
        f"{a}_vs_{b}": _compare_cluster(chg[a], chg[b], q, near) for a, b in pairs if a in chg and b in chg}
    # Exploratory, NOT pre-registered (added after the pre-PR review): the fair CRPS (finite-ensemble
    # correction) for the same comparisons, so the plain estimator's bias can be judged.
    Sf = {e: s.assign(crps=s.crps_fair) for e, s in S.items()}
    res["exploratory_fair_crps"] = {
        "note": "not pre-registered; fair CRPS (spread term over m(m-1)); the claim uses the plain CRPS",
        "summary": {e: dict(crps_fair_qualifying=float(s.crps_fair[qd if dense[e] else q].mean()),
                            crps_fair_all=float(s.crps_fair.mean())) for e, s in S.items()},
        "comparisons": {f"{a}_vs_{b}": _compare(Sf[a], Sf[b], q) for a, b in pairs if a in Sf and b in Sf}}
    res["diagnostics"] = _diagnostics(out, st, pts, nat, runs, S, q, near, days, sm)
    (out / "scores.json").write_text(json.dumps(res, indent=1, default=float))
    print(json.dumps({k: res[k] for k in ("qualifying_points", "claim") if k in res}, indent=1))
    print(json.dumps(res["summary"], indent=1))
    print(json.dumps({k: v["qualifying"] for k, v in comps.items()}, indent=1))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("stage", choices=["setup", "nature", "run", "score"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--exp", choices=list(EXPERIMENTS))
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if a.stage == "setup":
        setup(out, a.workers)
    elif a.stage == "nature":
        nature(out)
    elif a.stage == "run":
        run(out, a.exp)
    else:
        score(out)


if __name__ == "__main__":
    main()
