"""Synthetic MODFLOW 6 smoke model for issue #275: UZF, SFR, GHB, WEL and OBS on a 2 x 20 x 20 grid.

The model is small enough to run in well under a second and active enough that every package moves
water. Nothing here is a real watershed. AI-assisted (Claude); see the record for #275.

Layout (0-based indices, units metres and days)
- DIS: 2 layers, 20 x 20 cells of 90 m, lower-left corner on a DOMAIN grid line in EPSG:5070. The
  top slopes 2 m down to the east; layer 1 is convertible (Newton), layer 2 confined.
- UZF: every layer-1 cell. Infiltration is ``BASE_INFILTRATION`` except in the pulse periods
  (``kper % 10 == 2``), where it is ``PULSE_FACTOR`` times that. The unsaturated zone is about 1.5 m
  thick, so the pulse reaches the water table one or more periods after it is applied.
- SFR: three reaches in row 9, columns 15 to 17, flowing east; reach 3 discharges out of the model.
  The bed sits above the water table, so the stream loses water to the aquifer.
- GHB: the east column of layer 1 at ``GHB_HEAD``, below the aquifer head, so water leaves there.
- WEL: one extraction well in layer 2.
- OBS: head at three cells whose layer, row and column indices all differ.
- TDIS: period 0 steady, the rest transient, one time step per period.

MF6 budget sign convention (used by every assertion in tests/test_mf6_smoke.py)
A budget term is positive when water ENTERS the control volume the budget belongs to.
- GWF budget: ``UZF-GWRCH`` > 0 (recharge arrives), ``GHB`` < 0 where head > bhead, with
  q = cond * (bhead - h); ``WEL`` < 0 for extraction; ``SFR`` > 0 under a losing stream.
- UZF budget: ``INFILTRATION`` > 0, ``REJ-INF`` <= 0, ``GWF`` <= 0 (water handed to the aquifer),
  ``STORAGE`` < 0 while the unsaturated zone fills.
- SFR budget: ``INFLOW`` > 0, ``GWF`` < 0 for a losing reach, ``EXT-OUTFLOW`` < 0 (water leaves).
BUDGETCSV files hold the same terms as rates (m3/d) per time step, split into ``<TERM>_IN`` and
``<TERM>_OUT`` (both >= 0) at full double precision; the listing file rounds them.
"""

from __future__ import annotations

import io
import re
import subprocess
from pathlib import Path

import flopy
import numpy as np

from src.config.domain import ANALYSIS_CRS, DOMAIN

NAME = "smoke"
CRS = ANALYSIS_CRS
NLAY, NROW, NCOL, CELL = 2, 20, 20, 90.0
AREA = NROW * NCOL * CELL * CELL                      # 3.24e6 m2
TOP = np.tile(np.linspace(47.0, 45.0, NCOL), (NROW, 1))
BOTM = (30.0, 10.0)
_X0, _Y0, _, _ = DOMAIN.bounds()
XORIGIN, YORIGIN = float(_X0 + 500 * CELL), float(_Y0 + 700 * CELL)

BASE_CLOSURE = {"outer_dvclose": 1e-5, "inner_dvclose": 1e-6, "inner_rclose": 1e-3}   # m, m, m3/d
BASE_INFILTRATION = 1.0e-3      # m/d
PULSE_FACTOR = 20.0
UZF_VKS, UZF_THTR, UZF_THTS, UZF_EPS = 0.5, 0.10, 0.30, 4.0
SFR_REACHES = ((0, 9, 15), (0, 9, 16), (0, 9, 17))
SFR_INFLOW = 5000.0             # m3/d into reach 1
SFR_WIDTH, SFR_BED_THICKNESS = 3.0, 0.5
GHB_HEAD, GHB_COND = 43.5, 1350.0
WEL_CELL, WEL_RATE = (1, 5, 5), -500.0
OBS_CELLS = {"H_A": (0, 3, 12), "H_B": (1, 8, 4), "H_C": (0, 15, 17)}
PACKAGES = ("uzf", "sfr", "ghb", "wel", "obs")


def infiltration_rates(nper, multiplier=1.0):
    """Infiltration rate (m/d) per stress period: base rate, with a one-period pulse every ten."""
    k = np.arange(nper)
    return multiplier * BASE_INFILTRATION * np.where(k % 10 == 2, PULSE_FACTOR, 1.0)


def equilibrium_theta(rate=BASE_INFILTRATION):
    """Brooks-Corey water content at which the unsaturated zone conducts ``rate`` under gravity."""
    return UZF_THTR + (UZF_THTS - UZF_THTR) * (rate / UZF_VKS) ** (1.0 / UZF_EPS)


def build_mf6_smoke(ws, *, nper=11, perlen=1.0, closure_scale=1.0, outer_maximum=100,
                    inner_maximum=100, infiltration_multiplier=1.0, sfr_bed_k=0.5,
                    well_rate=WEL_RATE, packages=PACKAGES, exe_name="mf6", _continue=False):
    """Write the smoke model into ``ws`` and return the ``MFSimulation``.

    ``closure_scale`` multiplies ``outer_dvclose``, ``inner_dvclose`` and ``inner_rclose`` together.
    ``packages`` lists the optional packages to include, which is how the non-convergence bisection
    and the inert-package negative controls drop one. ``mfsim.nam`` never carries CONTINUE, except
    under ``_continue``, which exists only so one test can exercise ``convergence`` on a run that
    wrote heads for every period without converging in any.
    """
    sim = flopy.mf6.MFSimulation(sim_name=NAME, sim_ws=str(ws), exe_name=exe_name, verbosity_level=0,
                                 continue_=True if _continue else None)
    flopy.mf6.ModflowTdis(sim, time_units="days", nper=nper,
                          perioddata=[(float(perlen), 1, 1.0)] * nper)
    flopy.mf6.ModflowIms(
        sim, print_option="summary", linear_acceleration="bicgstab",
        outer_maximum=outer_maximum, inner_maximum=inner_maximum,
        csv_outer_output_filerecord=f"{NAME}.ims.csv",
        outer_dvclose=BASE_CLOSURE["outer_dvclose"] * closure_scale,
        inner_dvclose=BASE_CLOSURE["inner_dvclose"] * closure_scale,
        rcloserecord=BASE_CLOSURE["inner_rclose"] * closure_scale)   # flopy's name for INNER_RCLOSE
    gwf = flopy.mf6.ModflowGwf(sim, modelname=NAME, newtonoptions="newton", save_flows=True)
    flopy.mf6.ModflowGwfdis(gwf, length_units="meters", nlay=NLAY, nrow=NROW, ncol=NCOL,
                            delr=CELL, delc=CELL, top=TOP, botm=list(BOTM),
                            xorigin=XORIGIN, yorigin=YORIGIN)
    flopy.mf6.ModflowGwfnpf(gwf, icelltype=[1, 0], k=[50.0, 10.0], k33=[5.0, 1.0])
    flopy.mf6.ModflowGwfsto(gwf, iconvert=[1, 0], ss=1e-5, sy=UZF_THTS - UZF_THTR,
                            steady_state={0: True}, transient={1: True})
    flopy.mf6.ModflowGwfic(gwf, strt=44.5)
    flopy.mf6.ModflowGwfoc(
        gwf, head_filerecord=f"{NAME}.hds", budget_filerecord=f"{NAME}.cbc",
        budgetcsv_filerecord=f"{NAME}.gwf.bud.csv",
        saverecord=[("HEAD", "ALL"), ("BUDGET", "ALL")])

    if "ghb" in packages:
        flopy.mf6.ModflowGwfghb(gwf, stress_period_data={
            0: [((0, i, NCOL - 1), GHB_HEAD, GHB_COND) for i in range(NROW)]})
    if "wel" in packages:
        flopy.mf6.ModflowGwfwel(gwf, stress_period_data={0: [(WEL_CELL, well_rate)]})
    if "uzf" in packages:
        cells = [(0, i, j) for i in range(NROW) for j in range(NCOL)]
        theta0 = equilibrium_theta(max(infiltration_multiplier, 1e-6) * BASE_INFILTRATION)
        rates = infiltration_rates(nper, infiltration_multiplier)
        flopy.mf6.ModflowGwfuzf(
            gwf, nuzfcells=len(cells), ntrailwaves=15, nwavesets=40, save_flows=True,
            packagedata=[(n, cid, 1, -1, 0.25, UZF_VKS, UZF_THTR, UZF_THTS, theta0, UZF_EPS)
                         for n, cid in enumerate(cells)],
            perioddata={k: [(n, float(rates[k]), 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
                            for n in range(len(cells))] for k in range(nper)},
            budget_filerecord=f"{NAME}.uzf.cbc", budgetcsv_filerecord=f"{NAME}.uzf.bud.csv",
            wc_filerecord=f"{NAME}.uzf.wc")
    if "sfr" in packages:
        nr = len(SFR_REACHES)
        flopy.mf6.ModflowGwfsfr(
            gwf, nreaches=nr, save_flows=True, time_conversion=86400.0, length_conversion=1.0,
            packagedata=[(n, cid, CELL, SFR_WIDTH, 1e-3, float(TOP[cid[1], cid[2]]) - 1.0,
                          SFR_BED_THICKNESS, sfr_bed_k, 0.035, (n > 0) + (n < nr - 1), 1.0, 0)
                         for n, cid in enumerate(SFR_REACHES)],
            connectiondata=[[n] + ([n - 1] if n > 0 else []) + ([-(n + 1)] if n < nr - 1 else [])
                            for n in range(nr)],
            perioddata={0: [(0, "INFLOW", SFR_INFLOW)]},
            budget_filerecord=f"{NAME}.sfr.cbc", budgetcsv_filerecord=f"{NAME}.sfr.bud.csv")
    if "obs" in packages:
        flopy.mf6.ModflowUtlobs(gwf, digits=17, continuous={
            f"{NAME}.obs.csv": [(name, "HEAD", cid) for name, cid in OBS_CELLS.items()]})
    sim.write_simulation(silent=True)
    return sim


def run_mf6(ws, exe="mf6", timeout=120):
    """Run mf6 in ``ws``; return (returncode, stdout). The caller decides what a failure means."""
    proc = subprocess.run([exe], cwd=str(ws), capture_output=True, text=True, timeout=timeout)
    return proc.returncode, proc.stdout + proc.stderr


def mfsim_nam_has_continue(ws):
    return any(line.split()[:1] == ["CONTINUE"]
               for line in Path(ws, "mfsim.nam").read_text().upper().splitlines())


def block_rows(path, block):
    """Whitespace-split rows of every ``BEGIN <block>`` ... ``END`` section of an input file mf6 reads."""
    rows, inside = [], False
    for line in Path(path).read_text().splitlines():
        words = line.split()
        if [w.upper() for w in words[:2]] == ["BEGIN", block.upper()]:
            inside = True
        elif words[:1] == ["END"]:
            inside = False
        elif inside and words:
            rows.append(words)
    return rows


def written_closure(ws):
    """OUTER_DVCLOSE, INNER_DVCLOSE and INNER_RCLOSE as written in the .ims file, keyed like BASE_CLOSURE."""
    path = Path(ws, f"{NAME}.ims")
    ims = {r[0].lower(): r[1] for r in block_rows(path, "nonlinear") + block_rows(path, "linear")}
    return {k: float(ims[k]) for k in BASE_CLOSURE}


def period_lengths(ws):
    """Length (d) of each period, from the differences of the total times in the head file."""
    return np.diff(flopy.utils.HeadFile(Path(ws, f"{NAME}.hds")).get_times(), prepend=0.0)


def convergence(ws, nper):
    """Per-period convergence as mf6 reported it: (converged[nper] bool, outer_iterations[nper]).

    A period counts as converged only if mf6 wrote heads for it and ``mfsim.lst`` carries no
    "did not converge for stress period N" line for it. Without CONTINUE mf6 stops at the first
    failure, so a run that stopped early leaves its later periods False.
    """
    ws = Path(ws)
    outer = np.zeros(nper, dtype=int)
    csv = ws / f"{NAME}.ims.csv"
    if csv.exists() and csv.stat().st_size:
        kper = np.atleast_1d(np.genfromtxt(csv, delimiter=",", names=True, usecols=(2,))["kper"])
        outer += np.bincount(kper.astype(int) - 1, minlength=nper)[:nper]
    lst = ws / "mfsim.lst"
    failed = {int(m) for m in re.findall(r"did not converge for stress period\s+(\d+)",
                                         lst.read_text() if lst.exists() else "")}
    hds = ws / f"{NAME}.hds"
    reached = {k for _, k in flopy.utils.HeadFile(hds).get_kstpkper()} if hds.exists() and hds.stat().st_size else set()
    return np.array([k in reached and k + 1 not in failed for k in range(nper)]), outer


def read_budget_csv(path):
    """A BUDGETCSV file as {column: float array over time steps}; values are rates in m3/d."""
    text = Path(path).read_text()
    data = np.genfromtxt(io.StringIO(text), delimiter=",", names=True, deletechars="")
    return {name: np.atleast_1d(data[name]).astype(float) for name in data.dtype.names}


def budget_residuals(ws):
    """Per-period residual of the GWF, UZF and SFR budgets, at the precision mf6 wrote.

    Returns {budget: {"residual_m3d", "percent", "mm", "floor_m3d", "total_in", "total_out"}}, each an
    array over periods. ``residual`` is |IN - OUT| as a rate for that period alone (not cumulative);
    ``percent`` is MF6's 100 |IN - OUT| / ((IN + OUT) / 2); ``mm`` is the residual volume over the
    period (rate times the step in the file's own ``time`` column) spread over the model area;
    ``floor`` is the round-off floor eps * (IN + OUT).
    """
    out = {}
    for key in ("gwf", "uzf", "sfr"):
        path = Path(ws, f"{NAME}.{key}.bud.csv")
        if not path.exists():
            continue
        b = read_budget_csv(path)
        tin, tout = b["TOTAL_IN"], b["TOTAL_OUT"]
        res = np.abs(tin - tout)
        out[key] = {"residual_m3d": res, "percent": 100.0 * res / ((tin + tout) / 2.0),
                    "mm": res * np.diff(b["time"], prepend=0.0) / AREA * 1000.0,
                    "floor_m3d": np.finfo(float).eps * (tin + tout), "total_in": tin, "total_out": tout}
    return out


def read_heads(ws):
    """All saved heads as an array (nper, nlay, nrow, ncol), loaded into memory."""
    return np.array(flopy.utils.HeadFile(Path(ws, f"{NAME}.hds")).get_alldata())


def cell_budget(ws, key, text):
    """Records of budget term ``text`` for every period from the GWF ('cbc') or a package budget file."""
    suffix = "cbc" if key == "gwf" else f"{key}.cbc"
    cbc = flopy.utils.CellBudgetFile(Path(ws, f"{NAME}.{suffix}"), precision="double")
    return cbc.get_data(text=text)


def budget_volumes(ws, key, text):
    """Volume (m3) of term ``text`` per period: summed rates times the DELT mf6 stored with the record."""
    suffix = "cbc" if key == "gwf" else f"{key}.cbc"
    cbc = flopy.utils.CellBudgetFile(Path(ws, f"{NAME}.{suffix}"), precision="double")
    delt = cbc.recordarray["delt"][np.char.strip(np.char.decode(cbc.recordarray["text"])) == text]
    return np.array([rec["q"].sum() for rec in cbc.get_data(text=text)]) * delt
