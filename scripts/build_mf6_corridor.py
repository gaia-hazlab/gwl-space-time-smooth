"""Build, run and score the native MODFLOW 6 corridor model (issue #295, step 2).

    python scripts/build_mf6_corridor.py --extract-dir <dir with SES_ss/ and externalfiles/> \
        --work-dir <out>/corridor --run --report <out>/corridor_base.json

The corridor model is the USGS SE Puget Sound steady-state model (SIR 2024-5026) cut to the
Rainier-Tacoma corridor box (EPSG:5070 -2000000 2900000 -1925000 2985000), with its sub-foot
cells merged into their vertical neighbours (``src/models/mf6_corridor.py`` explains both
changes). At the cut, a GHB per face carries the head of the regional MODFLOW-NWT solution (the
archive rerun of ``scripts/run_sepuget_nwt.sh``). The two streams that enter the corridor get
the NWT streamflow at the crossing as a specified inflow.

Scoring is against observed heads, never against NWT heads:

- the archive's 3,992 steady-state head targets (appendix table 1.7: 2005-15 mean measured head,
  model layer, row and column as assigned by the authors);
- NWIS wells in the corridor with water levels in 2005-15 that are not within 100 ft of a
  table 1.7 well: mean head = land-surface altitude minus mean depth to water, placed in the
  model cell that holds the bottom of the well.

Errors are simulated minus observed (positive = model too high), reported as mean error, MAE and
RMSE by aquifer unit (= archive model layer). The NWT rerun heads at the same wells are reported
alongside as the published model's own error.

Written with AI assistance (Claude Code).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from scripts import convert_sepuget_to_mf6 as conv  # noqa: E402
from src.data.fetch_usgs_sepuget_model import MODEL_CRS, RAW_DIR, TARGET_CRS  # noqa: E402
from src.models import mf6_corridor as mc  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# Hydrogeologic unit of each archive layer, from the Kh pilot-point rows of appendix table 1.12.
UNITS = ("MFLU", "AL1", "MFLV", "AL2", "A1", "A2", "A3", "B", "C", "D", "E", "F", "G")
NGVD29_TO_NAVD88_FT = 3.5      # [provisional, chosen by the agent] approximate constant shift near Tacoma
NWT_HEADS = Path("data/processed/usgs_sepuget_nwt/output/output.SES_ss/SES_ss.hds")
NWT_CBB = Path("data/processed/usgs_sepuget_nwt/output/output.SES_ss/SES_ss.cbb")
TABLE_1_7 = RAW_DIR / "ancillary" / "Appendix1_Tables" / "CSV" / "App1_Table1.7_SS_heads.csv"
NWIS_CORRIDOR = Path("data/processed/nwis_dtw_corridor_1980-01-01_2026-06-30_bbox_fv.parquet")
CELL_FT = 500.0


# --------------------------------------------------------------------------------------
# observations
# --------------------------------------------------------------------------------------

def read_table_1_7(path: Path = TABLE_1_7) -> dict:
    """Station id, x, y (EPSG:2286 ft), 0-based layer/row/column, measured and simulated head."""
    rows = list(csv.reader(io.StringIO(Path(path).read_text(encoding="utf-8-sig", errors="replace"))))
    hi = next(i for i, r in enumerate(rows) if r and r[0].strip() == "Station ID")
    cols = [c.replace("\n", " ") for c in rows[hi]]
    ix = {n: cols.index(n) for n in ("Calibration target name", "X-coordinate", "Y-coordinate", "Model layer",
                                    "Model row", "Model column", "Calibration group")}
    obs_i = next(i for i, c in enumerate(cols) if c.startswith("Average measured hydraulic head"))
    sim_i = next(i for i, c in enumerate(cols) if c.startswith("Simulated hydraulic head"))
    out = {k: [] for k in ("name", "x", "y", "k", "i", "j", "group", "obs", "table_sim")}
    for r in rows[hi + 1:]:
        try:
            vals = (r[ix["Calibration target name"]], float(r[ix["X-coordinate"]]), float(r[ix["Y-coordinate"]]),
                    int(r[ix["Model layer"]]) - 1, int(r[ix["Model row"]]) - 1, int(r[ix["Model column"]]) - 1,
                    r[ix["Calibration group"]], float(r[obs_i]), float(r[sim_i]))
        except (ValueError, IndexError):
            continue
        for key, v in zip(out, vals):
            out[key].append(v)
    return {k: np.array(v) for k, v in out.items()}


def read_nwis_wells(path: Path, table: dict, start: str = "2005-01-01", end: str = "2016-01-01",
                    min_distance_ft: float = 100.0) -> dict:
    """Mean 2005-15 head at NWIS wells (QC-passed field visits) that have a well depth and are not
    within ``min_distance_ft`` of a table 1.7 well. Head = land-surface altitude (NAVD 88; NGVD 29
    shifted by ``NGVD29_TO_NAVD88_FT``) minus the mean depth to water, in feet."""
    import pandas as pd
    from pyproj import Transformer

    d = pd.read_parquet(path)
    d = d[d.qc_ok & (d.date_pst >= start) & (d.date_pst < end)].dropna(subset=["well_depth_m", "land_surface_alt_m"])
    g = d.groupby("site_no").agg(dtw_m=("dtw_m", "mean"), n=("dtw_m", "size"), x=("x_5070", "first"),
                                 y=("y_5070", "first"), alt_m=("land_surface_alt_m", "first"),
                                 datum=("vertical_datum", "first"), depth_m=("well_depth_m", "first"),
                                 alt_acc_m=("alt_accuracy_m", "first"))
    x, y = Transformer.from_crs(TARGET_CRS, MODEL_CRS, always_xy=True).transform(g.x.values, g.y.values)
    alt_ft = g.alt_m.values / 0.3048006096 + np.where(g.datum.values == "NGVD29", NGVD29_TO_NAVD88_FT, 0.0)
    head = alt_ft - g.dtw_m.values / 0.3048006096
    bottom = alt_ft - g.depth_m.values / 0.3048006096
    tx, ty = table["x"], table["y"]
    near = np.array([np.min(np.hypot(tx - a, ty - b)) < min_distance_ft for a, b in zip(x, y)])
    keep = ~near
    return {"site": g.index.values[keep], "x": x[keep], "y": y[keep], "obs": head[keep],
            "bottom_ft": bottom[keep], "n_readings": g.n.values[keep], "alt_accuracy_m": g.alt_acc_m.values[keep],
            "n_dropped_near_table": int(near.sum()), "n_sites": int(len(g))}


def cell_of_xy(x, y, nrow: int = 416, ncol: int = 433):
    j = np.floor((np.asarray(x) - conv.XLL_FT) / CELL_FT).astype(int)
    i = nrow - 1 - np.floor((np.asarray(y) - conv.YLL_FT) / CELL_FT).astype(int)
    ok = (i >= 0) & (i < nrow) & (j >= 0) & (j < ncol)
    return i, j, ok


def layer_at_elevation(z, i, j, top, botm, idomain) -> np.ndarray:
    """Layer of the active cell (IDOMAIN 1) that holds elevation ``z`` in column (i, j); above the
    uppermost active cell -> that cell, below the lowest -> the lowest; -1 if the column has none."""
    tops = mc.cell_tops(top, botm)
    out = np.full(len(z), -1)
    for n, (zz, a, b) in enumerate(zip(z, i, j)):
        act = np.nonzero(idomain[:, a, b] == 1)[0]
        if act.size == 0:
            continue
        inside = [k for k in act if botm[k, a, b] <= zz <= tops[k, a, b]]
        out[n] = inside[0] if inside else (act[0] if zz > tops[act[0], a, b] else act[-1])
    return out


# --------------------------------------------------------------------------------------
# building the corridor model
# --------------------------------------------------------------------------------------

def load_regional(extract_dir: Path):
    m = conv.load_nwt(Path(extract_dir) / "SES_ss", "SES_ss.nam")
    return m


def regional_arrays(m) -> dict:
    ib = m.bas6.ibound.array
    hk = m.upw.hk.array.astype(float)
    return {"ibound": ib, "top": m.dis.top.array.astype(float), "botm": m.dis.botm.array.astype(float),
            "kh": hk, "kv": hk / m.upw.vka.array.astype(float),
            "laytyp": np.array([int(v > 0) for v in m.upw.laytyp.array]),
            "rech": m.rch.rech[0].array.astype(float)}


def crossing_inflows(blocks: dict, inside: np.ndarray, cbb_path: Path | None) -> tuple[dict, list]:
    """Specified inflow for each kept reach fed by a removed reach: the NWT ``STREAMFLOW OUT`` of
    the removed reach's cell, used only when that cell holds no other reach."""
    pk = blocks["packagedata"]
    cells = {}
    for p in pk:
        cells.setdefault(p[1], []).append(p[0])
    so = None
    if cbb_path is not None and Path(cbb_path).exists():
        import flopy

        so = flopy.utils.CellBudgetFile(str(cbb_path), precision="single").get_data(text="STREAMFLOW OUT")[0]
    inflow, log = {}, []
    for row in blocks["connectiondata"]:
        r = row[0]
        for c in row[1:]:
            if c < 0 and not inside[r] and inside[-c]:
                d = -c
                cell = pk[r][1]
                single = len(cells[cell]) == 1
                q = float(so[cell]) if (so is not None and single) else None
                log.append({"from_reach": int(r), "to_reach": int(d), "cell_klay_row_col": cell,
                            "nwt_streamflow_out_ft3d": q, "cell_holds_one_reach": single})
                if q is None:
                    raise ValueError(f"no usable NWT streamflow for the crossing {r} -> {d}: {log[-1]}")
                inflow[d] = inflow.get(d, 0.0) + q
    return inflow, log


def regional_face_flows(cbb_path: Path) -> tuple[np.ndarray, np.ndarray]:
    """NWT FLOW RIGHT FACE (to column j+1) and FLOW FRONT FACE (to row i+1), ft3/d."""
    import flopy

    cbb = flopy.utils.CellBudgetFile(str(cbb_path), precision="single")
    return (np.asarray(cbb.get_data(text="FLOW RIGHT FACE")[0], float),
            np.asarray(cbb.get_data(text="FLOW FRONT FACE")[0], float))


def clip_sfr(blocks: dict, keep_col: np.ndarray, host: np.ndarray, inflow: dict, r0: int, c0: int) -> dict:
    """Subset the regional SFR blocks to reaches in kept columns, renumbered, with each reach in
    its host layer and in window coordinates. Links to removed reaches are dropped; diversions
    need both ends kept."""
    pk = blocks["packagedata"]
    inside = np.array([bool(keep_col[p[1][1], p[1][2]]) for p in pk])
    new = -np.ones(len(pk), dtype=int)
    new[inside] = np.arange(int(inside.sum()))
    cons = {row[0]: list(row[1:]) for row in blocks["connectiondata"]}
    divs = [d for d in blocks["diversions"] if inside[d[0]] and inside[d[2]]]
    ndv = {}
    div_out = []
    for src, _, dst, cpr in divs:
        idv = ndv.get(src, 0)
        div_out.append((int(new[src]), idv, int(new[dst]), cpr))
        ndv[src] = idv + 1
    old_idv = {}
    for src, idv, dst, _ in blocks["diversions"]:
        old_idv[(src, idv)] = dst
    packagedata, connectiondata = [], []
    for r in np.nonzero(inside)[0]:
        p = list(pk[r])
        k, i, j = p[1]
        p[0] = int(new[r])
        p[1] = (int(host[k, i, j]), i - r0, j - c0)
        # connection entries: +u upstream, -d downstream (0-based; reach 0 is never downstream)
        links = [int(new[c]) if c > 0 else -int(new[-c]) for c in cons[r] if inside[abs(c)]]
        if any(c < 0 and new[-c] == 0 for c in cons[r] if inside[abs(c)]):
            raise NotImplementedError("reach 0 of the clipped network is downstream of another reach")
        p[9] = len(links)
        p[11] = ndv.get(r, 0)
        packagedata.append(tuple(p))
        connectiondata.append((int(new[r]), *[int(c) for c in links]))
    perioddata = []
    for rec in blocks["perioddata"]:
        r = rec[0]
        if not inside[r]:
            continue
        if rec[1] == "diversion":
            dst = old_idv[(r, rec[2])]
            if not inside[dst]:
                continue
            idv = next(d[1] for d in div_out if d[0] == new[r] and d[2] == new[dst])
            perioddata.append((int(new[r]), "diversion", idv, rec[3]))
        else:
            perioddata.append((int(new[r]), *rec[1:]))
    # a reach can carry one inflow record; a crossing adds to the segment's own specified inflow
    own = {rec[0]: n for n, rec in enumerate(perioddata) if rec[1] == "inflow"}
    for d, q in inflow.items():
        if int(new[d]) in own:
            n = own[int(new[d])]
            perioddata[n] = (perioddata[n][0], "inflow", float(perioddata[n][2]) + float(q))
        else:
            perioddata.append((int(new[d]), "inflow", float(q)))
    # MF6: the upstream fractions of a reach's non-diversion downstream reaches sum to one
    ustrf = {pd_[0]: pd_[10] for pd_ in packagedata}
    targets = {(d[0], d[2]) for d in div_out}
    for r, *links in connectiondata:
        down = [-c for c in links if c < 0 and (r, -c) not in targets]
        if down and abs(sum(ustrf[d] for d in down) - 1.0) > 1e-9:
            raise NotImplementedError(f"clipped reach {r}: upstream fractions of its downstream reaches "
                                      f"sum to {sum(ustrf[d] for d in down)}")
    return {"packagedata": packagedata, "connectiondata": connectiondata, "diversions": div_out,
            "perioddata": perioddata, "inside": inside, "new_index": new}


def convergence(ws: Path, name: str = "cor") -> dict:
    """``conv.mf6_convergence`` plus ``converged``: normal termination and no convergence failure
    reported (with the CONTINUE option MF6 terminates normally after a failure)."""
    out = conv.mf6_convergence(ws, name)
    lst = ws / "mfsim.lst"
    text = lst.read_text(errors="replace").lower() if lst.exists() else ""
    out["converged"] = bool(out["normal_termination"]) and "convergence failure" not in text \
        and "failed to meet solver convergence" not in text
    return out


def load_nwt_heads(path: Path, hnoflo: float) -> np.ndarray:
    """Heads of the regional MODFLOW-NWT run with its no-flow value turned into the 1e30 flag.

    The archive's BAS file gives 52 active cells a starting head of 1e30; the NWT rerun reports
    HNOFLO (999 ft) for them, as for inactive cells, so it treated them as no-flow cells. Read as
    a head, 999 ft would sit hundreds of feet above land surface."""
    import flopy

    h = np.array(flopy.utils.HeadFile(str(path)).get_data(), dtype=float)
    h[np.isclose(h, hnoflo)] = 1e30
    return h


def build_corridor(m, ws: Path, heads_ref: np.ndarray, cbb_path: Path | None, threshold_ft: float = 1.0,
                   kh_mult: np.ndarray | None = None, rch_mult: float = 1.0, strt: np.ndarray | None = None,
                   outer_maximum: int = 500, outer_dvclose: float = 1e-2, name: str = "cor",
                   arrays: dict | None = None, keep_col: np.ndarray | None = None, wet_start_ft: float = 0.0,
                   ims: str = "pr370", continue_run: bool = False, kv_mult: np.ndarray | None = None):
    """Write the corridor simulation in ``ws``. ``kh_mult`` and ``kv_mult`` multiply horizontal and
    vertical K per archive layer before thin cells are merged; the cut conductances use the
    multiplied horizontal K, since a multiplier applies to the whole unit, outside the cut too.
    ``rch_mult`` multiplies recharge. ``strt`` (full regional
    shape) overrides the starting heads (default: ``heads_ref``). ``wet_start_ft`` > 0 starts each
    convertible recharge cell (the uppermost active cell of a column) whose starting head is below
    its bottom at ``min(wet_start_ft, half its thickness)`` above its bottom. A unique steady-state
    solution would not depend on the starting heads, only the solver's path to it would; with
    cells that dry and rewet under Newton, uniqueness is not guaranteed (docs/mf6_corridor.md
    reports a restart test). Returns ``(sim, info)``."""
    import flopy

    a = arrays or regional_arrays(m)
    ib, top, botm = a["ibound"], a["top"], a["botm"]
    nlay, nrow, ncol = botm.shape
    # Cells the regional solution treats as no-flow (flagged heads) are inactive here too.
    noflow = (ib != 0) & ~(np.abs(heads_ref) < mc.DRY_ABS)
    active = (ib != 0) & ~noflow
    kh = a["kh"] * (1.0 if kh_mult is None else np.asarray(kh_mult, float).reshape(-1, 1, 1))
    kv = a["kv"] * (1.0 if kv_mult is None else np.asarray(kv_mult, float).reshape(-1, 1, 1))
    # Horizontal K of a merged cell is weighted by saturated thickness at the regional heads, so
    # placeholder cells that are dry in the regional solution add no transmissivity.
    tops0 = mc.cell_tops(top, botm)
    ok_h = active & (np.abs(heads_ref) < mc.DRY_ABS)
    conv3 = np.broadcast_to(a["laytyp"].reshape(-1, 1, 1) > 0, botm.shape)
    b_sat = np.where(ok_h, mc.saturated_thickness(np.where(ok_h, heads_ref, botm), tops0, botm, conv3), 0.0)
    mg = mc.merge_thin_cells(top, botm, active, kh, kv, a["laytyp"], threshold_ft, kh_weight_thickness=b_sat)
    if keep_col is None:
        keep_col = conv.corridor_mask(nrow, ncol, CELL_FT, CELL_FT) & active.any(axis=0)
    # Columns made only of placeholder cells stay thinner than the threshold after merging. Those
    # that hold no well, drain, general head or stream reach are removed (IDOMAIN 0).
    held = np.zeros(botm.shape, bool)
    for rec in [pkg.stress_period_data[0] for pkg in (m.wel, m.drn, m.ghb)] + [m.sfr.reach_data]:
        hk_ = mg.host[rec["k"], rec["i"], rec["j"]]
        ok_ = hk_ >= 0
        held[hk_[ok_], rec["i"][ok_], rec["j"][ok_]] = True
    dead = mg.notes["leftover_thin"] & ~held
    dead_any = np.zeros(botm.shape, bool)
    kk_, ii_, jj_ = np.nonzero(active)
    hk_all = mg.host[kk_, ii_, jj_]
    dead_any[kk_, ii_, jj_] = dead[hk_all, ii_, jj_]
    mg.idomain[dead_any] = 0
    mg.host[dead_any] = -1
    active_kept = active & ~dead_any
    r0, r1, c0, c1 = corridor_window(keep_col)
    win = (slice(None), slice(r0, r1 + 1), slice(c0, c1 + 1))
    keep3 = np.broadcast_to(keep_col, botm.shape)
    idomain = np.where(keep3, mg.idomain, 0)
    lost_cols = keep_col & ~(idomain == 1).any(axis=0)
    rech_lost = float((a["rech"] * lost_cols).sum() * CELL_FT * CELL_FT * rch_mult)
    info: dict = {"window_rows_cols_0based": [r0, r1, c0, c1], "threshold_ft": threshold_ft,
                  "thin_cells_before": mg.n_thin_before, "cells_merged_away": mg.n_merged,
                  "thin_cells_left": mg.n_thin_after, "columns_changed": mg.columns_changed,
                  "cells_merged_away_in_corridor": int(((idomain == -1) & keep3).sum()),
                  "active_cells_regional": int(active.sum()),
                  "regional_noflow_cells_made_inactive": int(noflow.sum()),
                  "regional_noflow_cells_made_inactive_in_corridor": int((noflow & keep3).sum()),
                  "active_cells_corridor": int((idomain == 1).sum()),
                  "kept_columns": int((keep_col & ~lost_cols).sum()),
                  "columns_removed_whole": int(lost_cols.sum()),
                  "placeholder_only_cells_removed_in_corridor": int((dead & keep3).sum()),
                  "placeholder_only_cells_kept_for_boundaries_in_corridor":
                      int((mg.notes["leftover_thin"] & held & keep3).sum()),
                  "recharge_lost_on_removed_columns_ft3d": rech_lost}

    sim = flopy.mf6.MFSimulation(sim_name=name, sim_ws=str(ws), exe_name="mf6",
                                 continue_=True if continue_run else None)
    flopy.mf6.ModflowTdis(sim, time_units="DAYS", nper=1, perioddata=[(1.0, 1, 1.0)])
    # "pr370": the converter's default (delta-bar-delta 0.9 / 5e-3 / 0.5 / 1e-3, ILU(0)), PR #370.
    # "strong": the same nonlinear settings with an ILUT(5, 1e-4) preconditioner, two
    # orthogonalizations, 500 inner iterations and residual backtracking (MF6's COMPLEX values).
    lin = dict(inner_maximum=300, preconditioner_levels=0, number_orthogonalizations=0)
    bt = {}
    dbd = dict(under_relaxation_theta=0.9, under_relaxation_kappa=5e-3, under_relaxation_gamma=0.5,
               under_relaxation_momentum=1e-3)
    if ims == "dbd2":
        # MF6's COMPLEX delta-bar-delta values: slower growth of the relaxation factor, no memory
        dbd = dict(under_relaxation_theta=0.8, under_relaxation_kappa=1e-4, under_relaxation_gamma=0.0,
                   under_relaxation_momentum=0.0)
    elif ims == "strong":
        lin = dict(inner_maximum=500, preconditioner_levels=5, preconditioner_drop_tolerance=1e-4,
                   number_orthogonalizations=2)
        bt = dict(backtracking_number=20, backtracking_tolerance=1.05, backtracking_reduction_factor=0.1,
                  backtracking_residual_limit=2e-3)
    elif ims not in ("pr370", "dbd2"):
        raise ValueError(f"unknown IMS setting {ims!r}")
    flopy.mf6.ModflowIms(sim, print_option="SUMMARY", linear_acceleration="BICGSTAB",
                         outer_maximum=outer_maximum, outer_dvclose=outer_dvclose,
                         inner_dvclose=1e-3, rcloserecord=1e2, csv_outer_output_filerecord=f"{name}.ims.csv",
                         under_relaxation="DBD", relaxation_factor=0.0, reordering_method="NONE",
                         scaling_method="NONE", **dbd, **lin, **bt)
    info["ims"] = ims
    gwf = flopy.mf6.ModflowGwf(sim, modelname=name, save_flows=True, newtonoptions="NEWTON UNDER_RELAXATION")
    nr, nc = r1 - r0 + 1, c1 - c0 + 1
    flopy.mf6.ModflowGwfdis(gwf, length_units="FEET", nlay=nlay, nrow=nr, ncol=nc, delr=CELL_FT, delc=CELL_FT,
                            top=top[r0:r1 + 1, c0:c1 + 1], botm=mg.botm[win], idomain=idomain[win],
                            xorigin=conv.XLL_FT + c0 * CELL_FT, yorigin=conv.YLL_FT + (nrow - 1 - r1) * CELL_FT)
    h0 = heads_ref if strt is None else strt
    h0 = conv.starting_heads(np.where(np.abs(h0) > conv.DRY_ABS, 1e30, h0), ib, top, mg.botm)
    if wet_start_ft > 0:
        ktop = np.argmax(idomain == 1, axis=0)
        jj_, ii_ = np.meshgrid(np.arange(ncol), np.arange(nrow))
        has = (idomain == 1).any(axis=0)
        bt = mg.botm[ktop, ii_, jj_]
        tp = mc.cell_tops(top, mg.botm)[ktop, ii_, jj_]
        dry0 = has & (mg.icelltype[ktop, ii_, jj_] > 0) & (h0[ktop, ii_, jj_] < bt)
        lift = bt + np.minimum(wet_start_ft, 0.5 * (tp - bt))
        h0[ktop[dry0], ii_[dry0], jj_[dry0]] = lift[dry0]
        info["wet_start_cells"] = int(dry0.sum())
    flopy.mf6.ModflowGwfic(gwf, strt=h0[win])
    flopy.mf6.ModflowGwfnpf(gwf, icelltype=mg.icelltype[win], k=mg.kh[win], k33=mg.kv[win], save_flows=True)

    act1 = idomain == 1
    rch = conv.recharge_records(a["rech"] * rch_mult, act1.astype(int))
    rch = [((k, i - r0, j - c0), q) for (k, i, j), q in rch]
    flopy.mf6.ModflowGwfrch(gwf, maxbound=len(rch), stress_period_data={0: rch}, save_flows=True)
    info["recharge_ft3d"] = float(sum(q for _, q in rch) * CELL_FT * CELL_FT)

    dropped = {}
    for pkg, cls, fields, pname in ((m.wel, flopy.mf6.ModflowGwfwel, ("flux",), "wel"),
                                    (m.drn, flopy.mf6.ModflowGwfdrn, ("elev", "cond"), "drn"),
                                    (m.ghb, flopy.mf6.ModflowGwfghb, ("bhead", "cond"), "ghb")):
        rec = pkg.stress_period_data[0]
        recs, nd = [], 0
        for r in rec:
            k, i, j = int(r["k"]), int(r["i"]), int(r["j"])
            if not keep_col[i, j]:
                continue
            if not active[k, i, j] or mg.host[k, i, j] < 0:
                nd += 1
                continue
            recs.append(((int(mg.host[k, i, j]), i - r0, j - c0), *[float(r[f]) for f in fields]))
        kw = {"auto_flow_reduce": float(pkg.phiramp)} if pname == "wel" and getattr(pkg, "phiramp", None) else {}
        cls(gwf, maxbound=len(recs), stress_period_data={0: recs}, save_flows=True, pname=pname, **kw)
        dropped[pname] = nd
        info[f"{pname}_records"] = len(recs)
    info["records_dropped_in_inactive_cells"] = dropped

    keep_cells = active_kept & keep3
    # Removed placeholder-only cells are not neighbours: no cut face is drawn to them.
    lb = mc.lateral_boundary(keep_cells, active_kept, heads_ref, top, botm, kh, a["laytyp"], CELL_FT, CELL_FT)
    # MF6 refuses a GHB head below the bottom of its cell. Where the regional head outside is below
    # the bottom of the kept (host) cell, the face gets the regional face flow as a fixed flux.
    cut, flux_faces = [], []
    for r in lb:
        k, i, j = r["cell"]
        hk_ = int(mg.host[k, i, j])
        if r["bhead"] > mg.botm[hk_, i, j]:
            cut.append(((hk_, i - r0, j - c0), r["bhead"], r["cond"]))
        else:
            flux_faces.append((r, hk_))
    flopy.mf6.ModflowGwfghb(gwf, maxbound=len(cut), stress_period_data={0: cut}, save_flows=True,
                            pname="ghb_cut", filename=f"{name}.ghb_cut")
    info["cut_faces_ghb"] = len(cut)
    info["cut_faces_fixed_flux"] = len(flux_faces)
    if flux_faces:
        frf, fff = regional_face_flows(cbb_path)
        wel_cut = []
        for r, hk_ in flux_faces:
            (k, i, j), (_, i2, j2) = r["cell"], r["outside"]
            q_out = (frf[k, i, j] if j2 == j + 1 else -frf[k, i, j2] if j2 == j - 1 else
                     fff[k, i, j] if i2 == i + 1 else -fff[k, i2, j])
            wel_cut.append(((hk_, i - r0, j - c0), -float(q_out)))
        flopy.mf6.ModflowGwfwel(gwf, maxbound=len(wel_cut), stress_period_data={0: wel_cut}, save_flows=True,
                                pname="wel_cut", filename=f"{name}.wel_cut")
        info["cut_fixed_flux_net_in_ft3d"] = float(sum(q for _, q in wel_cut))

    sd, fixes = conv.repair_self_loops(m.sfr.reach_data, m.sfr.segment_data[0])
    blocks = conv.sfr2_to_mf6(m.sfr.reach_data, sd)
    inside = np.array([bool(keep_col[p[1][1], p[1][2]]) for p in blocks["packagedata"]])
    inflow, cross_log = crossing_inflows(blocks, inside, cbb_path)
    sb = clip_sfr(blocks, keep_col, mg.host, inflow, r0, c0)
    if conv.sfr_reach_cycle(sb["connectiondata"]):
        raise ValueError("clipped SFR network has a loop")
    flopy.mf6.ModflowGwfsfr(gwf, save_flows=True, length_conversion=(float(m.sfr.const) / 86400.0) ** 3,
                            time_conversion=86400.0, maximum_iterations=100, maximum_depth_change=1e-5,
                            budget_filerecord=f"{name}.sfr.bud", budgetcsv_filerecord=f"{name}.sfr.bud.csv",
                            nreaches=len(sb["packagedata"]), packagedata=sb["packagedata"],
                            connectiondata=sb["connectiondata"], diversions=sb["diversions"] or None,
                            perioddata={0: sb["perioddata"]})
    info["sfr"] = {"reaches": len(sb["packagedata"]), "diversions": len(sb["diversions"]),
                   "routing_repairs": fixes, "crossings_into_corridor": cross_log}
    flopy.mf6.ModflowGwfoc(gwf, head_filerecord=f"{name}.hds", budget_filerecord=f"{name}.cbc",
                           saverecord=[("HEAD", "LAST"), ("BUDGET", "LAST")], printrecord=[("BUDGET", "LAST")])
    info["_merge"] = mg
    info["_idomain"] = idomain
    info["_window"] = (r0, r1, c0, c1)
    return sim, info


def corridor_window(keep_col: np.ndarray) -> tuple[int, int, int, int]:
    """First and last row and column (0-based) of the rectangle holding the kept columns."""
    rows = np.nonzero(keep_col.any(axis=1))[0]
    cols = np.nonzero(keep_col.any(axis=0))[0]
    return int(rows[0]), int(rows[-1]), int(cols[0]), int(cols[-1])


def full_heads(h_win: np.ndarray, window: tuple, shape: tuple) -> np.ndarray:
    r0, r1, c0, c1 = window
    out = np.full(shape, 1e30)
    out[:, r0:r1 + 1, c0:c1 + 1] = h_win
    return out


# --------------------------------------------------------------------------------------
# scoring
# --------------------------------------------------------------------------------------

def simulated_at(h: np.ndarray, k, i, j, host: np.ndarray) -> np.ndarray:
    """Head of the cell that holds original cell (k, i, j) after merging."""
    kk = host[k, i, j]
    return np.where(kk >= 0, h[np.maximum(kk, 0), i, j], np.nan)


def score(h: np.ndarray, info: dict, table: dict, nwis: dict | None, h_nwt: np.ndarray,
          top: np.ndarray, botm_regional: np.ndarray, active_regional: np.ndarray,
          subset: np.ndarray | None = None, h_regional_mf6: np.ndarray | None = None) -> dict:
    """Error statistics (simulated minus observed) by unit for the table 1.7 wells in the kept
    columns (optionally only ``subset`` of them) and for the extra NWIS wells; the NWT rerun's
    errors at the same wells for reference."""
    mg, idomain = info["_merge"], info["_idomain"]
    keep = (idomain == 1).any(axis=0)
    k, i, j = table["k"], table["i"], table["j"]
    sel = keep[i, j] & (mg.host[k, i, j] >= 0)
    if subset is not None:
        sel &= subset
    sim = simulated_at(h, k[sel], i[sel], j[sel], mg.host)
    hn = h_nwt[k[sel], i[sel], j[sel]]
    units = np.array([f"L{kk + 1:02d}_{UNITS[kk]}" for kk in k[sel]])
    hostk = mg.host[k[sel], i[sel], j[sel]]
    dry = sim < mg.botm[hostk, i[sel], j[sel]]
    out = {"table_1_7": {"mf6": mc.stats_by_group(sim, table["obs"][sel], units),
                         "nwt_rerun_cell_heads": mc.stats_by_group(hn, table["obs"][sel], units),
                         "wells_in_dry_mf6_cells": int(dry.sum()), "n": int(sel.sum())}}
    if h_regional_mf6 is not None:
        out["table_1_7"]["mf6_regional_faithful_conversion"] = mc.stats_by_group(
            h_regional_mf6[k[sel], i[sel], j[sel]], table["obs"][sel], units)
    if nwis is not None and len(nwis["obs"]):
        ii, jj, ok = cell_of_xy(nwis["x"], nwis["y"])
        ok &= keep[np.clip(ii, 0, keep.shape[0] - 1), np.clip(jj, 0, keep.shape[1] - 1)]
        kk_m = layer_at_elevation(nwis["bottom_ft"][ok], ii[ok], jj[ok], top, mg.botm, idomain)
        kk_r = layer_at_elevation(nwis["bottom_ft"][ok], ii[ok], jj[ok], top, botm_regional,
                                  active_regional.astype(int))
        good = (kk_m >= 0) & (kk_r >= 0)
        simn = h[kk_m[good], ii[ok][good], jj[ok][good]]
        nwtn = h_nwt[kk_r[good], ii[ok][good], jj[ok][good]]
        obs = nwis["obs"][ok][good]
        unit_n = np.array([f"L{q + 1:02d}_{UNITS[q]}" for q in kk_r[good]])
        out["nwis_not_in_table"] = {"mf6": mc.stats_by_group(simn, obs, unit_n),
                                    "nwt_rerun_cell_heads": mc.stats_by_group(nwtn, obs, unit_n),
                                    "n": int(good.sum()), "sites_2005_2015": nwis["n_sites"],
                                    "dropped_within_100ft_of_table": nwis["n_dropped_near_table"]}
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--extract-dir", type=Path, required=True)
    p.add_argument("--work-dir", type=Path, required=True)
    p.add_argument("--nwt-heads", type=Path, default=NWT_HEADS)
    p.add_argument("--nwt-cbb", type=Path, default=NWT_CBB)
    p.add_argument("--threshold-ft", type=float, default=1.0)
    p.add_argument("--outer-maximum", type=int, default=500)
    p.add_argument("--run", action="store_true")
    p.add_argument("--regional-mf6-heads", type=Path, default=None,
                   help="heads of the faithful regional conversion, scored on the same wells for reference")
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--ims", choices=["pr370", "dbd2", "strong"], default="pr370", help="solver settings")
    p.add_argument("--continue-run", action="store_true",
                   help="MF6 CONTINUE: write heads even if the solver misses its closure")
    p.add_argument("--start-heads", type=Path, default=None,
                   help="regional heads file to start from (default: the NWT heads)")
    p.add_argument("--wet-start-ft", type=float, default=0.0,
                   help="start dry convertible recharge cells this far above their bottom")
    args = p.parse_args()
    import flopy

    t0 = time.time()
    m = load_regional(args.extract_dir)
    a = regional_arrays(m)
    h_nwt = load_nwt_heads(args.nwt_heads, float(m.bas6.hnoflo))
    sim, info = build_corridor(m, args.work_dir, h_nwt, args.nwt_cbb, args.threshold_ft,
                               outer_maximum=args.outer_maximum, arrays=a, wet_start_ft=args.wet_start_ft,
                               ims=args.ims, continue_run=args.continue_run, strt=None if args.start_heads is None else
                               flopy.utils.HeadFile(str(args.start_heads)).get_data())
    sim.write_simulation(silent=True)
    logger.info("wrote %s in %.0f s", args.work_dir, time.time() - t0)
    report = {k: v for k, v in info.items() if not k.startswith("_")}
    report["ai_assistance"] = "Built, run and scored with AI assistance (Claude Code)."
    args.report.write_text(json.dumps(report, indent=2, default=str) + "\n")
    if args.run:
        t1 = time.time()
        ok, _ = sim.run_simulation(silent=True)
        report["run_seconds"] = time.time() - t1
        report["mf6"] = convergence(args.work_dir, "cor")
        if not ok:
            args.report.write_text(json.dumps(report, indent=2, default=str) + "\n")
            raise SystemExit(f"mf6 failed; see {args.work_dir / 'mfsim.lst'}")
        report["mf6_budget"] = conv.mf6_budget(args.work_dir / "cor.lst")
        h = full_heads(flopy.utils.HeadFile(str(args.work_dir / "cor.hds")).get_data(), info["_window"],
                       a["botm"].shape)
        table = read_table_1_7()
        nwis = read_nwis_wells(NWIS_CORRIDOR, table)
        h_reg = (flopy.utils.HeadFile(str(args.regional_mf6_heads)).get_data()
                 if args.regional_mf6_heads else None)
        report["scores"] = score(h, info, table, nwis, h_nwt, a["top"], a["botm"],
                                 (a["ibound"] != 0) & (np.abs(h_nwt) < mc.DRY_ABS),
                                 h_regional_mf6=h_reg)
    args.report.write_text(json.dumps(report, indent=2, default=str) + "\n")
    logger.info("wrote %s", args.report)


if __name__ == "__main__":
    main()
