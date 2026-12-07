"""Shared trial harness for the MODFLOW 6 conversion of the USGS SE Puget Sound steady-state
model (issue #295). Written with AI assistance (Claude Code).

Every trial is a copy of the base run data/processed/usgs_sepuget_mf6/ss (read-only) in
    $MF6_TRIAL_ROOT/runs/<tag>/        (default: <system temp dir>/mf6_trials/runs/<tag>/)
Small input files are copied; the three large ones (ses.dis, ses.ic, ses.npf) are symlinked
until a modification needs to change them (``materialize`` or the ``write_*`` helpers replace
the link by a real file). Output control never writes ses.cbc. The SFR binary budget file is
dropped too (its CSV budget is kept).

Paths: the repo root is found from this file's location. Set MF6_TRIAL_ROOT to choose where
trial runs and the array cache go, and MF6_EXE to choose the mf6 executable (default: the pixi
environment's mf6 if present, else mf6 on PATH).

Python use (run under pixi from the repo root):

    import sys; sys.path.insert(0, "docs/reviews/2026-12-06-mf6-convergence")
    import harness as H
    def mod(t):                                  # t: Trial, t.dir is the run directory
        H.set_ims(t, nonlinear={"UNDER_RELAXATION_KAPPA": 0.05}, options={"COMPLEXITY": "COMPLEX"})
        H.set_npf_options(t, add=["ALTERNATIVE_CELL_AVERAGING AMT-HMK"])
    res = H.run_trial("amt_hmk", modify=mod, outer_maximum=500,
                      fidelity="discretization",
                      description="AMT-HMK horizontal conductance; same inputs, different averaging")

``fidelity`` is required and must be one of
    "solver_path"     same discrete equations, different solver settings (IMS, PTC, relaxation,
                      starting heads, ...)
    "discretization"  same inputs, different discretization of them (cell averaging, NPF
                      saturation options, SFR representation that keeps the same data, ...)
    "model_change"    geometry, parameters or boundaries changed: NOT a faithful conversion
It is copied into comparison.json so every result carries its label.

Other ways in:
  * ``files={"ses.npf": "/path/to/edited.npf"}`` copies whole replacement package files
    (or ``files={"ses.ims": "<text>"}`` when the value contains a newline).
  * ``write_griddata(t, pkgfile, {"k": arr, ...}, options=[...])`` regenerates a griddata
    package (npf, ic, dis) with the arrays as external ASCII files; arrays not given are taken
    from the base (``base_arrays()``).
  * ``set_starting_heads(t, heads)``: a 3-D array, or a path to a .hds file (last record).

Command line:
    pixi run python harness.py run  --tag T --fidelity solver_path --desc "..." \\
        [--outer-maximum N] [--ims nonlinear.UNDER_RELAXATION_KAPPA=0.05 options.COMPLEXITY=COMPLEX ...] \\
        [--npf-add "ALTERNATIVE_CELL_AVERAGING AMT-HMK"] [--nam-newton "NEWTON"] [--start-heads path.hds]
    pixi run python harness.py compare --tag T      # recompute comparison.json for an existing run

Notes for 6.7.0 (checked on this binary): NPF PERCHED, VARIABLECV and REWET stop the run when
NEWTON is on; ALTERNATIVE_CELL_AVERAGING (LOGARITHMIC, AMT-LMK, AMT-HMK) and THICKSTRT are accepted
with NEWTON; IMS DEV_PTC_OUTPUT is listed in the FloPy dfn but rejected by this binary ("Invalid
keyword 'DEV_PTC_OUTPUT'"). A trial that fails on input shows it in
comparison.json -> convergence.mf6_error_report.

The base run is deterministic: a rerun reproduces ses.ims.csv to all printed digits, so a
trial stopped at N outer iterations has the same heads the base had at iteration N.

Outputs kept in each run dir: ses.hds, ses.lst, mfsim.lst, ses.ims.csv, comparison.json.
Files over 100 MB (other than ses.hds) are deleted at the end of a run.
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[3]
BASE = REPO / "data/processed/usgs_sepuget_mf6/ss"
NWT_HDS = REPO / "data/processed/usgs_sepuget_nwt/output/output.SES_ss/SES_ss.hds"
ROOT = Path(os.environ.get("MF6_TRIAL_ROOT") or Path(tempfile.gettempdir()) / "mf6_trials")
RUNS = ROOT / "runs"
CACHE = ROOT / "cache"


def _find_mf6() -> str:
    if os.environ.get("MF6_EXE"):
        return os.environ["MF6_EXE"]
    pixi = REPO / ".pixi/envs/default/bin/mf6"
    return str(pixi) if pixi.exists() else (shutil.which("mf6") or "mf6")


MF6 = _find_mf6()
NAME = "ses"
NLAY, NROW, NCOL = 13, 416, 433
DELR = DELC = 500.0
TIMEOUT_S = 2400
LARGE = {"ses.dis", "ses.ic", "ses.npf", "ses.dis.grb"}
INPUTS = ["mfsim.nam", "ses.nam", "ses.tdis", "ses.ims", "ses.dis", "ses.ic", "ses.npf", "ses.rch",
          "ses.wel", "ses.drn", "ses.ghb", "ses.sfr", "ses.sfr.obs", "ses.oc"]
FIDELITY = ("solver_path", "discretization", "model_change")

# The base IMS file, as blocks of KEY -> value ("" for a bare keyword). Edit with set_ims.
BASE_IMS = {
    "options": {"PRINT_OPTION": "summary", "CSV_OUTER_OUTPUT": "FILEOUT ses.ims.csv"},
    "nonlinear": {"OUTER_DVCLOSE": "0.01", "OUTER_MAXIMUM": "500", "UNDER_RELAXATION": "dbd",
                  "UNDER_RELAXATION_GAMMA": "0.0", "UNDER_RELAXATION_THETA": "0.8",
                  "UNDER_RELAXATION_KAPPA": "1.0E-04", "UNDER_RELAXATION_MOMENTUM": "0.0"},
    "linear": {"INNER_MAXIMUM": "300", "INNER_DVCLOSE": "0.001", "INNER_RCLOSE": "100.0",
               "LINEAR_ACCELERATION": "bicgstab", "RELAXATION_FACTOR": "0.0",
               "PRECONDITIONER_LEVELS": "0", "NUMBER_ORTHOGONALIZATIONS": "0",
               "SCALING_METHOD": "none", "REORDERING_METHOD": "none"},
}


@dataclass
class Trial:
    tag: str
    dir: Path
    ims: dict = field(default_factory=lambda: json.loads(json.dumps(BASE_IMS)))
    notes: list = field(default_factory=list)


# ------------------------------------------------------------------------------------------
# trial directory and edits
# ------------------------------------------------------------------------------------------

def new_trial(tag: str, overwrite: bool = True) -> Trial:
    """Create runs/<tag> from the base input files. OC without the budget file, SFR without
    its binary budget file."""
    if not re.fullmatch(r"[A-Za-z0-9_.+-]+", tag):
        raise ValueError(f"bad tag {tag!r}")
    d = RUNS / tag
    if d.exists():
        if not overwrite:
            raise FileExistsError(d)
        shutil.rmtree(d)
    d.mkdir(parents=True)
    for f in INPUTS:
        src = BASE / f
        if f in LARGE:
            os.symlink(src, d / f)
        else:
            shutil.copy2(src, d / f)
    (d / "ses.oc").write_text(
        "BEGIN options\n  HEAD  FILEOUT  ses.hds\nEND options\n\n"
        "BEGIN period  1\n  SAVE  HEAD  LAST\n  PRINT  BUDGET  ALL\nEND period  1\n")
    sfr = (d / "ses.sfr").read_text()
    sfr = re.sub(r"^\s*BUDGET\s+FILEOUT\s+\S+\s*\n", "", sfr, count=1, flags=re.M | re.I)
    (d / "ses.sfr").write_text(sfr)
    t = Trial(tag, d)
    write_ims(t)
    return t


def materialize(t: Trial, fname: str) -> Path:
    """Replace a symlinked input by a real copy so it can be edited."""
    p = t.dir / fname
    if p.is_symlink():
        src = p.resolve()
        p.unlink()
        shutil.copy2(src, p)
    return p


def write_ims(t: Trial) -> None:
    lines = []
    for block in ("options", "nonlinear", "linear"):
        lines.append(f"BEGIN {block}")
        for k, v in t.ims[block].items():
            lines.append(f"  {k}  {v}".rstrip())
        lines.append(f"END {block}\n")
    (t.dir / "ses.ims").write_text("\n".join(lines))


def set_ims(t: Trial, options: dict | None = None, nonlinear: dict | None = None,
            linear: dict | None = None) -> None:
    """Override IMS entries. Keys are MF6 keywords (case-insensitive, stored upper-case); a
    value of None removes the entry, "" writes a bare keyword. Examples:
    options={"COMPLEXITY": "COMPLEX", "NO_PTC": "ALL"}; nonlinear={"BACKTRACKING_NUMBER": 10};
    linear={"PRECONDITIONER_LEVELS": 3, "PRECONDITIONER_DROP_TOLERANCE": 1e-4}."""
    for block, upd in (("options", options), ("nonlinear", nonlinear), ("linear", linear)):
        for k, v in (upd or {}).items():
            k = k.upper()
            if v is None:
                t.ims[block].pop(k, None)
            else:
                t.ims[block][k] = str(v)
    write_ims(t)


def _edit_block(path: Path, block: str, add: list[str] | None = None, remove: list[str] | None = None) -> None:
    """Add lines to / remove lines starting with given keywords from a BEGIN <block> section."""
    text = path.read_text()
    m = re.search(rf"^BEGIN\s+{block}\b.*?\n(.*?)^END\s+{block}\b", text, flags=re.S | re.M | re.I)
    if not m:
        raise ValueError(f"no {block} block in {path}")
    body = m.group(1).splitlines()
    for key in remove or []:
        body = [ln for ln in body if not ln.strip().upper().startswith(key.upper())]
    body += [f"  {a}" for a in add or []]
    new = "\n".join(body) + "\n"
    path.write_text(text[:m.start(1)] + new + text[m.end(1):])


def set_npf_options(t: Trial, add: list[str] | None = None, remove: list[str] | None = None) -> None:
    """Edit the NPF OPTIONS block (materializes the 80 MB ses.npf first). Example:
    add=["ALTERNATIVE_CELL_AVERAGING AMT-HMK", "HIGHEST_CELL_SATURATION"]."""
    _edit_block(materialize(t, "ses.npf"), "options", add, remove)


def set_nam_options(t: Trial, add: list[str] | None = None, remove: list[str] | None = None) -> None:
    """Edit the GWF name-file OPTIONS block, e.g. remove=["NEWTON"], add=["NEWTON"] to drop
    Newton under-relaxation."""
    _edit_block(t.dir / "ses.nam", "options", add, remove)


def set_sim_options(t: Trial, add: list[str] | None = None, remove: list[str] | None = None) -> None:
    """Edit the mfsim.nam OPTIONS block, e.g. add=["CONTINUE"]."""
    _edit_block(t.dir / "mfsim.nam", "options", add, remove)


def set_package_options(t: Trial, fname: str, add: list[str] | None = None,
                        remove: list[str] | None = None) -> None:
    """Edit the OPTIONS block of any package file (e.g. ses.sfr, ses.wel)."""
    _edit_block(materialize(t, fname), "options", add, remove)


def put_files(t: Trial, files: dict) -> None:
    """files: {name: path or text}. A value containing a newline is written as text."""
    for name, src in files.items():
        dst = t.dir / name
        if dst.is_symlink() or dst.exists():
            dst.unlink()
        if isinstance(src, str) and "\n" in src:
            dst.write_text(src)
        else:
            shutil.copy2(Path(src), dst)


_BASE_ARRAYS: dict | None = None


def base_arrays() -> dict:
    """Base model arrays (cached in cache/base_arrays.npz): top (nrow,ncol), botm, idomain,
    icelltype, k, k33, strt (nlay,nrow,ncol), thick, and the SFR reach cells."""
    global _BASE_ARRAYS
    if _BASE_ARRAYS is not None:
        return _BASE_ARRAYS
    f = CACHE / "base_arrays.npz"
    if not f.exists():
        import flopy
        CACHE.mkdir(parents=True, exist_ok=True)
        sim = flopy.mf6.MFSimulation.load(sim_ws=str(BASE), load_only=["dis", "npf", "ic", "sfr"],
                                          verbosity_level=0)
        g = sim.get_model(NAME)
        sfr = np.zeros((NLAY, NROW, NCOL), bool)
        for c in g.get_package("sfr_0").packagedata.get_data()["cellid"]:
            sfr[c] = True
        np.savez_compressed(f, top=g.dis.top.array, botm=g.dis.botm.array, idomain=g.dis.idomain.array,
                            icelltype=g.npf.icelltype.array, k=g.npf.k.array, k33=g.npf.k33.array,
                            strt=g.ic.strt.array, sfr=sfr)
    a = dict(np.load(f))
    tops = np.concatenate([a["top"][None], a["botm"][:-1]])
    a["thick"] = tops - a["botm"]
    _BASE_ARRAYS = a
    return a


def _write_array(t: Trial, name: str, arr: np.ndarray, integer: bool = False) -> list[str]:
    """Write a 2-D or 3-D array as one ASCII external file per layer; return the griddata lines."""
    ext = t.dir / "ext"
    ext.mkdir(exist_ok=True)
    arr = np.asarray(arr)
    fmt = "%d" if integer else "%.15g"
    if arr.ndim == 2:
        fn = ext / f"{name}.txt"
        np.savetxt(fn, arr, fmt=fmt)
        return [f"  {name}", f"    OPEN/CLOSE  ext/{fn.name}  FACTOR  1"]
    out = [f"  {name}  LAYERED"]
    for k in range(arr.shape[0]):
        fn = ext / f"{name}_l{k + 1}.txt"
        np.savetxt(fn, arr[k], fmt=fmt)
        out.append(f"    OPEN/CLOSE  ext/{fn.name}  FACTOR  1")
    return out


def write_griddata(t: Trial, pkg: str, arrays: dict, options: list[str] | None = None) -> None:
    """Regenerate ses.npf, ses.ic or ses.dis with external arrays. Arrays not given come from
    the base. ``options`` replaces the OPTIONS block content (None keeps the base options).
    npf arrays: icelltype, k, k33 (plus any extra NPF griddata array, e.g. wetdry, k22).
    ic arrays: strt. dis arrays: top, botm, idomain (delr/delc stay 500 ft)."""
    a = base_arrays()
    fname = {"npf": "ses.npf", "ic": "ses.ic", "dis": "ses.dis"}[pkg]
    if options is None:
        txt = (BASE / fname).open().read(20000)
        m = re.search(r"BEGIN\s+options\s*\n(.*?)END\s+options", txt, re.S | re.I)
        options = [ln.strip() for ln in m.group(1).splitlines() if ln.strip()]
    order = {"npf": ["icelltype", "k", "k33"], "ic": ["strt"], "dis": ["top", "botm", "idomain"]}[pkg]
    order += [n for n in arrays if n not in order]
    p = t.dir / fname
    if p.is_symlink() or p.exists():
        p.unlink()
    lines = ["BEGIN options"] + [f"  {o}" for o in options] + ["END options", ""]
    if pkg == "dis":
        lines += ["BEGIN dimensions", f"  NLAY  {NLAY}", f"  NROW  {NROW}", f"  NCOL  {NCOL}",
                  "END dimensions", ""]
    lines.append("BEGIN griddata")
    if pkg == "dis":
        lines += ["  delr", f"    CONSTANT  {DELR}", "  delc", f"    CONSTANT  {DELC}"]
    for n in order:
        arr = arrays.get(n, a.get(n))
        if arr is None:
            raise KeyError(n)
        lines += _write_array(t, n, arr, integer=n in ("icelltype", "idomain", "iconvert"))
    lines.append("END griddata\n")
    p.write_text("\n".join(lines))
    if pkg == "dis":
        t.notes.append("DIS regenerated: the grb file is rewritten by mf6")


def set_starting_heads(t: Trial, heads) -> None:
    """Starting heads from a 3-D array or a MODFLOW head file (last record)."""
    if not isinstance(heads, np.ndarray):
        import flopy
        heads = flopy.utils.HeadFile(str(heads)).get_data()
    write_griddata(t, "ic", {"strt": np.asarray(heads, float)})


# ------------------------------------------------------------------------------------------
# run and compare
# ------------------------------------------------------------------------------------------

def run_mf6(t: Trial, timeout_s: int = TIMEOUT_S) -> dict:
    t0 = time.time()
    # Python's own timeout, not the coreutils `timeout` command, which macOS lacks. (Windows is
    # not supported: new_trial symlinks the large input files.) On expiry subprocess.run kills
    # mf6; returncode 124 keeps the old meaning.
    with open(t.dir / "run.log", "w") as log:
        try:
            p = subprocess.run([str(MF6)], cwd=t.dir, stdout=log, stderr=subprocess.STDOUT,
                               timeout=timeout_s)
            rc, timed_out = p.returncode, False
        except subprocess.TimeoutExpired:
            rc, timed_out = 124, True
    wall = time.time() - t0
    return {"returncode": rc, "timed_out": timed_out, "wall_s": round(wall, 2)}


def cleanup(t: Trial, limit_mb: float = 100.0) -> list[str]:
    removed = []
    grb = t.dir / "ses.dis.grb"
    if (t.dir / "ses.dis").is_symlink() and grb.exists():   # identical to the base grb
        grb.unlink()
        removed.append(grb.name)
    for p in t.dir.rglob("*"):
        if p.is_symlink() or not p.is_file():
            continue
        if p.suffix == ".cbc" or (p.stat().st_size > limit_mb * 1e6 and p.name not in ("ses.hds",)):
            removed.append(p.name)
            p.unlink()
    return removed


def _lrc(user_node: int) -> tuple[int, int, int]:
    """1-based user node (as in ses.ims.csv) -> 1-based (layer, row, col)."""
    u = int(user_node) - 1
    return u // (NROW * NCOL) + 1, (u % (NROW * NCOL)) // NCOL + 1, u % NCOL + 1


def convergence(d: Path, tols=(0.01, 0.1, 5.0), inner_maximum: int | None = None) -> dict:
    out: dict = {"normal_termination": False}
    sl = d / "mfsim.lst"
    if sl.exists():
        txt = sl.read_text(errors="replace")
        out["normal_termination"] = "Normal termination of simulation" in txt
        e = re.search(r"ERROR REPORT:\s*\n(.*?)(?:\n\s*\n\s*\n|\Z)", txt, re.S)
        if e:
            out["mf6_error_report"] = " ".join(e.group(1).split())[:2000]
        m = re.search(r"Elapsed run time:\s*(.*)", txt)
        if m:
            out["mf6_elapsed"] = m.group(1).strip()
    f = d / "ses.ims.csv"
    if not f.exists():
        return out
    rows = list(csv.DictReader(f.open()))
    if not rows:
        return out
    dv = np.array([float(r["solution_outer_dvmax"]) for r in rows])
    nodes = [int(r["solution_outer_dvmax_node"]) for r in rows]
    inner = [int(r["inner_iterations"]) for r in rows]
    a = np.abs(dv)
    out.update({
        "outer_iterations": len(rows),
        "total_inner_iterations": int(rows[-1]["total_inner_iterations"]),
        "last_outer_dvmax_ft": float(dv[-1]),
        "max_abs_outer_dvmax_last_20_ft": float(a[-20:].max()),
        "min_abs_outer_dvmax_ft": float(a.min()),
        "sign_flips_last_50": int((np.sign(dv[-50:][1:]) != np.sign(dv[-50:][:-1])).sum()),
    })
    for tol in tols:
        hit = np.nonzero(a <= tol)[0]
        out[f"passes_at_{tol:g}_ft"] = bool(hit.size)
        out[f"first_outer_at_or_below_{tol:g}_ft"] = int(hit[0] + 1) if hit.size else None
    if inner_maximum:
        out["outer_iterations_with_inner_at_maximum"] = int(sum(i >= inner_maximum for i in inner))
    vals, counts = np.unique(nodes[-min(100, len(nodes)):], return_counts=True)
    top = sorted(zip(counts, vals), reverse=True)[:8]
    out["dvmax_nodes_last_100"] = [{"node": int(n), "lrc": _lrc(n), "count": int(c)} for c, n in top]
    return out


def _converter():
    spec = importlib.util.spec_from_file_location("convert_sepuget_to_mf6",
                                                  REPO / "scripts/convert_sepuget_to_mf6.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_REF = None


def reference_heads() -> np.ndarray:
    """NWT rerun heads. 52 active cells hold 999.0 in the rerun file where the archived
    SES_ss_last.hds holds the 1e30 dry/no-flow flag; they are set to 1e30 here so that
    compare_heads drops them (otherwise they show up as a ~992 ft 'maximum difference')."""
    global _REF
    if _REF is None:
        import flopy
        h = flopy.utils.HeadFile(str(NWT_HDS)).get_data().astype(float)
        flag = (base_arrays()["idomain"] > 0) & (h == 999.0)
        h[flag] = 1.0e30
        _REF = h
    return _REF


def compare(t_or_dir, fidelity: str | None = None, description: str | None = None,
            extra: dict | None = None) -> dict:
    """Convergence, budget and heads against the NWT rerun; writes comparison.json."""
    import flopy

    d = t_or_dir.dir if isinstance(t_or_dir, Trial) else Path(t_or_dir)
    prev = {}
    if (d / "comparison.json").exists():
        prev = json.loads((d / "comparison.json").read_text())
    cv = _converter()
    ims_txt = (d / "ses.ims").read_text() if (d / "ses.ims").exists() else ""
    m = re.search(r"INNER_MAXIMUM\s+(\d+)", ims_txt, re.I)
    rep: dict = {
        "tag": d.name,
        "fidelity": fidelity or prev.get("fidelity"),
        "description": description or prev.get("description"),
        "ai_assistance": "Run and compared with AI assistance (Claude Code).",
        "reference": str(NWT_HDS),
        "convergence": convergence(d, inner_maximum=int(m.group(1)) if m else None),
    }
    for k in ("run", "notes", "removed_large_files"):
        if k in prev:
            rep[k] = prev[k]
    if extra:
        rep.update(extra)
    lst = d / "ses.lst"
    try:
        b = cv.mf6_budget(lst)
        rep["budget"] = b
        rep["percent_discrepancy"] = b["percent_discrepancy"]
    except Exception as e:  # noqa: BLE001
        rep["budget_error"] = repr(e)
    hds = d / "ses.hds"
    if hds.exists() and hds.stat().st_size > 0:
        a = base_arrays()
        h = flopy.utils.HeadFile(str(hds)).get_data()
        href = reference_heads()
        ib = (a["idomain"] != 0).astype(int)      # base active cells, whatever the trial did
        heads = cv.compare_heads(h, href, ib, a["top"], a["botm"], DELR, DELC)
        rep["heads_vs_nwt"] = heads
        s = heads["saturated_cells_in_corridor"]
        rep["headline_saturated_corridor"] = {k: s.get(k) for k in
                                              ("n", "median_abs_ft", "p95_abs_ft", "max_abs_ft",
                                               "fraction_within_1ft", "mean_ft")}
    else:
        rep["heads_vs_nwt"] = None
    (d / "comparison.json").write_text(json.dumps(rep, indent=2) + "\n")
    return rep


def run_trial(tag: str, modify=None, files: dict | None = None, outer_maximum: int | None = None,
              fidelity: str = "", description: str = "", timeout_s: int = TIMEOUT_S,
              keep_existing: bool = False) -> dict:
    """Make runs/<tag>, apply ``files`` then ``modify(trial)``, run mf6 with a timeout,
    compare, clean up. Returns the comparison dict (also in runs/<tag>/comparison.json)."""
    if fidelity not in FIDELITY:
        raise ValueError(f"fidelity must be one of {FIDELITY}")
    t = new_trial(tag, overwrite=not keep_existing)
    if outer_maximum is not None:
        set_ims(t, nonlinear={"OUTER_MAXIMUM": int(outer_maximum)})
    if files:
        put_files(t, files)
    if modify is not None:
        modify(t)
    run = run_mf6(t, timeout_s)
    rep = compare(t, fidelity, description)
    rep["run"] = run
    rep["notes"] = t.notes
    rep["removed_large_files"] = cleanup(t)
    (t.dir / "comparison.json").write_text(json.dumps(rep, indent=2) + "\n")
    return rep


def summary_line(rep: dict) -> str:
    c, h = rep.get("convergence", {}), rep.get("headline_saturated_corridor") or {}
    return (f"{rep['tag']}: outer {c.get('outer_iterations')} last dvmax {c.get('last_outer_dvmax_ft')} "
            f"pass0.01={c.get('passes_at_0.01_ft')} pass0.1={c.get('passes_at_0.1_ft')} "
            f"pass5={c.get('passes_at_5_ft')} budget% {rep.get('percent_discrepancy')} | corridor sat "
            f"median {h.get('median_abs_ft')} p95 {h.get('p95_abs_ft')} max {h.get('max_abs_ft')} "
            f"within1ft {h.get('fraction_within_1ft')} | wall {rep.get('run', {}).get('wall_s')} s")


def _parse_ims(items: list[str]) -> dict:
    upd: dict = {"options": {}, "nonlinear": {}, "linear": {}}
    for it in items or []:
        key, _, val = it.partition("=")
        block, _, kw = key.partition(".")
        upd[block][kw] = None if val == "None" else val
    return upd


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--tag", required=True)
    r.add_argument("--fidelity", required=True, choices=FIDELITY)
    r.add_argument("--desc", required=True)
    r.add_argument("--outer-maximum", type=int)
    r.add_argument("--ims", nargs="*", default=[], help="block.KEY=value, e.g. nonlinear.UNDER_RELAXATION_KAPPA=0.05")
    r.add_argument("--npf-add", nargs="*", default=[])
    r.add_argument("--npf-remove", nargs="*", default=[])
    r.add_argument("--nam-add", nargs="*", default=[])
    r.add_argument("--nam-remove", nargs="*", default=[])
    r.add_argument("--start-heads", help="head file whose last record becomes STRT")
    c = sub.add_parser("compare")
    c.add_argument("--tag", required=True)
    a = p.parse_args()
    if a.cmd == "run":
        def mod(t):
            u = _parse_ims(a.ims)
            set_ims(t, **u)
            if a.npf_add or a.npf_remove:
                set_npf_options(t, a.npf_add, a.npf_remove)
            if a.nam_add or a.nam_remove:
                set_nam_options(t, a.nam_add, a.nam_remove)
            if a.start_heads:
                set_starting_heads(t, a.start_heads)
        rep = run_trial(a.tag, modify=mod, outer_maximum=a.outer_maximum, fidelity=a.fidelity,
                        description=a.desc)
    else:
        rep = compare(RUNS / a.tag)
    print(summary_line(rep))


if __name__ == "__main__":
    main()
