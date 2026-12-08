"""Convert the USGS southeast Puget Sound MODFLOW-NWT model (SIR 2024-5026, archive
doi:10.5066/P9LU1PMQ) to MODFLOW 6, run it, and compare with what the archive publishes
(issue #295).

    pixi run python -m src.data.fetch_usgs_sepuget_model fetch
    pixi run python -m src.data.fetch_usgs_sepuget_model footprint
    pixi run python scripts/convert_sepuget_to_mf6.py --sim ss

The NWT input files are read with FloPy; nothing shipped in the archive is executed. The
MODFLOW 6 input is written by FloPy and run with the ``mf6`` of the pixi environment. The
pixi ``modflow6`` package does not ship ``mf5to6``, so the conversion is done here, package by
package:

=========  ==========================================================================
NWT        MODFLOW 6
=========  ==========================================================================
DIS, BAS6  DIS (feet, days), IDOMAIN = (IBOUND != 0); IC from the BAS starting heads
UPW        NPF, Newton with under-relaxation. LAYTYP > 0 becomes ICELLTYPE 1.
           LAYVKA = 1 everywhere, so K33 = HK / VKA. Vertical conductance stays on full
           cell thickness (the MF6 default, as in UPW).
           STO for transient periods (SS, SY; ICONVERT = ICELLTYPE).
RCH        RCH list on the uppermost active cell of each column (NRCHOP = 3)
WEL        WEL with AUTO_FLOW_REDUCE = PHIRAMP
DRN, GHB   DRN, GHB
SFR2       SFR. ICALC = 0 (specified depth; every segment of the steady-state model) becomes
           STATUS SIMPLE with STAGE = STRTOP + depth. ICALC = 1 (Manning depth, wide
           rectangular channel; 646 segments of the transient model) becomes STATUS ACTIVE
           with MANNING = ROUGHCH and LENGTH_CONVERSION = (CONST / 86400)**3. Width and
           depth are interpolated along each segment from the two end values. IUPSEG
           diversions become DIVERSIONS (IPRIOR 0 -> UPTO, -2 -> FRACTION, -1 -> THRESHOLD,
           -3 -> EXCESS). A segment whose OUTSEG is itself (archive segment 471) is routed to
           the segment it joins (repair_self_loops); a remaining loop is refused.
GAGE       SFR OBS ``downstream-flow`` at the gauged reaches
NWT        IMS (BICGSTAB, ILU(0)), OUTER_DVCLOSE 0.01 ft; the archive ran with HEADTOL 5 ft
=========  ==========================================================================

Two things the conversion cannot carry over, both read from the MODFLOW-NWT source
(``NWT1_solver.f``, ``gwf2sfr7_NWT.f``, github.com/MODFLOW-ORG/mfnwt, master branch; the
archive's own ``source.zip`` was not downloaded):

- Horizontal conductance. NWT multiplies a harmonic-mean K by the thickness and saturation of
  the upstream cell. MF6 with Newton takes the harmonic mean of the two cells'
  transmissivities, then the upstream saturation. Next to a thin cell the two differ by
  orders of magnitude, and 28% of this model's active cells are under 1 ft thick.
- Streams without inflow. With ICALC = 0, NWT lets a reach that receives no flow gain water
  whenever the aquifer head is above the streambed top. An MF6 SIMPLE reach gains only above
  its specified stage, which is higher by the stream depth.

So the MF6 model is a different discretization of the same inputs, and its steady state is
not expected to equal the archived one.

What the comparison uses. ``output.zip`` (10.6 GB, the archived NWT heads, budget and
listing files) was not downloaded. Three published products stand in for it:

- ``SES_ss/SES_ss_last.hds`` in ``model.zip``: the heads the published steady-state run starts
  from, described in the readme as the final heads of a previous run of the same model. This
  is a proxy for the published head solution, not the solution itself.
- ``Zonebudget/zonbud_SES_ss.lst`` in ``ancillary.zip``: ZONEBUDGET output computed from the
  published ``SES_ss.cbb``. Its zones cover every active cell, so summing the package terms
  over zones gives the published model budget.
- ``Appendix1_Tables/CSV/App1_Table1.7_SS_heads.csv``: simulated steady-state heads at the
  calibration wells.

``--at-archived-heads`` skips the solve and evaluates the converted model's budget at the
archived heads. That separates what the conversion reads (recharge, wells, drains, general
heads, streams) from what the MF6 solver then does with it.

The transient model converts too. ``--max-periods N`` loads a copy of the archive cut to its
first N stress periods (``write_nwt_copy``), which ``scripts/run_sepuget_nwt.sh`` can also run in
MODFLOW-NWT; ``--nwt-heads`` then compares the two at the end of the run.

Written with AI assistance (Claude, acting as the gaia Scientific Coder agent).
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import shutil
import sys
import zipfile
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.data.fetch_usgs_sepuget_model import (  # noqa: E402
    CORRIDOR_BBOX, MODEL_CRS, RAW_DIR, TARGET_CRS, safe_extract,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

IPRIOR_TO_CPRIOR = {0: "UPTO", -1: "THRESHOLD", -2: "FRACTION", -3: "EXCESS"}
DRY_ABS = 1.0e20            # |head| above this in an NWT heads file is a dry or no-flow flag
DEFAULT_MANNING = 0.035     # required by the MF6 SFR input; unused by STATUS SIMPLE reaches
ALT_CELL_AVERAGING = ("LOGARITHMIC", "AMT-LMK", "AMT-HMK")   # NPF values MF6 6.7.0 accepts
# Model grid origin (lower-left corner, EPSG:2286 US survey feet), from modelgeoref.txt.
XLL_FT, YLL_FT = 1089289.865537, 562802.71513


# --------------------------------------------------------------------------------------
# reading the NWT model
# --------------------------------------------------------------------------------------

def extract_model(raw_dir: Path, sim: str, dest: Path | None = None) -> Path:
    """Unpack one simulation directory plus the shared ``externalfiles`` from model.zip into
    ``dest`` (default ``raw_dir/model``)."""
    dest = raw_dir / "model" if dest is None else dest
    zpath = raw_dir / "model.zip"
    with zipfile.ZipFile(zpath) as z:
        names = [n for n in z.namelist() if n.startswith((f"SES_{sim}/", "externalfiles/"))]
        todo = [n for n in names if not (dest / n).exists()]
    if todo:
        safe_extract(zpath, dest, todo)
    return dest / f"SES_{sim}"


def write_nwt_copy(sim_dir: Path, dest_root: Path, nper: int | None = None,
                   drop: tuple[str, ...] = ("HOB",)) -> Path:
    """A runnable copy of an archive simulation folder for MODFLOW-NWT and FloPy on Linux.

    ``dest_root/model/<sim>`` gets the name file with Windows path separators turned into ``/``,
    and symbolic links to every other input file; ``dest_root/model/externalfiles`` links to the
    archive's shared folder and ``dest_root/output/output.<sim>`` is created for the listing and
    output files the name file sends there. With ``nper``, NPER in the DIS file is cut to that many
    stress periods (MODFLOW then reads only those periods from every package) and the packages
    in ``drop`` are left out of the name file; HOB is dropped by default because its observation
    times can lie after the cut. The archive files are not modified."""
    sim_dir = Path(sim_dir)
    name = sim_dir.name
    out_sim = Path(dest_root) / "model" / name
    out_sim.mkdir(parents=True, exist_ok=True)
    (Path(dest_root) / "output" / f"output.{name}").mkdir(parents=True, exist_ok=True)
    ext = Path(dest_root) / "model" / "externalfiles"
    if not ext.exists():
        ext.symlink_to((sim_dir.parent / "externalfiles").resolve(), target_is_directory=True)
    nam = sim_dir / f"{name}.nam"
    dis_file = None
    lines = []
    for line in nam.read_text().splitlines():
        line = line.replace("\\", "/")
        tok = line.split()
        if tok and nper is not None and tok[0].upper() in drop:
            continue
        if tok and tok[0].upper() == "DIS":
            dis_file = tok[2]
        lines.append(line)
    def _write(path: Path, text: str) -> None:
        if path.is_symlink():          # never write through a link into the archive
            path.unlink()
        path.write_text(text)

    _write(out_sim / nam.name, "\n".join(lines) + "\n")
    for f in sim_dir.iterdir():
        target = out_sim / f.name
        if f.name == nam.name or (nper is not None and f.name == dis_file):
            continue
        if target.is_symlink():
            continue
        if target.exists():            # a truncated DIS left by an earlier call with nper
            target.unlink()
        target.symlink_to(f.resolve())
    if nper is not None:
        if dis_file is None:
            raise ValueError(f"{nam} has no DIS entry")
        text = (sim_dir / dis_file).read_text().splitlines(keepends=True)
        i = next(n for n, t in enumerate(text) if t.strip() and not t.lstrip().startswith("#"))
        tok = text[i].split()
        if int(tok[3]) < nper:
            raise ValueError(f"the model has {tok[3]} stress periods, fewer than {nper}")
        tok[3] = str(nper)
        text[i] = " " + "  ".join(tok) + "\n"
        _write(out_sim / dis_file, "".join(text))
    return out_sim


def load_nwt(ws: Path, namefile: str):
    import flopy

    return flopy.modflow.Modflow.load(namefile, model_ws=str(ws), version="mfnwt",
                                      check=False, forgive=False, verbose=False)


# --------------------------------------------------------------------------------------
# package conversions (pure functions of FloPy objects and arrays; tested on a toy model)
# --------------------------------------------------------------------------------------

def uppermost_active_layer(ibound: np.ndarray) -> np.ndarray:
    """Index of the first layer with IBOUND != 0 in each column, -1 where there is none."""
    active = ibound != 0
    first = active.argmax(axis=0)
    return np.where(active.any(axis=0), first, -1)


def starting_heads(strt: np.ndarray, ibound: np.ndarray, top: np.ndarray, botm: np.ndarray) -> np.ndarray:
    """BAS starting heads with dry flags (|h| > 1e20) in active cells replaced by the head of the
    nearest unflagged active cell below in the same column, or by the cell top if there is none.
    Starting such a cell at its top, far above the water table, costs the Newton solver many
    under-relaxed iterations."""
    cell_top = np.concatenate([top[None], botm[:-1]])
    out = np.array(strt, dtype=float)
    flagged = (np.abs(out) > DRY_ABS) & (ibound != 0)
    usable = (ibound != 0) & ~flagged
    for k, i, j in zip(*np.nonzero(flagged)):
        below = np.nonzero(usable[k + 1:, i, j])[0]
        out[k, i, j] = out[k + 1 + below[0], i, j] if below.size else cell_top[k, i, j]
    out[ibound == 0] = 0.0
    return out


def list_records(spd, ibound: np.ndarray, fields: tuple[str, ...]) -> tuple[list, int]:
    """MF6 list records ``((k, i, j), *fields)`` from an MF2005 stress-period recarray.
    Records in inactive cells are dropped (MF2005 ignores them, MF6 rejects them)."""
    keep = ibound[spd["k"], spd["i"], spd["j"]] != 0
    s = spd[keep]
    cols = [s[f].astype(float).tolist() for f in fields]
    cells = zip(s["k"].tolist(), s["i"].tolist(), s["j"].tolist())
    return [(c, *vals) for c, *vals in zip(cells, *cols)], int((~keep).sum())


def recharge_records(rech: np.ndarray, ibound: np.ndarray) -> list:
    """NRCHOP = 3: recharge goes to the uppermost active cell of each column."""
    lay = uppermost_active_layer(ibound)
    i, j = np.nonzero((lay >= 0) & (rech != 0.0))
    return [((int(k), int(a), int(b)), float(r)) for k, a, b, r in zip(lay[i, j], i, j, rech[i, j])]


def thin_passthrough_mask(m, min_thick_ft: float, nper: int) -> np.ndarray:
    """Active cells thinner than ``min_thick_ft`` that can become MF6 vertical pass-through cells
    (IDOMAIN = -1): an active cell above and below in the column, and no boundary record (WEL,
    DRN, GHB, SFR reach, or recharge on the uppermost active cell) in the cell. The cell is then
    removed from the solve and its upper and lower neighbours are connected directly, so the
    horizontal conductance of a sub-foot sliver no longer enters the matrix."""
    ib = m.bas6.ibound.array
    top, botm = m.dis.top.array, m.dis.botm.array
    thick = np.concatenate([top[None], botm[:-1]]) - botm
    active = ib != 0
    above = np.cumsum(active, axis=0) - active > 0                     # an active cell above
    below = np.cumsum(active[::-1], axis=0)[::-1] - active > 0         # an active cell below
    mask = active & (thick < min_thick_ft) & above & below
    held = np.zeros_like(mask)
    for pkg in (m.wel, m.drn, m.ghb):
        if pkg is None:
            continue
        for k in range(nper):
            rec = pkg.stress_period_data[k]
            if rec is not None:
                held[rec["k"], rec["i"], rec["j"]] = True
    if m.sfr is not None:
        rd = m.sfr.reach_data
        held[rd["k"], rd["i"], rd["j"]] = True
    lay = uppermost_active_layer(ib)
    i, j = np.nonzero(lay >= 0)
    held[lay[i, j], i, j] = True
    return mask & ~held


def repair_self_loops(reach_data, segment_data, max_drop_ft: float = 0.01) -> tuple[np.ndarray, list]:
    """Reroute SFR2 segments whose OUTSEG is the segment itself.

    A segment that drains into itself is a closed loop: NWT circulates water around it and MF6
    reports a circular dependency. The loop's outflow is sent to the segment it physically joins,
    defined as the one headwater segment (no segment drains into it and it is not a diversion)
    whose first reach lies in the same row and column as the loop's last reach, with a streambed
    top no higher than that reach's (``max_drop_ft`` of tolerance). If there is no such segment, or
    more than one, the loop segment is made terminal (OUTSEG = 0) and its outflow leaves the network.

    In the SE Puget Sound archive, segment 471 is the only self-loop; its last reach and the first
    reach of headwater segment 472 share row 268, column 289 (1-based) and a streambed top of
    700.48 ft, so 471 is routed to 472.

    Returns a repaired copy of ``segment_data`` and one record per repaired segment."""
    sd = np.array(segment_data, copy=True)
    loops = np.nonzero(sd["outseg"] == sd["nseg"])[0]
    if loops.size == 0:
        return sd, []
    rd = reach_data[np.lexsort((reach_data["ireach"], reach_data["iseg"]))]
    first, last = {}, {}
    for x in rd:
        s = int(x["iseg"])
        cell = (int(x["i"]), int(x["j"]), float(x["strtop"]))
        first.setdefault(s, cell)
        last[s] = cell
    fed = {int(s["outseg"]) for s in sd if int(s["outseg"]) > 0 and int(s["outseg"]) != int(s["nseg"])}
    fed |= {int(s["nseg"]) for s in sd if int(s["iupseg"]) > 0}
    headwaters = [int(s) for s in sd["nseg"] if int(s) not in fed]
    fixes = []
    for idx in loops:
        s = int(sd["nseg"][idx])
        i, j, z = last[s]
        cand = [h for h in headwaters if h != s and first[h][:2] == (i, j) and first[h][2] <= z + max_drop_ft]
        new = cand[0] if len(cand) == 1 else 0
        sd["outseg"][idx] = new
        fixes.append({"segment": s, "outseg_in_archive": s, "outseg": new,
                      "rule": ("headwater segment whose first reach shares the cell of the loop's last reach"
                               if new else f"made terminal ({len(cand)} candidate segments)"),
                      "cell_row_col_1based": (i + 1, j + 1), "streambed_top_ft": z})
    return sd, fixes


def sfr_reach_cycle(connectiondata) -> list:
    """A list of reach numbers forming a downstream cycle in MF6 SFR connection data, or [] if
    the reach graph is acyclic. Downstream links are the negative entries of each row."""
    down = {int(row[0]): [-int(c) for c in row[1:] if int(c) < 0] for row in connectiondata}
    state = dict.fromkeys(down, 0)                      # 0 unvisited, 1 on the stack, 2 done
    for root in down:
        if state[root]:
            continue
        stack, path = [(root, iter(down[root]))], [root]
        state[root] = 1
        while stack:
            node, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                state[node] = 2
                stack.pop()
                path.pop()
            elif state.get(nxt, 2) == 1:
                return path[path.index(nxt):]
            elif state.get(nxt, 2) == 0:
                state[nxt] = 1
                stack.append((nxt, iter(down[nxt])))
                path.append(nxt)
    return []


def sfr2_to_mf6(reach_data, segment_data, manning: float = DEFAULT_MANNING) -> dict:
    """Translate SFR2 reach and segment data (one stress period) to MF6 SFR blocks.

    ICALC = 0 (specified stream depth) becomes STATUS SIMPLE with a specified STAGE.
    ICALC = 1 (depth from Manning's equation for a wide rectangular channel) becomes an ACTIVE
    reach with the segment's channel roughness (ROUGHCH), the reach slope and the width
    interpolated to the reach midpoint. MF6 SFR without cross-section data computes depth the
    same way (wetted perimeter = width), from the midpoint flow less half the reach leakage, as
    GWF2SFR7FM does. Other ICALC values are refused. Reach indices in the result are 0-based, in
    (segment, reach) order. The reach graph must be acyclic; run ``repair_self_loops`` first.

    Returns ``packagedata``, ``connectiondata``, ``diversions``, ``perioddata`` (lists in FloPy
    layout), ``first``/``last`` (segment number -> reach index),
    ``outflow_lost_into_diversion_segment`` (pairs ``(segment, outseg)``), ``sink_reaches`` and
    ``icalc`` (per reach).
    """
    seg = {int(s["nseg"]): s for s in segment_data}
    if any(int(s["icalc"]) not in (0, 1) for s in seg.values()):
        raise NotImplementedError("only ICALC = 0 and ICALC = 1 segments are converted")
    if any(int(s["icalc"]) == 1 and not float(s["roughch"]) > 0.0 for s in seg.values()):
        raise ValueError("an ICALC = 1 segment has ROUGHCH <= 0 (NWT stops on this too)")
    order = np.lexsort((reach_data["ireach"], reach_data["iseg"]))
    rd = reach_data[order]
    iseg = rd["iseg"].astype(int)
    nreach = len(rd)

    first, last = {}, {}
    for r, s in enumerate(iseg):
        first.setdefault(int(s), r)
        last[int(s)] = r
    missing = set(seg) - set(first)
    if missing:
        raise ValueError(f"segments without reaches: {sorted(missing)[:5]}")

    # width and depth at each reach midpoint, linear along the segment (SFR2, ICALC = 0)
    width = np.empty(nreach)
    depth = np.empty(nreach)
    for s, r0 in first.items():
        r1 = last[s] + 1
        length = rd["rchlen"][r0:r1].astype(float)
        frac = (np.cumsum(length) - 0.5 * length) / length.sum()
        width[r0:r1] = seg[s]["width1"] + frac * (seg[s]["width2"] - seg[s]["width1"])
        depth[r0:r1] = seg[s]["depth1"] + frac * (seg[s]["depth2"] - seg[s]["depth1"])

    upstream = [[] for _ in range(nreach)]
    downstream = [[] for _ in range(nreach)]
    for s, r0 in first.items():
        for r in range(r0, last[s]):
            downstream[r].append(r + 1)
            upstream[r + 1].append(r)
    # Routing rules below follow GWF2SFR7FM in the MODFLOW-NWT source (gwf2sfr7_NWT.f):
    # a diversion segment (IUPSEG > 0) receives the diverted flow and nothing else, so the
    # outflow of a segment whose OUTSEG is a diversion segment leaves the stream network;
    # diversions from one segment are taken in segment order, each from the flow left by the
    # earlier ones (the MF6 rule as well); what is left goes to OUTSEG.
    diversions, ndv, lost = [], np.zeros(nreach, dtype=int), []
    ustrf = np.ones(nreach)
    for s in sorted(seg):
        out, iup = int(seg[s]["outseg"]), int(seg[s]["iupseg"])
        if out > 0 and int(seg[out]["iupseg"]) > 0:
            lost.append((s, out))
        elif out > 0:                                 # tributary junction
            downstream[last[s]].append(first[out])
            upstream[first[out]].append(last[s])
        if iup > 0:                                   # diversion from the last reach of IUPSEG
            src, dst = last[iup], first[s]
            downstream[src].append(dst)
            upstream[dst].append(src)
            ustrf[dst] = 0.0
            diversions.append((src, int(ndv[src]), dst, IPRIOR_TO_CPRIOR[int(seg[s]["iprior"])]))
            ndv[src] += 1

    if any(0 in d for d in downstream):
        # FloPy writes a downstream connection as the negative 1-based reach number and cannot
        # represent "-0" for the first reach.
        raise NotImplementedError("reach 0 is downstream of another reach")

    icalc = np.array([int(seg[int(s)]["icalc"]) for s in iseg], dtype=int)
    packagedata, connectiondata, perioddata = [], [], []
    for r in range(nreach):
        cell = (int(rd["k"][r]), int(rd["i"][r]), int(rd["j"][r]))
        rough = float(seg[int(iseg[r])]["roughch"]) if icalc[r] == 1 else manning
        packagedata.append([r, cell, float(rd["rchlen"][r]), float(width[r]), float(rd["slope"][r]),
                            float(rd["strtop"][r]), float(rd["strthick"][r]), float(rd["strhc1"][r]),
                            rough, 0, float(ustrf[r]), int(ndv[r])])
        if icalc[r] == 1:
            perioddata.append((r, "status", "active"))
        else:
            perioddata.append((r, "status", "simple"))
            perioddata.append((r, "stage", float(rd["strtop"][r] + depth[r])))

    # MF6 wants the upstream fractions of a reach's downstream reaches to sum to one, and a
    # diversion target must carry zero. A reach whose only downstream links are diversions
    # therefore gets a sink reach: same cell, zero bed conductivity, no downstream link. It
    # takes the flow left after the diversions out of the network, as SFR2 does.
    sinks = []
    for src in np.nonzero(ndv)[0].tolist():
        targets = {d[2] for d in diversions if d[0] == src}
        if set(downstream[src]) - targets:
            continue
        sink = len(packagedata)
        base = packagedata[src]
        packagedata.append([sink, base[1], 1.0, base[3], base[4], base[5], base[6], 0.0, manning, 0, 1.0, 0])
        perioddata.append((sink, "status", "simple"))
        perioddata.append((sink, "stage", base[5]))
        downstream[src].append(sink)
        upstream.append([src])
        downstream.append([])
        sinks.append(sink)
    for r, row in enumerate(packagedata):
        row[9] = len(upstream[r]) + len(downstream[r])
        connectiondata.append((r, *upstream[r], *[-d for d in downstream[r]]))
    cycle = sfr_reach_cycle(connectiondata)
    if cycle:
        segs = sorted({int(iseg[r]) for r in cycle if r < nreach})
        raise ValueError(f"SFR reaches form a closed loop (0-based reaches {cycle[:10]}, segments {segs}); "
                         "repair the routing first (repair_self_loops)")
    packagedata = [tuple(row) for row in packagedata]
    perioddata += sfr_flow_records(segment_data, first, diversions, skip_zero_inflow=True)
    return {"packagedata": packagedata, "connectiondata": connectiondata, "diversions": diversions,
            "perioddata": perioddata, "first": first, "last": last, "order": order,
            "outflow_lost_into_diversion_segment": lost, "sink_reaches": sinks,
            "icalc": np.concatenate([icalc, np.zeros(len(sinks), dtype=int)])}


def sfr_flow_records(segment_data, first: dict, diversions: list, skip_zero_inflow: bool = False) -> list:
    """Per-period SFR records that change with time: segment inflow and diversion rates.
    ``skip_zero_inflow`` leaves out zero inflows, which is the MF6 default in the first period."""
    seg = {int(s["nseg"]): s for s in segment_data}
    div_of = {dst: (src, idv) for src, idv, dst, _ in diversions}
    out = []
    for s in sorted(seg):
        flow = float(seg[s]["flow"])
        if int(seg[s]["iupseg"]) > 0:
            src, idv = div_of[first[s]]
            out.append((src, "diversion", idv, flow))
        elif flow != 0.0 or not skip_zero_inflow:
            out.append((first[s], "inflow", flow))
        for key, name in (("runoff", "runoff"), ("pptsw", "rainfall"), ("etsw", "evaporation")):
            if float(seg[s][key]) != 0.0:
                raise NotImplementedError(f"segment {s}: nonzero {key} is not converted")
    return out


# --------------------------------------------------------------------------------------
# building and running the MF6 simulation
# --------------------------------------------------------------------------------------

def build_mf6(m, ws: Path, name: str = "ses", exe_name: str = "mf6",
              outer_dvclose: float = 1e-2, inner_dvclose: float = 1e-3, inner_rclose: float = 1e2,
              outer_maximum: int = 500, max_periods: int | None = None, evaluate_only: bool = False,
              thin_passthrough_ft: float = 0.0, backtracking: bool = False, inner_maximum: int = 300,
              alt_cell_averaging: str | None = None):
    """Build the MF6 simulation for the loaded NWT model ``m`` in ``ws``. Returns
    ``(sim, notes)``; ``notes`` records what the conversion dropped or changed.

    ``evaluate_only`` builds a run that does not solve: one outer iteration whose head update
    is scaled by 1e-9, with CONTINUE so that mf6 writes its output. The listing budget is then
    the converted model's flows at the starting heads, which for the steady-state model are
    the archived NWT heads.

    ``alt_cell_averaging`` is None (the harmonic rule) or one of ``ALT_CELL_AVERAGING``, case
    ignored; any other value raises ValueError."""
    if alt_cell_averaging is not None:
        alt = str(alt_cell_averaging).upper()
        if alt not in ALT_CELL_AVERAGING:
            raise ValueError(f"alt_cell_averaging must be one of {ALT_CELL_AVERAGING} or None, "
                             f"got {alt_cell_averaging!r}")
        alt_cell_averaging = alt
    import flopy

    notes: dict = {}
    dis, bas, upw = m.dis, m.bas6, m.upw
    ib = bas.ibound.array
    top, botm = dis.top.array, dis.botm.array
    nper = dis.nper if max_periods is None else min(dis.nper, max_periods)
    steady = [bool(v) for v in dis.steady.array[:nper]]
    if dis.itmuni != 4 or dis.lenuni != 1:
        raise ValueError(f"expected days and feet, got ITMUNI {dis.itmuni}, LENUNI {dis.lenuni}")
    if not np.all(upw.layvka.array == 1) or not np.all(upw.chani.array == 1.0):
        raise NotImplementedError("conversion assumes LAYVKA = 1 and CHANI = 1 in every layer")

    sim = flopy.mf6.MFSimulation(sim_name=name, sim_ws=str(ws), exe_name=exe_name,
                                 continue_=True if evaluate_only else None)
    relax = ({"under_relaxation": "SIMPLE", "under_relaxation_gamma": 1e-9} if evaluate_only else
             # Delta-bar-delta. With kappa 1e-4 (the value used until 2026-12-06) the relaxation
             # weights collapse and the steady-state run crawls at about 2 ft per outer iteration
             # for 500 iterations. Theta 0.9, kappa 5e-3, gamma 0.5, momentum 1e-3 reach
             # OUTER_DVCLOSE 0.01 ft in 300 outer iterations (kappa 3e-3: 348). The window is narrow:
             # kappa 1e-2 with gamma 0.5 limit-cycles (last change 22.7 ft after 500 iterations),
             # and the archive's NWT values (theta 0.7, kappa 0.01, gamma 0.1) end at 7.4 ft.
             # Tested on the steady-state model only.
             # See docs/usgs_sepuget_benchmark.md, Check 5.
             {"under_relaxation": "DBD", "under_relaxation_theta": 0.9, "under_relaxation_kappa": 5e-3,
              "under_relaxation_gamma": 0.5, "under_relaxation_momentum": 1e-3})
    flopy.mf6.ModflowTdis(sim, time_units="DAYS", nper=nper, perioddata=[
        (float(dis.perlen.array[k]), int(dis.nstp.array[k]), float(dis.tsmult.array[k])) for k in range(nper)])
    flopy.mf6.ModflowIms(
        sim, print_option="SUMMARY", linear_acceleration="BICGSTAB",
        outer_maximum=1 if evaluate_only else outer_maximum, outer_dvclose=outer_dvclose,
        inner_maximum=inner_maximum,
        **({"backtracking_number": 10, "backtracking_tolerance": 1.05,
            "backtracking_reduction_factor": 0.3, "backtracking_residual_limit": 100.0}
           if backtracking else {}),
        inner_dvclose=inner_dvclose, rcloserecord=inner_rclose,   # flopy name for INNER_RCLOSE
        csv_outer_output_filerecord=f"{name}.ims.csv",
        **relax,
        # ILU(0): the ILUT preconditioner (levels 3, drop tolerance 1e-4) broke down on this
        # matrix in the second outer iteration
        relaxation_factor=0.0, preconditioner_levels=0, number_orthogonalizations=0,
        reordering_method="NONE", scaling_method="NONE")
    gwf = flopy.mf6.ModflowGwf(sim, modelname=name, save_flows=True,
                               newtonoptions="NEWTON" if evaluate_only else "NEWTON UNDER_RELAXATION")
    idomain = (ib != 0).astype(int)
    if thin_passthrough_ft > 0:
        pt = thin_passthrough_mask(m, thin_passthrough_ft, nper)
        idomain[pt] = -1
        notes["thin_passthrough"] = {"min_thickness_ft": thin_passthrough_ft, "cells": int(pt.sum()),
                                     "active_cells": int((ib != 0).sum())}
    flopy.mf6.ModflowGwfdis(
        gwf, length_units="FEET", nlay=dis.nlay, nrow=dis.nrow, ncol=dis.ncol,
        delr=dis.delr.array, delc=dis.delc.array, top=top, botm=botm,
        idomain=idomain, xorigin=XLL_FT, yorigin=YLL_FT)
    strt = starting_heads(bas.strt.array, ib, top, botm)
    notes["starting_heads_dry_flags_replaced"] = int(((np.abs(bas.strt.array) > DRY_ABS) & (ib != 0)).sum())
    flopy.mf6.ModflowGwfic(gwf, strt=strt)

    icelltype = [int(v > 0) for v in upw.laytyp.array]
    hk = upw.hk.array.astype(float)
    k33 = hk / upw.vka.array.astype(float)
    # alt_cell_averaging changes the horizontal conductance rule, so it is a different
    # discretization, not a faithful conversion; the default harmonic rule is the faithful one.
    # AMT-HMK removes a ~120 ft mound at rows 198-208, columns 395-412 but puts thin cells too low.
    # MF6 6.7.0 has no NWT-style upstream-thickness rule (Check 5).
    npf_kw = {}
    if alt_cell_averaging is not None:
        npf_kw["alternative_cell_averaging"] = alt_cell_averaging
        notes["alternative_cell_averaging"] = alt_cell_averaging
    flopy.mf6.ModflowGwfnpf(gwf, icelltype=icelltype, k=hk, k33=k33, save_flows=True, **npf_kw)
    if not all(steady):
        flopy.mf6.ModflowGwfsto(
            gwf, iconvert=icelltype, ss=upw.ss.array.astype(float), sy=upw.sy.array.astype(float),
            steady_state={k: True for k in range(nper) if steady[k]},
            transient={k: True for k in range(nper) if not steady[k]})

    if m.rch.nrchop != 3:
        raise NotImplementedError(f"NRCHOP = {m.rch.nrchop}; only 3 is converted")
    rch_spd, prev = {}, None
    for k in range(nper):
        arr = m.rch.rech[k].array
        if prev is None or not np.array_equal(arr, prev):
            rch_spd[k] = recharge_records(arr, ib)
        prev = arr
    flopy.mf6.ModflowGwfrch(gwf, maxbound=max(len(v) for v in rch_spd.values()),
                            stress_period_data=rch_spd, save_flows=True)

    dropped = {}
    for pkg, cls, fields in ((m.wel, flopy.mf6.ModflowGwfwel, ("flux",)),
                             (m.drn, flopy.mf6.ModflowGwfdrn, ("elev", "cond")),
                             (m.ghb, flopy.mf6.ModflowGwfghb, ("bhead", "cond"))):
        if pkg is None:
            continue
        spd, n_drop = {}, 0
        for k in range(nper):
            rec = pkg.stress_period_data[k]
            if rec is None:
                spd[k] = []
                continue
            spd[k], nd = list_records(rec, ib, fields)
            n_drop += nd
        kwargs = {"maxbound": max(len(v) for v in spd.values()), "stress_period_data": spd,
                  "save_flows": True}
        if cls is flopy.mf6.ModflowGwfwel and getattr(pkg, "phiramp", None):
            kwargs["auto_flow_reduce"] = float(pkg.phiramp)
        cls(gwf, **kwargs)
        dropped[pkg.name[0]] = n_drop
    notes["records_dropped_in_inactive_cells"] = dropped

    if m.sfr is not None:
        s = m.sfr
        seg0, routing_fixes = repair_self_loops(s.reach_data, s.segment_data[0])
        for k in range(1, nper):
            sk = s.segment_data.get(k)
            if sk is not None and not np.array_equal(np.where(sk["outseg"] == sk["nseg"], seg0["outseg"],
                                                              sk["outseg"]), seg0["outseg"]):
                raise NotImplementedError(f"stress period {k + 1}: OUTSEG differs from the first period")
            for f in ("icalc", "iupseg", "iprior", "width1", "width2", "depth1", "depth2", "roughch"):
                if sk is not None and not np.array_equal(sk[f], seg0[f]):
                    raise NotImplementedError(f"stress period {k + 1}: segment {f} changes; only flows may")
        blocks = sfr2_to_mf6(s.reach_data, seg0)
        in_inactive = int(sum(ib[c[1]] == 0 for c in blocks["packagedata"]))
        if in_inactive:
            raise NotImplementedError(f"{in_inactive} SFR reaches lie in inactive cells")
        spd = {0: blocks["perioddata"]}
        last_rec = sfr_flow_records(s.segment_data[0], blocks["first"], blocks["diversions"])
        for k in range(1, nper):
            if s.segment_data.get(k) is None:
                continue
            rec = sfr_flow_records(s.segment_data[k], blocks["first"], blocks["diversions"])
            if rec != last_rec:
                spd[k] = last_rec = rec
        # MF6 multiplies Manning's equation by LENGTH_CONVERSION**(1/3) * TIME_CONVERSION. SFR2 uses
        # CONST (1.486 * 86400 = 128390.4 for feet and days); this choice makes the two equal.
        # Used only by ACTIVE (ICALC = 1) reaches.
        length_conversion = (float(s.const) / 86400.0) ** 3
        sfr6 = flopy.mf6.ModflowGwfsfr(
            gwf, save_flows=True, print_flows=False, length_conversion=length_conversion,
            time_conversion=86400.0, maximum_iterations=100, maximum_depth_change=1e-5,
            budget_filerecord=f"{name}.sfr.bud", budgetcsv_filerecord=f"{name}.sfr.bud.csv",
            nreaches=len(blocks["packagedata"]), packagedata=blocks["packagedata"],
            connectiondata=blocks["connectiondata"],
            diversions=blocks["diversions"] or None, perioddata=spd)
        n_active = int((blocks["icalc"] == 1).sum())
        notes["sfr"] = {"reaches": len(blocks["packagedata"]), "diversions": len(blocks["diversions"]),
                        "status": ("SIMPLE (ICALC = 0)" if n_active == 0 else
                                   f"{len(blocks['packagedata']) - n_active} SIMPLE (ICALC = 0), "
                                   f"{n_active} ACTIVE (ICALC = 1, Manning)")}
        if n_active:
            notes["sfr"]["length_conversion"] = length_conversion
        if routing_fixes:
            notes["sfr"]["routing_repairs"] = routing_fixes
        for key in ("outflow_lost_into_diversion_segment", "sink_reaches"):
            if blocks[key]:
                notes["sfr"][key] = blocks[key]
        gage = m.get_package("GAGE")
        if gage is not None:
            # sort position of every (segment, reach) pair -> MF6 reach number
            rd = s.reach_data[blocks["order"]]
            rno = {(int(a), int(b)): r for r, (a, b) in enumerate(zip(rd["iseg"], rd["ireach"]))}
            obs = [(f"gage{n + 1}", "downstream-flow", (rno[(int(g[0]), int(g[1]))],))
                   for n, g in enumerate(gage.gage_data) if int(g[0]) > 0]
            sfr6.obs.initialize(filename=f"{name}.sfr.obs", print_input=False,
                                continuous={f"{name}.sfr.obs.csv": obs})
            notes["sfr"]["gages"] = len(obs)

    flopy.mf6.ModflowGwfoc(
        gwf, head_filerecord=f"{name}.hds", budget_filerecord=f"{name}.cbc",
        saverecord=[("HEAD", "LAST"), ("BUDGET", "LAST")], printrecord=[("BUDGET", "ALL")])
    return sim, notes


# --------------------------------------------------------------------------------------
# comparison with the published products
# --------------------------------------------------------------------------------------

def head_difference_stats(h_new: np.ndarray, h_ref: np.ndarray, mask: np.ndarray) -> dict:
    """Statistics of ``h_new - h_ref`` (feet) over ``mask``."""
    d = (h_new - h_ref)[mask]
    if d.size == 0:
        return {"n": 0}
    a = np.abs(d)
    return {"n": int(d.size), "mean_ft": float(d.mean()), "median_ft": float(np.median(d)),
            "median_abs_ft": float(np.median(a)), "p95_abs_ft": float(np.percentile(a, 95)),
            "p99_abs_ft": float(np.percentile(a, 99)), "max_abs_ft": float(a.max()),
            "rmse_ft": float(np.sqrt((d ** 2).mean())),
            "fraction_within_1ft": float((a <= 1.0).mean()), "fraction_within_5ft": float((a <= 5.0).mean())}


def corridor_mask(nrow: int, ncol: int, delr: float, delc: float) -> np.ndarray:
    """(nrow, ncol) mask of cells whose centre lies in the Rainier-Tacoma corridor box."""
    from pyproj import Transformer

    x = XLL_FT + (np.arange(ncol) + 0.5) * delr
    y = YLL_FT + (nrow - np.arange(nrow) - 0.5) * delc
    xx, yy = np.meshgrid(x, y)
    X, Y = Transformer.from_crs(MODEL_CRS, TARGET_CRS, always_xy=True).transform(xx, yy)
    x0, y0, x1, y1 = CORRIDOR_BBOX
    return (X >= x0) & (X <= x1) & (Y >= y0) & (Y <= y1)


def compare_heads(h_mf6: np.ndarray, h_ref: np.ndarray, ibound: np.ndarray, top: np.ndarray,
                  botm: np.ndarray, delr: float, delc: float) -> dict:
    """MF6 heads against the archived NWT heads. ``saturated`` keeps cells whose archived head
    is above the cell bottom; below it, a Newton head only marks a dewatered cell and its
    value depends on the smoothing function of each code."""
    active = (ibound != 0) & (np.abs(h_ref) < DRY_ABS) & (np.abs(h_mf6) < DRY_ABS)
    saturated = active & (h_ref > botm)
    corr = np.broadcast_to(corridor_mask(ibound.shape[1], ibound.shape[2], delr, delc), ibound.shape)
    water_table_layer = uppermost_active_layer(np.where(saturated, 1, 0))
    wt = np.zeros_like(saturated)
    i, j = np.nonzero(water_table_layer >= 0)
    wt[water_table_layer[i, j], i, j] = True
    return {
        "all_active_cells": head_difference_stats(h_mf6, h_ref, active),
        "saturated_cells": head_difference_stats(h_mf6, h_ref, saturated),
        "saturated_cells_in_corridor": head_difference_stats(h_mf6, h_ref, saturated & corr),
        "uppermost_saturated_cell_per_column": head_difference_stats(h_mf6, h_ref, wt),
        "uppermost_saturated_cell_in_corridor": head_difference_stats(h_mf6, h_ref, wt & corr),
        "archived_cells_flagged_dry": int(((ibound != 0) & (np.abs(h_ref) >= DRY_ABS)).sum()),
        "archived_heads_below_cell_bottom_fraction": float((active & ~saturated).sum() / active.sum()),
    }


ZB_TERMS = {"WELLS": "WEL", "DRAINS": "DRN", "HEAD DEP BOUNDS": "GHB", "RECHARGE": "RCH",
            "STREAM LEAKAGE": "SFR", "CONSTANT HEAD": "CHD", "STORAGE": "STO"}


def parse_zonebudget_totals(text: str, kstp: int = 1, kper: int = 1) -> dict:
    """Sum the package terms of a ZONEBUDGET listing over all zones for one time step.
    Returns ``{"WEL": {"in": .., "out": ..}, ...}`` in the model's flow units. Zone-to-zone
    exchanges cancel in the sum and are skipped; so is STREAMFLOW OUT, which is routed
    stream water, not a groundwater budget term."""
    totals = {v: {"in": 0.0, "out": 0.0} for v in ZB_TERMS.values()}
    header = re.compile(r"Flow Budget for Zone\s+(\d+) at Time Step\s+(\d+) of Stress Period\s+(\d+)")
    term = re.compile(r"^\s*([A-Z][A-Z ]+?)\s*=\s*([-+0-9.Ee]+)\s*$")
    use, side, zones = False, None, 0
    for line in text.splitlines():
        if "Flow Budget for Composite Zone" in line:      # a sum of zones already counted
            use, side = False, None
            continue
        h = header.search(line)
        if h:
            use = int(h.group(2)) == kstp and int(h.group(3)) == kper
            zones += use
            side = None
            continue
        if not use:
            continue
        s = line.strip()
        if s == "IN:":
            side = "in"
        elif s == "OUT:":
            side = "out"
        elif side:
            t = term.match(line)
            if t and t.group(1).strip() in ZB_TERMS:
                totals[ZB_TERMS[t.group(1).strip()]][side] += float(t.group(2))
    totals["n_zones"] = zones
    return totals


def mf6_budget(lst_path: Path) -> dict:
    """Last-step volumetric budget rates and percent discrepancy from the MF6 listing file."""
    import flopy

    inc, _ = flopy.utils.Mf6ListBudget(str(lst_path)).get_dataframes()
    row = inc.iloc[-1]
    out: dict = {}
    for col, val in row.items():
        m_ = re.match(r"^(.*)_(IN|OUT)$", col)
        if not m_ or m_.group(1) == "TOTAL":
            continue
        key = m_.group(1).split("_")[0].replace("RCHA", "RCH").replace("STO-SS", "STO").replace("STO-SY", "STO")
        out.setdefault(key, {"in": 0.0, "out": 0.0})[m_.group(2).lower()] += float(val)
    out["total_in"] = float(row["TOTAL_IN"])
    out["total_out"] = float(row["TOTAL_OUT"])
    out["percent_discrepancy"] = float(row["PERCENT_DISCREPANCY"])
    return out


def mf6_budget_by_period(lst_path: Path) -> list:
    """Percent discrepancy and total inflow for every budget the MF6 listing prints."""
    import flopy

    inc, _ = flopy.utils.Mf6ListBudget(str(lst_path)).get_dataframes()
    return [{"row": i, "total_in": float(r["TOTAL_IN"]), "percent_discrepancy": float(r["PERCENT_DISCREPANCY"]),
             **({"storage_in": float(r.get("STO-SS_IN", 0.0) + r.get("STO-SY_IN", 0.0)),
                 "storage_out": float(r.get("STO-SS_OUT", 0.0) + r.get("STO-SY_OUT", 0.0))}
                if "STO-SS_IN" in r else {})}
            for i, (_, r) in enumerate(inc.iterrows())]


def mf6_convergence(ws: Path, name: str = "ses") -> dict:
    """Whether mf6 ended normally, and the last rows of the IMS outer-iteration CSV."""
    import csv

    out: dict = {"normal_termination": False}
    sim_lst = ws / "mfsim.lst"
    if sim_lst.exists():
        out["normal_termination"] = "Normal termination of simulation" in sim_lst.read_text(errors="replace")
    ims = ws / f"{name}.ims.csv"
    if ims.exists():
        rows = list(csv.DictReader(ims.open()))
        if rows:
            dv = [abs(float(r["solution_outer_dvmax"])) for r in rows]
            out["outer_iterations"] = len(rows)
            out["last_outer_dvmax_ft"] = dv[-1]
            out["max_outer_dvmax_last_20_ft"] = max(dv[-20:])
            if "kper" in rows[0]:
                per: dict = {}
                for r, d in zip(rows, dv):
                    key = f"{int(r['kper'])}_{int(r['kstp'])}"
                    per.setdefault(key, {"outer_iterations": 0})
                    per[key]["outer_iterations"] += 1
                    per[key]["last_outer_dvmax_ft"] = d
                out["by_time_step"] = per
    return out


def compare_budget(mf6: dict, published: dict) -> dict:
    """Term-by-term MF6 minus published rates, also as a percentage of the published total
    inflow summed over these terms."""
    terms = [t for t in ("RCH", "WEL", "DRN", "GHB", "SFR") if t in published]
    pub_in = sum(published[t]["in"] for t in terms)
    pub_out = sum(published[t]["out"] for t in terms)
    rows = {}
    for t in terms:
        for side in ("in", "out"):
            p, q = published[t][side], mf6.get(t, {"in": 0.0, "out": 0.0})[side]
            rows[f"{t}_{side}"] = {"published": p, "mf6": q, "difference": q - p,
                                   "difference_pct_of_term": 100.0 * (q - p) / p if p else None,
                                   "difference_pct_of_total_in": 100.0 * (q - p) / pub_in}
    # ZONEBUDGET reads the NWT cell-by-cell file, where stream leakage is summed per cell, so
    # a cell holding a gaining and a losing reach contributes only its net. MF6 lists every
    # reach. SFR in and out are therefore not comparable between the two; the net is.
    p_net = published["SFR"]["in"] - published["SFR"]["out"]
    q_net = mf6.get("SFR", {"in": 0.0, "out": 0.0})
    q_net = q_net["in"] - q_net["out"]
    rows["SFR_net"] = {"published": p_net, "mf6": q_net, "difference": q_net - p_net,
                       "difference_pct_of_term": 100.0 * (q_net - p_net) / abs(p_net) if p_net else None,
                       "difference_pct_of_total_in": 100.0 * (q_net - p_net) / pub_in}
    return {"terms": rows, "published_total_in": pub_in, "published_total_out": pub_out,
            "published_percent_discrepancy": 100.0 * (pub_in - pub_out) / (0.5 * (pub_in + pub_out)),
            "mf6_total_in": mf6["total_in"], "mf6_total_out": mf6["total_out"],
            "mf6_percent_discrepancy": mf6["percent_discrepancy"],
            "total_in_difference_pct": 100.0 * (mf6["total_in"] - pub_in) / pub_in}


def compare_table_heads(csv_path: Path, h_mf6: np.ndarray, h_ref: np.ndarray) -> dict:
    """MF6 and archived cell heads against the simulated column of Appendix table 1.7. The
    table values were interpolated to the well positions by Groundwater Vistas, so a cell
    value differs from them even for an identical run; the archived-heads row measures that."""
    import csv
    import io

    text = csv_path.read_text(encoding="utf-8-sig", errors="replace")
    rows = list(csv.reader(io.StringIO(text)))
    head_i = next(i for i, r in enumerate(rows) if r and r[0].strip() == "Station ID")
    cols = [c.replace("\n", " ") for c in rows[head_i]]
    k_i, r_i, c_i = (cols.index(n) for n in ("Model layer", "Model row", "Model column"))
    s_i = next(i for i, c in enumerate(cols) if c.startswith("Simulated hydraulic head"))
    d_new, d_ref = [], []
    for r in rows[head_i + 1:]:
        try:
            k, i, j, sim = int(r[k_i]) - 1, int(r[r_i]) - 1, int(r[c_i]) - 1, float(r[s_i])
        except (ValueError, IndexError):
            continue
        d_new.append(h_mf6[k, i, j] - sim)
        d_ref.append(h_ref[k, i, j] - sim)
    ones = np.ones(len(d_new), dtype=bool)
    zero = np.zeros(len(d_new))
    return {"mf6_cell_minus_table": head_difference_stats(np.array(d_new), zero, ones),
            "archived_cell_minus_table": head_difference_stats(np.array(d_ref), zero, ones)}


# --------------------------------------------------------------------------------------

def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--sim", choices=("ss", "tr"), default="ss", help="steady state or transient")
    p.add_argument("--raw-dir", type=Path, default=RAW_DIR)
    p.add_argument("--work-dir", type=Path, default=Path("data/processed/usgs_sepuget_mf6"))
    p.add_argument("--extract-dir", type=Path, default=None,
                   help="where model.zip is unpacked (default <raw-dir>/model)")
    p.add_argument("--max-periods", type=int, default=None,
                   help="truncate a transient run; the NWT input is loaded from a copy cut to this "
                        "many stress periods, written to <work-dir>/nwt_tr_p<N>")
    p.add_argument("--nwt-heads", type=Path, default=None,
                   help="transient only: an NWT head file (e.g. from scripts/run_sepuget_nwt.sh on the "
                        "truncated copy) to compare with the MF6 heads at the last saved time")
    p.add_argument("--no-run", action="store_true", help="write the MF6 input and stop")
    p.add_argument("--at-archived-heads", action="store_true",
                   help="do not solve: evaluate the converted model's budget at the archived NWT heads")
    p.add_argument("--compare-only", action="store_true",
                   help="skip the conversion and the run; compare the outputs already in the work dir")
    p.add_argument("--outer-dvclose", type=float, default=1e-2, help="IMS OUTER_DVCLOSE, feet")
    p.add_argument("--outer-maximum", type=int, default=500, help="IMS OUTER_MAXIMUM")
    p.add_argument("--thin-passthrough-ft", type=float, default=0.0,
                   help="make active cells thinner than this (ft) vertical pass-through (IDOMAIN -1) "
                        "where they hold no boundary and have active cells above and below; 0 = off")
    p.add_argument("--backtracking", action="store_true", help="IMS residual backtracking")
    p.add_argument("--inner-maximum", type=int, default=300)
    p.add_argument("--alt-cell-averaging", type=str.upper, choices=ALT_CELL_AVERAGING, default=None,
                   help="NPF ALTERNATIVE_CELL_AVERAGING; changes the discretization (not faithful)")
    p.add_argument("--tag", default="", help="suffix for the run folder and the report name")
    p.add_argument("--report", type=Path, default=None,
                   help="comparison JSON (default data/processed/usgs_sepuget_mf6_<sim>_comparison.json)")
    args = p.parse_args()

    import flopy

    if shutil.which("mf6") is None:
        raise SystemExit("mf6 is not on PATH; run under pixi")
    nwt_ws = extract_model(args.raw_dir, args.sim, args.extract_dir)
    if args.sim == "tr" and args.max_periods is not None:
        nwt_ws = write_nwt_copy(nwt_ws, args.work_dir / f"nwt_tr_p{args.max_periods}", nper=args.max_periods)
    logger.info("loading %s with FloPy", nwt_ws)
    m = load_nwt(nwt_ws, f"SES_{args.sim}.nam")
    ws = args.work_dir / (args.sim + ("_at_archived_heads" if args.at_archived_heads else "") + args.tag)
    report: dict = {"simulation": args.sim,
                    "ai_assistance": "Converted and compared with AI assistance (Claude)."}
    lst = ws / "ses.lst"
    if not args.compare_only:
        sim, notes = build_mf6(m, ws, max_periods=args.max_periods, outer_dvclose=args.outer_dvclose,
                               outer_maximum=args.outer_maximum, evaluate_only=args.at_archived_heads,
                               thin_passthrough_ft=args.thin_passthrough_ft,
                               backtracking=args.backtracking, inner_maximum=args.inner_maximum,
                               alt_cell_averaging=args.alt_cell_averaging)
        report["conversion_notes"] = notes
        logger.info("writing MF6 input to %s", ws)
        sim.write_simulation(silent=True)
        if args.no_run:
            return
        ok, _ = sim.run_simulation(silent=True)
        logger.info("mf6 %s", "finished normally" if ok else "FAILED; see " + str(ws / "mfsim.lst"))
    report["mf6"] = mf6_convergence(ws)
    if (ws / "ses.hds").exists() and (ws / "ses.hds").stat().st_size > 0:
        ib = m.bas6.ibound.array
        h_mf6 = flopy.utils.HeadFile(str(ws / "ses.hds")).get_data()
        report["mf6_budget"] = mf6_budget(lst)
        if args.sim == "tr":
            hf = flopy.utils.HeadFile(str(ws / "ses.hds"))
            totim = hf.get_times()[-1]
            h_mf6 = hf.get_data(totim=totim)
            report["mf6_budget_by_period"] = mf6_budget_by_period(lst)
            if args.nwt_heads is not None:
                hn = flopy.utils.HeadFile(str(args.nwt_heads))
                if not any(abs(t - totim) < 1e-6 for t in hn.get_times()):
                    raise SystemExit(f"{args.nwt_heads} has no heads at t = {totim} d")
                h_ref = hn.get_data(totim=totim)
                report["heads_vs_nwt_at_totim"] = {"totim_days": float(totim), **compare_heads(
                    h_mf6, h_ref, ib, m.dis.top.array, m.dis.botm.array,
                    float(m.dis.delr.array[0]), float(m.dis.delc.array[0]))}
                h0 = m.bas6.strt.array
                report["nwt_head_change_from_start"] = compare_heads(
                    h_ref, h0, ib, m.dis.top.array, m.dis.botm.array,
                    float(m.dis.delr.array[0]), float(m.dis.delc.array[0]))["saturated_cells_in_corridor"]
                report["mf6_head_change_from_start"] = compare_heads(
                    h_mf6, h0, ib, m.dis.top.array, m.dis.botm.array,
                    float(m.dis.delr.array[0]), float(m.dis.delc.array[0]))["saturated_cells_in_corridor"]
        if args.sim == "ss":
            h_ref = flopy.utils.HeadFile(str(nwt_ws / "SES_ss_last.hds")).get_data()
            report["heads_vs_archived_SES_ss_last_hds"] = compare_heads(
                h_mf6, h_ref, ib, m.dis.top.array, m.dis.botm.array,
                float(m.dis.delr.array[0]), float(m.dis.delc.array[0]))
            anc = args.raw_dir / "ancillary"
            wanted = ["Zonebudget/zonbud_SES_ss.lst", "Appendix1_Tables/CSV/App1_Table1.7_SS_heads.csv"]
            if (args.raw_dir / "ancillary.zip").exists():
                safe_extract(args.raw_dir / "ancillary.zip", anc, [w for w in wanted if not (anc / w).exists()])
                published = parse_zonebudget_totals((anc / wanted[0]).read_text(errors="replace"))
                report["budget_vs_published_zonebudget"] = compare_budget(report["mf6_budget"], published)
                report["heads_vs_table_1_7"] = compare_table_heads(anc / wanted[1], h_mf6, h_ref)
    tag = ("_at_archived_heads" if args.at_archived_heads else "") + args.tag
    report["mode"] = ("budget of the converted model evaluated at the archived NWT heads, no solve"
                      if args.at_archived_heads else "MF6 solve")
    out = args.report or Path(f"data/processed/usgs_sepuget_mf6_{args.sim}{tag}_comparison.json")
    out.write_text(json.dumps(report, indent=2) + "\n")
    logger.info("wrote %s", out)


if __name__ == "__main__":
    main()
