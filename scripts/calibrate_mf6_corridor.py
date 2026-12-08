"""Recalibrate the native MODFLOW 6 corridor model with a few multipliers (issue #295, step 3).

    python scripts/calibrate_mf6_corridor.py --extract-dir <dir> --work-dir <out>/calib \
        --report <out>/calib.json [--max-iterations 6] [--parallel 2] [--kv-layers 6,8,10]

Parameters (log multipliers, fixed before fitting): horizontal K of seven groups of archive
layers, each group one hydrogeologic unit or a few thin ones, chosen from the number of table 1.7
wells per unit in the corridor; optionally vertical K of some layers (``--kv-layers``, 1-based);
and recharge. A horizontal K multiplier applies to the whole unit, so it also scales the
conductance of the GHBs at the corridor cut; the cut heads stay at the regional NWT heads.
Without ``--kv-layers`` vertical K is not changed, so a K multiplier changes the anisotropy of
its unit as well as its transmissivity.

Observations: the table 1.7 head targets in the corridor (2005-15 mean measured heads).
Calibration and validation subsets are fixed before fitting and spatially blocked: the model grid
is cut into 32 x 32 cell blocks (16,000 ft, about 4.9 km) and blocks with (block_row + 2 *
block_col) mod 4 == 0 hold the validation wells. No random numbers are involved. The USGS
calibrated the archive model on all table 1.7 wells, validation wells included, so the
validation subset tests the multipliers only; the NWIS wells scored at the end are the only
wells that were not calibration targets of the archive model.

Fitting: a PEST-style Levenberg-Marquardt loop on the unweighted calibration residuals: a
forward-difference Jacobian per iteration (a column whose run does not converge is retried with
the step reversed), three damping values tried, then two larger ones if none of the three lowers
the calibration sum of squares. A step holds fixed any parameter whose composite scaled
sensitivity is under 1% of the largest, and sets a parameter that would cross a bound on that
bound and solves the others again. ``--parallel`` MODFLOW runs go at once. A candidate whose run
does not converge is never accepted. Every run is scored on both subsets. The loop stops when
validation RMSE rises while calibration RMSE falls, by any amount, and keeps the point before
that step, so the final validation RMSE cannot exceed the base one; the validation wells thus
choose the stopping point and are not a clean holdout.

Reports: parameters and bounds, every run with calibration and validation errors, the stop
reason, and identifiability at the final point. The Jacobian J holds d(simulated head)/d(ln
multiplier) in ft at the calibration wells, which is the sensitivity scaled by the parameter
value; observations are unweighted. From it: composite scaled sensitivities, the singular values
and right singular vectors of J, per-parameter identifiability (Doherty and Hunt 2009) for each
number of retained singular vectors, the condition number, and linearised parameter standard
deviations and correlations (none for a parameter on a bound). The standard deviations treat
the 2,808 residuals as independent;
nearby wells are not, so they are too small. J itself is saved next to the report
(``.jacobian.npz``). The base and final runs are also scored on the NWIS wells, on the wells
10 or more cells from the cut, on wells at the water table, and without wells in dry cells.

Written with AI assistance (Claude Code).
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from scripts import build_mf6_corridor as bc  # noqa: E402
from scripts import convert_sepuget_to_mf6 as conv  # noqa: E402
from src.models import mf6_corridor as mc  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# [provisional, chosen by the agent] groups of archive layers (0-based) sharing one K multiplier
GROUPS = {"kh_L1-4_MFLU_AL1_MFLV_AL2": [0, 1, 2, 3], "kh_L5_A1": [4], "kh_L6_A2": [5], "kh_L7_A3": [6],
          "kh_L8_B": [7], "kh_L9_C": [8], "kh_L10-13_D_E_F_G": [9, 10, 11, 12]}
K_BOUNDS = (0.1, 10.0)
RCH_BOUNDS = (0.75, 1.0 / 0.75)
# forward-difference step in ln(multiplier). Recharge steps down: in the first attempt the
# recharge x exp(0.1) run, warm-started, did not converge in 500 outer iterations (wetting of dry
# perched cells); drying is easier for the Newton solver.
K_STEP, RCH_STEP = 0.1, -0.05
BLOCK = 32
CUT_DISTANCE_CELLS = 10
# a parameter whose composite scaled sensitivity is under this fraction of the largest is held
# fixed in a Levenberg-Marquardt step (Hill and Tiedeman 2007 use 1% as the mark of a poorly
# determined parameter); otherwise Marquardt scaling can push it to a bound on noise
CSS_FREEZE_FRACTION = 0.01


def layout(kv_layers: tuple[int, ...] = ()) -> tuple[list[str], np.ndarray, np.ndarray, np.ndarray]:
    """Names, lower and upper bounds (ln) and finite-difference steps of the parameter vector:
    the seven Kh groups, then one Kv multiplier per 1-based layer in ``kv_layers``, then recharge."""
    names = list(GROUPS) + [f"kv_L{k}_{bc.UNITS[k - 1]}" for k in kv_layers] + ["recharge"]
    nk = len(GROUPS) + len(kv_layers)
    lower = np.log([K_BOUNDS[0]] * nk + [RCH_BOUNDS[0]])
    upper = np.log([K_BOUNDS[1]] * nk + [RCH_BOUNDS[1]])
    steps = np.array([K_STEP] * nk + [RCH_STEP])
    return names, lower, upper, steps


NAMES, LOWER, UPPER, FD_STEPS = layout()


def validation_mask(i: np.ndarray, j: np.ndarray) -> np.ndarray:
    return ((i // BLOCK) + 2 * (j // BLOCK)) % 4 == 0


def multipliers(x: np.ndarray) -> tuple[np.ndarray, float]:
    """Horizontal K multiplier per archive layer and the recharge multiplier."""
    kh = np.ones(13)
    for v, layers in zip(np.exp(x[:len(GROUPS)]), GROUPS.values()):
        kh[layers] = v
    return kh, float(np.exp(x[-1]))


def kv_multipliers(x: np.ndarray, kv_layers: tuple[int, ...]) -> np.ndarray:
    """Vertical K multiplier per archive layer (1 where no Kv parameter is fitted)."""
    kv = np.ones(13)
    for n, k in enumerate(kv_layers):
        kv[k - 1] = np.exp(x[len(GROUPS) + n])
    return kv


def lm_step(x: np.ndarray, J: np.ndarray, r: np.ndarray, lam: float, free: np.ndarray,
            lower: np.ndarray, upper: np.ndarray) -> np.ndarray:
    """One Levenberg-Marquardt step (Marquardt scaling) from ``x`` for residuals ``r`` and Jacobian
    ``J`` (d r / d x), moving only parameters in ``free``. A parameter whose step would cross a bound
    is set on that bound and held there, and the others are solved again with the linearised
    residual r + J (x_new - x) (an active-set step, instead of clipping a step solved for all)."""
    fr = np.array(free, bool)
    xn = np.array(x, float)
    for _ in range(len(x)):
        idx = np.flatnonzero(fr)
        if idx.size == 0:
            break
        Jf = J[:, idx]
        rr = r + J[:, ~fr] @ (xn[~fr] - x[~fr])
        JTJ = Jf.T @ Jf
        A = JTJ + lam * np.diag(np.maximum(np.diag(JTJ), 1e-12))
        xf = x[idx] - np.linalg.solve(A, Jf.T @ rr)
        hit = (xf < lower[idx]) | (xf > upper[idx])
        xn[idx] = np.clip(xf, lower[idx], upper[idx])
        if not hit.any():
            break
        fr[idx[hit]] = False
    return xn


def identifiability(J: np.ndarray, r: np.ndarray, names: list[str], at_bound: np.ndarray | None = None) -> dict:
    """Linear identifiability statistics of an unweighted Jacobian ``J`` (residuals x parameters,
    ft per unit ln-multiplier) with residuals ``r`` at the same point. Parameters ``at_bound`` get
    no standard deviation, and the others' covariance is computed with them held fixed."""
    n_obs, n_par = J.shape
    dof = max(n_obs - n_par, 1)
    s2 = float((r ** 2).sum() / dof)
    _, sv, vt = np.linalg.svd(J, full_matrices=False)
    fr = np.ones(n_par, bool) if at_bound is None else ~np.asarray(at_bound, bool)
    sd = np.full(n_par, np.nan)
    corr = np.full((n_par, n_par), np.nan)
    try:
        Jf = J[:, fr]
        cov = s2 * np.linalg.inv(Jf.T @ Jf)
        sd[fr] = np.sqrt(np.diag(cov))
        corr[np.ix_(fr, fr)] = cov / np.outer(sd[fr], sd[fr])
    except np.linalg.LinAlgError:
        sd, corr = None, None
    # identifiability of parameter j with k singular vectors kept: sum over the first k right
    # singular vectors of their j-th component squared (0 = unconstrained, 1 = fully resolved)
    ident = {str(k): dict(zip(names, (vt[:k] ** 2).sum(axis=0).round(4).tolist())) for k in range(1, n_par + 1)}
    return {"composite_scaled_sensitivity_ft": dict(zip(names, np.sqrt((J ** 2).mean(axis=0)).tolist())),
            "singular_values": sv.tolist(), "condition_number": float(sv[0] / sv[-1]),
            "right_singular_vectors_rows": np.round(vt, 4).tolist(),
            "identifiability_by_number_of_singular_vectors": ident,
            "residual_variance_ft2": s2,
            "ln_multiplier_sd_independent_residuals": None if sd is None else {
                n: (None if not np.isfinite(v) else float(v)) for n, v in zip(names, sd)},
            "parameters_at_a_bound": [n for n, f in zip(names, fr) if not f],
            "correlation": None if corr is None else [[None if not np.isfinite(c) else round(float(c), 3) for c in row]
                                                       for row in corr]}


class Runner:
    def __init__(self, m, arrays, h_nwt, cbb, work: Path, table: dict, outer_maximum: int,
                 kv_layers: tuple[int, ...] = (), outer_dvclose: float = 1e-2):
        self.m, self.a, self.h_nwt, self.cbb, self.work = m, arrays, h_nwt, cbb, work
        self.table, self.outer_maximum, self.kv_layers = table, outer_maximum, kv_layers
        self.outer_dvclose = outer_dvclose
        self.names = layout(kv_layers)[0]
        self.n = 0
        self._lock = threading.Lock()
        self.history: list[dict] = []
        self.strt = None
        act = (arrays["ibound"] != 0) & (np.abs(h_nwt) < mc.DRY_ABS)
        self.keep_col = conv.corridor_mask(416, 433, bc.CELL_FT, bc.CELL_FT) & act.any(axis=0)

    def run(self, x: np.ndarray, label: str) -> dict:
        import flopy

        with self._lock:
            self.n += 1
            n = self.n
        ws = self.work / f"run{n:03d}"
        kh, rm = multipliers(x)
        kv = kv_multipliers(x, self.kv_layers) if self.kv_layers else None
        t0 = time.time()
        sim, info = bc.build_corridor(self.m, ws, self.h_nwt, self.cbb, kh_mult=kh, rch_mult=rm, kv_mult=kv,
                                      strt=self.strt, outer_maximum=self.outer_maximum,
                                      outer_dvclose=self.outer_dvclose, arrays=self.a,
                                      keep_col=self.keep_col)
        sim.write_simulation(silent=True)
        sim.run_simulation(silent=True)
        conv_ = bc.convergence(ws, "cor")
        rec = {"run": n, "label": label, "warm_start": self.strt is not None, "x": x.tolist(),
               "multipliers": dict(zip(self.names, np.exp(x).tolist())),
               "normal_termination": bool(conv_["normal_termination"]), "converged": bool(conv_["converged"]),
               "outer_iterations": conv_.get("outer_iterations"),
               "last_outer_dvmax_ft": conv_.get("last_outer_dvmax_ft"), "seconds": time.time() - t0}
        if (ws / "cor.hds").exists() and (ws / "cor.hds").stat().st_size > 0:
            h = bc.full_heads(flopy.utils.HeadFile(str(ws / "cor.hds")).get_data(), info["_window"],
                              self.a["botm"].shape)
            rec["budget_percent_discrepancy"] = conv.mf6_budget(ws / "cor.lst")["percent_discrepancy"]
            t = self.table
            rec["_sim"] = bc.simulated_at(h, t["k"], t["i"], t["j"], info["_merge"].host)
            rec["_h"] = h
            rec["_info"] = info
        with self._lock:
            self.history.append(rec)
        logger.info("run %d (%s): converged=%s outer=%s %.0f s", n, label, rec["converged"],
                    rec["outer_iterations"], rec["seconds"])
        if label == "jacobian":
            for f in ws.glob("*.cbc"):
                f.unlink()                   # keep the disk small; heads and listings stay
        return rec


def usable(rec: dict) -> bool:
    return bool(rec["converged"]) and "_sim" in rec


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--extract-dir", type=Path, required=True)
    p.add_argument("--work-dir", type=Path, required=True)
    p.add_argument("--nwt-heads", type=Path, default=bc.NWT_HEADS)
    p.add_argument("--nwt-cbb", type=Path, default=bc.NWT_CBB)
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--max-iterations", type=int, default=4, help="Levenberg-Marquardt iterations")
    p.add_argument("--lambda0", type=float, default=1.0, help="initial Marquardt damping")
    p.add_argument("--warm-start", action="store_true",
                   help="start each run from the heads of the current accepted point")
    p.add_argument("--start-heads", type=Path, default=None,
                   help="corridor heads file (cor.hds of a converged base run) to start the base run from")
    p.add_argument("--parallel", type=int, default=2)
    p.add_argument("--outer-maximum", type=int, default=500)
    p.add_argument("--outer-dvclose", type=float, default=1e-2, help="head closure (ft) of every run")
    p.add_argument("--kv-layers", type=str, default="",
                   help="comma-separated 1-based layers whose vertical K gets its own multiplier")
    args = p.parse_args()
    import flopy
    from scipy import ndimage

    kv_layers = tuple(int(v) for v in args.kv_layers.split(",") if v.strip())
    names, lower, upper, fd_steps = layout(kv_layers)
    m = bc.load_regional(args.extract_dir)
    a = bc.regional_arrays(m)
    h_nwt = bc.load_nwt_heads(args.nwt_heads, float(m.bas6.hnoflo))
    table = bc.read_table_1_7()
    nwis = bc.read_nwis_wells(bc.NWIS_CORRIDOR, table)
    args.work_dir.mkdir(parents=True, exist_ok=True)
    R = Runner(m, a, h_nwt, args.nwt_cbb, args.work_dir, table, args.outer_maximum, kv_layers, args.outer_dvclose)
    if args.start_heads is not None:
        R.strt = bc.full_heads(flopy.utils.HeadFile(str(args.start_heads)).get_data(),
                               bc.corridor_window(R.keep_col), a["botm"].shape)
    keep = R.keep_col[table["i"], table["j"]]
    val = validation_mask(table["i"], table["j"]) & keep
    cal = ~validation_mask(table["i"], table["j"]) & keep
    logger.info("table 1.7 wells in the corridor: %d calibration, %d validation", cal.sum(), val.sum())
    units = np.array([f"L{k + 1:02d}_{bc.UNITS[k]}" for k in table["k"]])
    # distance (cells) from each well's column to the nearest column outside the corridor
    cut_dist = ndimage.distance_transform_edt(R.keep_col)[table["i"], table["j"]]

    def residuals(rec, subset):
        return rec["_sim"][subset] - table["obs"][subset]

    def scores(rec):
        out = {}
        for nm, sub in (("calibration", cal), ("validation", val)):
            ok = sub & np.isfinite(rec["_sim"])
            out[nm] = mc.stats_by_group(rec["_sim"][ok], table["obs"][ok], units[ok])
        return out

    def diagnostics(rec):
        """Extra scores of one run: NWIS wells, distance to the cut, water-table wells, dry cells,
        and each unit's share of the calibration sum of squares."""
        info, h, sim = rec["_info"], rec["_h"], rec["_sim"]
        mg, idomain = info["_merge"], info["_idomain"]
        host = mg.host[table["k"], table["i"], table["j"]]
        ok = keep & np.isfinite(sim) & (host >= 0)
        hk = np.maximum(host, 0)
        tops = mc.cell_tops(a["top"], mg.botm)
        bot_h = mg.botm[hk, table["i"], table["j"]]
        top_h = tops[hk, table["i"], table["j"]]
        dry = sim < bot_h
        upper_active = np.argmax(idomain == 1, axis=0)[table["i"], table["j"]]
        wt = ok & (hk == upper_active) & (table["obs"] >= bot_h) & (table["obs"] <= top_h)
        r = sim - table["obs"]
        sse_cal = {u: float((r[cal & ok & (units == u)] ** 2).sum()) for u in np.unique(units[cal & ok])}
        tot = sum(sse_cal.values())
        near = ok & (cut_dist < CUT_DISTANCE_CELLS)
        far = ok & (cut_dist >= CUT_DISTANCE_CELLS)
        out = {"wells_in_dry_cells": {"calibration": int((cal & ok & dry).sum()),
                                      "validation": int((val & ok & dry).sum())},
               "calibration_without_dry_cells": mc.error_stats(sim[cal & ok & ~dry], table["obs"][cal & ok & ~dry]),
               "validation_without_dry_cells": mc.error_stats(sim[val & ok & ~dry], table["obs"][val & ok & ~dry]),
               f"all_wells_{CUT_DISTANCE_CELLS}_or_more_cells_from_cut": mc.error_stats(sim[far], table["obs"][far]),
               f"all_wells_under_{CUT_DISTANCE_CELLS}_cells_from_cut": mc.error_stats(sim[near], table["obs"][near]),
               "water_table_wells": {
                   "rule": "host cell is the uppermost active cell of its column and the measured head lies "
                           "between its bottom and top",
                   "calibration": mc.error_stats(sim[cal & wt], table["obs"][cal & wt]),
                   "validation": mc.error_stats(sim[val & wt], table["obs"][val & wt])},
               "wells_scored_in_a_host_cell_of_another_layer": int((ok & (host != table["k"])).sum()),
               "calibration_sse_share_by_unit": {u: v / tot for u, v in sse_cal.items()}}
        full = bc.score(h, info, table, nwis, h_nwt, a["top"], a["botm"],
                        (a["ibound"] != 0) & (np.abs(h_nwt) < mc.DRY_ABS))
        out["nwis_not_in_table"] = full.get("nwis_not_in_table")
        return out

    cache: dict = {}

    def evaluate(x, label):
        key = tuple(np.round(x, 10))
        if key not in cache:
            rec = R.run(np.asarray(x, float), label)
            rec["scores"] = scores(rec) if "_sim" in rec else None
            cache[key] = rec
        return cache[key]

    def cal_res(rec):
        r = residuals(rec, cal)
        return np.where(np.isfinite(r), r, 0.0)      # wells without a host cell; the same in every run

    def sse_of(rec):
        return float((cal_res(rec) ** 2).sum()) if usable(rec) else float("inf")

    def run_many(xs, label):
        with ThreadPoolExecutor(max_workers=args.parallel) as ex:
            return list(ex.map(lambda x: evaluate(x, label), xs))

    x0 = np.zeros(len(names))
    base = evaluate(x0, "base")
    if not usable(base):
        raise RuntimeError("the base run did not converge; calibration not started")
    if args.warm_start:
        R.strt = base["_h"]                   # start later runs from the base heads
    elif args.start_heads is not None:
        R.strt = None
    trace = [{"iteration": 0, "run": base["run"], "x": x0.tolist(),
              "cal_rmse": base["scores"]["calibration"]["all"]["rmse_ft"],
              "val_rmse": base["scores"]["validation"]["all"]["rmse_ft"]}]
    jac_log: list[dict] = []
    trace_free: list[list[str]] = []       # parameters held fixed for low sensitivity, per call

    def jacobian(x, rec):
        def shifted(n, step):
            xp = np.array(x, float)
            xp[n] += step
            return xp

        steps = []
        for n in range(len(x)):
            step = fd_steps[n]
            if not lower[n] <= x[n] + step <= upper[n]:
                step = -step
            steps.append(step)
        recs = run_many([shifted(n, s) for n, s in enumerate(steps)], "jacobian")
        retried = []
        for n, rc in enumerate(recs):
            if usable(rc):
                continue
            step = -steps[n]                     # one retry with the step reversed
            if not lower[n] <= x[n] + step <= upper[n]:
                raise RuntimeError(f"Jacobian run {rc['run']} ({names[n]}) did not converge and cannot be reversed")
            rc2 = evaluate(shifted(n, step), "jacobian")
            if not usable(rc2):
                raise RuntimeError(f"Jacobian runs {rc['run']} and {rc2['run']} ({names[n]}, both step signs) "
                                   "did not converge; the sensitivities would be meaningless")
            retried.append({"parameter": names[n], "failed_run": rc["run"], "retry_run": rc2["run"], "step": step})
            recs[n], steps[n] = rc2, step
        jac_log.append({"x": np.asarray(x).tolist(), "steps": steps, "runs": [rc["run"] for rc in recs],
                        "retried": retried})
        r0 = cal_res(rec)
        return np.column_stack([(cal_res(rc) - r0) / st for rc, st in zip(recs, steps)])

    def candidates(x, J, r, lams):
        css = np.sqrt((J ** 2).mean(axis=0))
        free = css >= CSS_FREEZE_FRACTION * css.max()
        trace_free.append([names[n] for n in np.flatnonzero(~free)])
        return [lm_step(x, J, r, lm, free, lower, upper) for lm in lams]

    # Levenberg-Marquardt (Marquardt scaling), PEST-style: one Jacobian per iteration, three
    # damping values tried in parallel, two larger ones if none helps, the best accepted if it
    # lowers the calibration SSE.
    def lm_loop() -> str:
        nonlocal x, rec, lam, J, J_x
        for it in range(1, args.max_iterations + 1):
            J, J_x = jacobian(x, rec), np.array(x)
            r = cal_res(rec)
            sse0 = float((r ** 2).sum())
            lams = [lam / 10.0, lam, lam * 10.0]
            cands = candidates(x, J, r, lams)
            recs = run_many(cands, f"lm{it}")
            sse = [sse_of(rc) for rc in recs]
            if min(sse) >= sse0 * (1.0 - 1e-3):
                more = [lam * 100.0, lam * 1000.0]
                c2 = candidates(x, J, r, more)
                recs += run_many(c2, f"lm{it}_damped")
                sse += [sse_of(rc) for rc in recs[3:]]
                lams, cands = lams + more, cands + c2
            b = int(np.argmin(sse))
            trace.append({"iteration": it, "lambdas": lams, "sse_candidates": sse, "sse_before": sse0,
                          "held_for_low_sensitivity": trace_free[-1],
                          "candidate_runs": [rc["run"] for rc in recs],
                          "candidates_converged": [bool(rc["converged"]) for rc in recs], "chosen": b})
            if not np.isfinite(sse[b]):
                return "no candidate converged"
            if sse[b] >= sse0 * (1.0 - 1e-3):
                return "no calibration improvement"
            new = recs[b]
            c_old = rec["scores"]["calibration"]["all"]["rmse_ft"]
            v_old = rec["scores"]["validation"]["all"]["rmse_ft"]
            c_new = new["scores"]["calibration"]["all"]["rmse_ft"]
            v_new = new["scores"]["validation"]["all"]["rmse_ft"]
            trace[-1].update({"run": new["run"], "x": cands[b].tolist(), "cal_rmse": c_new, "val_rmse": v_new})
            logger.info("iteration %d: cal RMSE %.3f -> %.3f ft, val RMSE %.3f -> %.3f ft, multipliers %s", it,
                        c_old, c_new, v_old, v_new, np.round(np.exp(cands[b]), 3).tolist())
            if v_new > v_old and c_new < c_old:
                trace[-1]["rejected_for_validation"] = True
                return "validation error rose while calibration error fell; the previous point is kept"
            x, rec = cands[b], new
            lam = lams[b]
            if args.warm_start:
                R.strt = rec["_h"]                # later runs start from the accepted point's heads
        return "max_iterations"

    x, rec, lam = x0.copy(), base, args.lambda0
    J, J_x, stop, error = None, None, "max_iterations", None
    try:
        stop = lm_loop()
        if J_x is None or not np.array_equal(J_x, x):
            J, J_x = jacobian(x, rec), np.array(x)      # sensitivities at the final point
    except Exception as e:                             # runs that did not converge, or anything else
        error = f"{type(e).__name__}: {e}"
        stop = "stopped by an error: " + error
        logger.error(error)
        fatal = e if not isinstance(e, RuntimeError) else None
    else:
        fatal = None
    best = rec
    ident = {}
    if J is not None:
        bnd = np.isclose(J_x, lower) | np.isclose(J_x, upper)
        ident = identifiability(J, cal_res(evaluate(J_x, "jacobian")), names, bnd)   # cached: no new run
        ident["note"] = ("J = d(simulated head)/d(ln multiplier) in ft at the calibration wells, unweighted, "
                         "at jacobian_at_x (the final point unless the calibration stopped on an error)")
        ident["jacobian_at_x"] = J_x.tolist()
        np.savez_compressed(args.report.with_suffix(".jacobian.npz"), J=J, x=J_x, names=np.array(names),
                            well_rows=np.flatnonzero(cal))
    report = {"ai_assistance": "Calibrated with AI assistance (Claude Code).",
              "parameters": names, "groups_0based_layers": GROUPS, "kv_layers_1based": list(kv_layers),
              "bounds_multiplier": {n: [float(np.exp(lo)), float(np.exp(hi))]
                                    for n, lo, hi in zip(names, lower, upper)},
              "fd_steps_ln": dict(zip(names, fd_steps.tolist())), "css_freeze_fraction": CSS_FREEZE_FRACTION,
              "blocks": {"size_cells": BLOCK, "validation_rule": "(bi + 2*bj) % 4 == 0"},
              "n_calibration": int(cal.sum()), "n_validation": int(val.sum()),
              "stop_reason": stop, "error": error, "warm_start": bool(args.warm_start),
              "outer_dvclose_ft": args.outer_dvclose, "outer_maximum": args.outer_maximum,
              "final_multipliers": dict(zip(names, np.exp(x).tolist())),
              "base": {"scores": base["scores"], "run": base["run"], "diagnostics": diagnostics(base)},
              "final": {"scores": best["scores"], "run": best["run"], "diagnostics": diagnostics(best)},
              "trace": trace, "jacobians": jac_log, "identifiability": ident,
              "runs": [{k: v for k, v in h.items() if not k.startswith("_")} for h in R.history]}
    args.report.write_text(json.dumps(report, indent=2, default=str) + "\n")
    logger.info("wrote %s", args.report)
    if fatal is not None:
        raise fatal


if __name__ == "__main__":
    main()
