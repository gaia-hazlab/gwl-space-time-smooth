"""MODFLOW 6 ensemble runner over the MODFLOW 6 API: pause, update, resume between stress periods.

Issue #289, first part. N members, each a MODFLOW 6 simulation written by a caller's ``build``
function with its own parameter set, are advanced one stress period at a time in one Python
process. Between periods the caller reads heads (``get_heads``) and writes analysis heads
(``set_heads``). In a transient period of a Newton model, MODFLOW 6 starts the next time step from
the written heads (tested). Every write is booked as a storage increment dV = V(h_a) - V(h_f),
split into its specific-storage and specific-yield parts, where V is MODFLOW 6's own storage
function (see ``storage_volume``), in a ledger kept apart from MODFLOW 6's physical budget. A
test drives isolated cells with wells sized from the booked per-cell dV and checks that MODFLOW 6
lands on the analysis heads, across a layer bottom and above the model top.

``set_heads`` refuses writes the ledger cannot book correctly: before a steady-state period (MF6
uses the heads only as a starting guess), at constant-head cells, in models without Newton, with
STO options or packages whose storage the function does not cover (STORAGECOEFFICIENT,
SS_CONFINED_ONLY, the original specific-storage formulation, TVS, CSUB, UZF), and, unless
``allow_above_top`` is set, above the top of the uppermost active convertible cell of a column,
where the water would pond at land surface rather than enter storage.

How the members share a process. libmf6 keeps its state in module-level Fortran variables, so one
loaded copy holds one simulation. Each member gets a private copy of the library file, named per
Ensemble instance, and loads it with its own handle (xmipy ``XmiWrapper``); the Fortran runtime
libraries are loaded once, globally, from the directory of the original library. With no update,
members advanced together write heads bit for bit equal to those of the ``mf6`` executable run on
each simulation alone (tested on the #275 smoke fixture, on one machine). Members cannot
be advanced from threads (xmipy changes the working directory around each call, and the runtime's
file units are shared). A fatal error inside libmf6 (bad input) ends the whole Python process. A
member whose solver does not converge in a time step raises ``RuntimeError``.

Not done here (see #289): the land-surface half and the root-zone transfer of an analysis above the
model top (#280); the constrained, constitutively reconciled update and its clip rule (#304); UZF
water content in segmented runs (#303); cold restart from files and the operation-mode decision
(#308); the seeded RNG helper (#155) and member identity records (#187). Known limitation for
#304: dV/dh jumps at a cell top or bottom (Sy A below a convertible cell's top, Ss A b above it),
so zero-mean head increments around a kink book a non-zero mean volume.

Volumes are in model length units cubed. The MODFLOW 6 API is described by Hughes et al. (2022,
Environmental Modelling & Software 148, 105257, doi:10.1016/j.envsoft.2021.105257). Written with
AI assistance (Claude Code).
"""

from __future__ import annotations

import ctypes
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

_RUNTIME = ("libgcc_s.so.1", "libquadmath.so.0", "libgfortran.so.5")
_loaded_runtime: set[str] = set()


def default_libmf6() -> Path:
    """``libmf6.so`` of the environment that provides the ``mf6`` executable on PATH."""
    exe = shutil.which("mf6")
    if exe is None:
        raise FileNotFoundError("mf6 is not on PATH, so libmf6 cannot be located")
    lib = Path(exe).resolve().parent.parent / "lib" / "libmf6.so"
    if not lib.exists():
        raise FileNotFoundError(f"{lib} does not exist")
    return lib


def _preload_runtime(lib_dir: Path) -> None:
    """Load the Fortran runtime next to libmf6 once, globally, so library copies elsewhere link."""
    for name in _RUNTIME:
        path = lib_dir / name
        if str(path) not in _loaded_runtime and path.exists():
            ctypes.CDLL(str(path), mode=ctypes.RTLD_GLOBAL)
            _loaded_runtime.add(str(path))


# --------------------------------------------------------------------------------------
# MODFLOW 6 storage function
# --------------------------------------------------------------------------------------

def quadratic_saturation(top, bot, h, eps: float):
    """MODFLOW 6's ``sQuadraticSaturation`` (SmoothingFunctions.f90, version 6.7.0), vectorised:
    the saturated fraction of a cell, linear in the head and smoothed over ``eps`` of the
    thickness at both ends. MF6's storage package uses eps = 1e-6 under Newton and 0 otherwise."""
    top, bot, h = (np.asarray(a, float) for a in (top, bot, h))
    b = top - bot
    br = np.clip((h - bot) / np.where(b > 0, b, 1.0), 0.0, 1.0)
    if eps <= 0:
        return np.where(b > 0, br, 0.0)
    av = 1.0 / (1.0 - eps)
    bri = 1.0 - br
    y = np.where(br < eps, av * 0.5 * br * br / eps,
                 np.where(br < 1.0 - eps, av * br + 0.5 * (1.0 - av),
                          np.where(br < 1.0, 1.0 - av * 0.5 * bri * bri / eps, 1.0)))
    return np.where(b > 0, y, 0.0)


def storage_components(h, top, bot, area, ss, sy, iconvert, newton: bool = True):
    """``(V_ss, V_sy)`` per cell; their sum is ``storage_volume``."""
    h, top, bot, area, ss, sy = (np.asarray(a, float) for a in (h, top, bot, area, ss, sy))
    conv = np.asarray(iconvert) != 0
    b = top - bot
    s = quadratic_saturation(top, bot, h, 1e-6 if newton else 0.0)
    v_ss = np.where(conv, ss * area * b * s * (h - bot - 0.5 * b * s), ss * area * b * h)
    v_sy = np.where(conv, sy * area * b * s, 0.0)
    return v_ss, v_sy


def storage_volume(h, top, bot, area, ss, sy, iconvert, newton: bool = True) -> np.ndarray:
    """Water stored per cell, up to a constant per cell, as MODFLOW 6.7's STO package books it
    (default options: specific storage, not SS_CONFINED_ONLY, not the original formulation).

    From GwfStorageUtils.f90: a time step's storage rate is (V(h_old) - V(h_new)) / dt with

    - specific storage: V_ss = Ss A b s (h - bot - b s / 2) in a convertible cell, Ss A b h in a
      confined one, where b is the cell thickness and s the saturated fraction;
    - specific yield (convertible cells): V_sy = Sy A b s.

    So the difference of this function between two head fields is the storage change MODFLOW 6
    would report for a time step between them."""
    v_ss, v_sy = storage_components(h, top, bot, area, ss, sy, iconvert, newton)
    return v_ss + v_sy


# --------------------------------------------------------------------------------------
# members and ensemble
# --------------------------------------------------------------------------------------

@dataclass
class Increment:
    """One booked change of a member's heads: dV = V(h_after) - V(h_before), summed over cells."""

    member: int
    period: int                 # last completed stress period (0-based); the write precedes the next
    time: float
    label: str
    dv: float                   # dv_ss + dv_sy
    dv_ss: float                # specific-storage part
    dv_sy: float                # specific-yield part
    cells_changed: int
    cells_below_bottom: int     # convertible cells written below their bottom (volume clipped at 0)
    cells_confined_below_top: int   # confined cells written below their top (MF6 keeps them confined)
    cells_above_top: int        # cells written above their top (allowed only below the uppermost cell)


def _sto_transient_flags(sto_file: Path | None, nper: int) -> list[bool]:
    """Transient flag of every stress period from the STO file's PERIOD blocks. A flag holds until
    the next block; before the first block a period is transient (``iss = 0`` at allocation in
    gwf-sto.f90, version 6.7.0). Without a STO package every period is steady state."""
    if sto_file is None:
        return [False] * nper
    blocks: dict[int, bool] = {}
    current = None
    for line in Path(sto_file).read_text().splitlines():
        words = line.split("#")[0].split()
        if len(words) >= 3 and words[0].upper() == "BEGIN" and words[1].upper() == "PERIOD":
            current = int(words[2])
        elif words and words[0].upper() == "END":
            current = None
        elif current is not None and words:
            if words[0].upper() == "TRANSIENT":
                blocks[current] = True
            elif words[0].upper() == "STEADY-STATE":
                blocks[current] = False
    flags, flag = [], True
    for k in range(1, nper + 1):
        flag = blocks.get(k, flag)
        flags.append(flag)
    return flags


class Member:
    """One MODFLOW 6 simulation in ``ws`` driven through a private copy of libmf6."""

    UNSUPPORTED_PACKAGES = ("uzf", "csub")

    def __init__(self, ws: Path, lib: Path, index: int):
        import flopy

        self.ws, self.lib, self.index = Path(ws), Path(lib), index
        sim = flopy.mf6.MFSimulation.load(sim_ws=str(self.ws), verbosity_level=0)
        names = sim.model_names
        if len(names) != 1:
            raise ValueError(f"member {index}: expected one model, found {names}")
        gwf = sim.get_model(names[0])
        self.model = names[0].upper()
        dis = gwf.get_package("dis")
        if dis is None or dis.package_type != "dis":
            raise ValueError(f"member {index}: only structured (DIS) grids are supported")
        nlay, nrow, ncol = dis.nlay.get_data(), dis.nrow.get_data(), dis.ncol.get_data()
        self.shape = (nlay, nrow, ncol)
        top = np.broadcast_to(dis.top.array, (nrow, ncol))
        self.bot = np.asarray(dis.botm.array, float).reshape(self.shape)
        self.top = np.concatenate([top[None], self.bot[:-1]])
        idomain = dis.idomain.array
        self.active = np.ones(self.shape, bool) if idomain is None else np.asarray(idomain).reshape(self.shape) > 0
        delr = np.broadcast_to(dis.delr.array, (ncol,))
        delc = np.broadcast_to(dis.delc.array, (nrow,))
        self.area = np.broadcast_to(np.outer(delc, delr), self.shape)
        sto = gwf.get_package("sto")
        if sto is None:
            self.ss = self.sy = np.zeros(self.shape)
            self.iconvert = np.zeros(self.shape, int)
        else:
            self.ss = np.broadcast_to(np.asarray(sto.ss.array, float).reshape(-1, 1, 1)
                                      if np.ndim(sto.ss.array) == 1 else sto.ss.array, self.shape)
            self.sy = np.broadcast_to(np.asarray(sto.sy.array, float).reshape(-1, 1, 1)
                                      if np.ndim(sto.sy.array) == 1 else sto.sy.array, self.shape)
            ic = sto.iconvert.array
            self.iconvert = np.broadcast_to(np.asarray(ic).reshape(-1, 1, 1) if np.ndim(ic) == 1 else ic, self.shape)
        perlen = [float(r[0]) for r in sim.tdis.perioddata.array]
        self.nper = len(perlen)
        self.transient = _sto_transient_flags(None if sto is None else self.ws / sto.filename, self.nper)
        self.newton = bool(gwf.name_file.newtonoptions.get_data())
        self.packages = sorted({pk.package_type for pk in gwf.packagelist})
        # constant-head cells of each stress period (a period without a block keeps the last one)
        self.chd = []
        chd_pkgs = [pk for pk in gwf.packagelist if pk.package_type == "chd"]
        last = [np.zeros(self.shape, bool) for _ in chd_pkgs]
        for k in range(self.nper):
            mask = np.zeros(self.shape, bool)
            for n, pk in enumerate(chd_pkgs):
                rec = pk.stress_period_data.get_data(k)
                if rec is not None:
                    last[n] = np.zeros(self.shape, bool)
                    for cid in rec["cellid"]:
                        last[n][tuple(cid)] = True
                mask |= last[n]
            self.chd.append(mask)
        # uppermost active cell of each column
        self.uppermost = np.zeros(self.shape, bool)
        has = self.active.any(axis=0)
        kk = np.argmax(self.active, axis=0)
        ii, jj = np.nonzero(has)
        self.uppermost[kk[ii, jj], ii, jj] = True
        self.period_end = np.cumsum(perlen)
        self.api = None
        self._x = None
        self.period = -1                      # index of the last completed stress period

    # -- lifecycle ---------------------------------------------------------------------
    def initialize(self) -> None:
        from xmipy import XmiWrapper

        if self.api is not None:
            raise RuntimeError(f"member {self.index} is already initialized")
        self.api = XmiWrapper(str(self.lib), working_directory=str(self.ws))
        self.api.initialize()
        self._x = self.api.get_value_ptr(self.api.get_var_address("X", self.model))
        self._icnvg = self.api.get_var_address("ICNVG", "SLN_1")
        if self._x.size != int(self.active.sum()):
            raise ValueError(f"member {self.index}: {self._x.size} solution nodes, {int(self.active.sum())} active cells")
        # STO options the storage function does not cover, read from MODFLOW 6's memory
        self.sto_options = {}
        if "sto" in self.packages:
            for name in ("ISTOR_COEF", "ICONF_SS", "IORIG_SS", "INTVS"):
                try:
                    self.sto_options[name] = int(self.api.get_value(self.api.get_var_address(name, self.model, "STO"))[0])
                except Exception:                  # not in this MODFLOW 6 version's memory
                    self.sto_options[name] = None

    def finalize(self) -> None:
        if self.api is not None:
            self.api.finalize()
            self.api = None
            self._x = None

    def _require(self) -> None:
        if self.api is None:
            raise RuntimeError(f"member {self.index} is not initialized")

    def advance_period(self) -> int:
        """Run the time steps of the next stress period; return its 0-based index. Raises
        ``RuntimeError`` if the solver fails to converge in any of them."""
        self._require()
        k = self.period + 1
        if k >= len(self.period_end):
            raise RuntimeError(f"member {self.index}: no stress period left")
        end = self.period_end[k]
        while self.api.get_current_time() < end * (1.0 - 1e-12):
            self.api.update()
            if int(self.api.get_value(self._icnvg)[0]) != 1:
                raise RuntimeError(f"member {self.index}: no convergence in stress period {k + 1} at time "
                                   f"{self.api.get_current_time()}")
        self.period = k
        return k

    @property
    def time(self) -> float:
        self._require()
        return float(self.api.get_current_time())

    # -- state -------------------------------------------------------------------------
    def get_heads(self) -> np.ndarray:
        """Copy of the heads, model shape, NaN in inactive cells."""
        self._require()
        h = np.full(self.shape, np.nan)
        h[self.active] = self._x
        return h

    def set_heads(self, h: np.ndarray) -> None:
        """Write heads (model shape; inactive cells ignored) into MODFLOW 6's head array. No checks:
        ``Ensemble.set_heads`` checks and books."""
        self._require()
        h = np.asarray(h, float).reshape(self.shape)
        if not np.isfinite(h[self.active]).all():
            raise ValueError(f"member {self.index}: non-finite head in an active cell")
        self._x[:] = h[self.active]

    def ledger_problems(self) -> list[str]:
        """Reasons the storage ledger would misbook a write before the next stress period."""
        out = []
        nxt = self.period + 1
        if nxt >= self.nper:
            out.append("no stress period left")
        elif not self.transient[nxt]:
            out.append(f"stress period {nxt + 1} is steady state, so MODFLOW 6 would use the heads only as a "
                       "starting guess")
        if not self.newton:
            out.append("the model does not use the Newton formulation (dry cells would be inactive)")
        bad = [p for p in self.UNSUPPORTED_PACKAGES if p in self.packages] + \
            [p for p in ("tvs",) if self.sto_options.get("INTVS")]
        if bad:
            out.append(f"packages whose storage the ledger does not cover: {bad}")
        for name, label in (("ISTOR_COEF", "STORAGECOEFFICIENT"), ("ICONF_SS", "SS_CONFINED_ONLY"),
                            ("IORIG_SS", "the original specific-storage formulation")):
            if self.sto_options.get(name):
                out.append(f"STO option {label}")
            elif name in self.sto_options and self.sto_options[name] is None:
                out.append(f"STO option {name} could not be read")
        return out

    def storage_parts(self, h: np.ndarray) -> tuple[float, float]:
        v_ss, v_sy = storage_components(h, self.top, self.bot, self.area, self.ss, self.sy, self.iconvert,
                                        self.newton)
        return float(v_ss[self.active].sum()), float(v_sy[self.active].sum())

    def storage(self, h: np.ndarray) -> float:
        """MODFLOW 6's storage function summed over active cells (``storage_volume``)."""
        return sum(self.storage_parts(h))


@dataclass
class Ensemble:
    """N members built by ``build(ws, **params)``, one per entry of ``param_sets``, under ``work``.

    ``advance()`` runs every member through its next stress period. ``set_heads(i, h)`` replaces
    member i's heads and books dV in ``ledger``."""

    build: Callable[..., object]
    param_sets: list[dict]
    work: Path
    lib: Path | None = None
    members: list[Member] = field(default_factory=list)
    ledger: list[Increment] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.work = Path(self.work)
        src = Path(self.lib) if self.lib is not None else default_libmf6()
        _preload_runtime(src.parent)
        libdir = self.work / "lib"
        libdir.mkdir(parents=True, exist_ok=True)
        tag = uuid.uuid4().hex[:12]           # never overwrite a library copy that may be mapped
        for n, params in enumerate(self.param_sets):
            ws = self.work / f"member{n:03d}"
            ws.mkdir(parents=True, exist_ok=True)
            self.build(ws, **params)
            lib = libdir / f"libmf6_{tag}_member{n:03d}.so"
            shutil.copy2(src, lib)
            self.members.append(Member(ws, lib, n))

    def __enter__(self) -> "Ensemble":
        try:
            self.initialize()
        except BaseException:
            self.finalize()
            raise
        return self

    def __exit__(self, *exc) -> None:
        self.finalize()

    def initialize(self) -> None:
        for m in self.members:
            m.initialize()

    def finalize(self) -> None:
        """Finalize every member (all are tried) and delete the library copies."""
        errors = []
        for m in self.members:
            try:
                m.finalize()
            except Exception as e:              # keep finalizing the others
                errors.append(e)
        for m in self.members:
            m.lib.unlink(missing_ok=True)       # a mapped copy stays valid until the process exits
        if errors:
            raise errors[0]

    def advance(self) -> int:
        """Advance every member one stress period. If a member raises, the members before it have
        already advanced; the ensemble is then out of step and should be discarded."""
        periods = {m.advance_period() for m in self.members}
        if len(periods) != 1:
            raise RuntimeError(f"members out of step: periods {sorted(periods)}")
        return periods.pop()

    def get_heads(self, i: int) -> np.ndarray:
        return self.members[i].get_heads()

    def set_heads(self, i: int, h: np.ndarray, label: str = "analysis",
                  allow_above_top: bool = False) -> Increment:
        """Write member i's heads and book the storage increment. Raises ``ValueError`` where the
        ledger would misbook the write (``Member.ledger_problems``), at a constant-head cell of the
        next period, or above the top of a column's uppermost active convertible cell unless
        ``allow_above_top``."""
        m = self.members[i]
        problems = m.ledger_problems()
        h_f = m.get_heads()
        h_a = np.where(m.active, np.asarray(h, float).reshape(m.shape), np.nan)
        changed = m.active & (h_a != h_f)
        if problems:
            raise ValueError(f"member {i}: " + "; ".join(problems))
        if (changed & m.chd[m.period + 1]).any():
            raise ValueError(f"member {i}: {int((changed & m.chd[m.period + 1]).sum())} constant-head cells "
                             "would be overwritten by MODFLOW 6")
        conv = m.iconvert != 0
        above = changed & (h_a > m.top)
        ponding = above & m.uppermost & conv
        if ponding.any() and not allow_above_top:
            raise ValueError(f"member {i}: {int(ponding.sum())} uppermost convertible cells written above their top "
                             "(water at land surface; routing it is #280)")
        ss_a, sy_a = m.storage_parts(np.where(m.active, h_a, 0.0))
        ss_f, sy_f = m.storage_parts(np.where(m.active, h_f, 0.0))
        inc = Increment(member=i, period=m.period, time=m.time, label=label,
                        dv=(ss_a + sy_a) - (ss_f + sy_f), dv_ss=ss_a - ss_f, dv_sy=sy_a - sy_f,
                        cells_changed=int(changed.sum()),
                        cells_below_bottom=int((changed & conv & (h_a < m.bot)).sum()),
                        cells_confined_below_top=int((changed & ~conv & (h_a < m.top)).sum()),
                        cells_above_top=int(above.sum()))
        m.set_heads(h_a)
        self.ledger.append(inc)
        return inc
