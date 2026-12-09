"""Observation-error budgets: what goes into R for each sensor, term by term.

The filter needs one number per observation, the error standard deviation sigma, and today that
number is a single nominal value per sensor kind (``SIGMA`` in ``scripts/run_soil_state_enkf.py``).
An error bar is a sum of different things, and they behave differently in time:

  - **instrument**: the sensor's own noise and calibration error;
  - **retrieval**: the error of turning a raw measurement (brightness temperature, a waveform
    stretch) into the quantity the operator predicts;
  - **representativeness**: the mismatch between what the sensor sees and what one model cell
    carries (a 5 cm probe against a 90 m, 1 m-deep bucket; a well screen against a cell's table);
  - **removed terms**: for dv/v-hydro, the error of the thermoelastic and tectonic terms fitted and
    removed before assimilation. A fitted rain or water-storage term stays in the observation,
    because the model predicts it.

The terms add in quadrature. Terms that are correlated in time (a level offset, a seasonal
residual) carry an e-folding time ``tau_days``; assimilated day after day as if independent, they
make the filter overconfident, which is one reason the nominal 90 % range contains 20-30 % of
held-out wells (PR #376). ``serial_sigma`` inflates such terms for a filter that
treats each day as independent.

A term with no defensible value is carried as ``nan`` with a note, not as a guess: ``sigma()``
refuses to return a total while any term is missing, unless asked to (``allow_missing=True``), and
``missing()`` lists what is still to be measured.

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np


@dataclass(frozen=True)
class ErrorTerm:
    name: str
    sigma: float                 # standard deviation, in the observation's units; nan = not known
    tau_days: float = 0.0        # e-folding time of its correlation in time; 0 = independent days
    note: str = ""               # where the number comes from, or why it is missing

    @property
    def known(self) -> bool:
        """True when both the size and the correlation time are known."""
        return bool(np.isfinite(self.sigma)) and bool(np.isfinite(self.tau_days))


@dataclass(frozen=True)
class ObservationErrorModel:
    kind: str                    # 'insitu', 'smap', 'well', 'dvv'
    units: str
    terms: tuple[ErrorTerm, ...]

    def missing(self, need_tau: bool = False) -> list[str]:
        """Terms with no size yet; with ``need_tau``, also terms with no correlation time."""
        return [t.name for t in self.terms
                if not np.isfinite(t.sigma) or (need_tau and not np.isfinite(t.tau_days))]

    def _terms(self, allow_missing, need_tau):
        miss = self.missing(need_tau)
        if miss and not allow_missing:
            what = "size or correlation time" if need_tau else "size"
            raise ValueError(f"{self.kind}: no {what} yet for {', '.join(miss)}; "
                             "pass allow_missing=True to use the known terms only")
        return [t for t in self.terms if t.name not in miss]

    def sigma(self, allow_missing: bool = False) -> float:
        """Total standard deviation of one observation: the terms in quadrature. Needs the size
        of every term, not its correlation time."""
        return float(np.sqrt(sum(t.sigma ** 2 for t in self._terms(allow_missing, False))))

    def serial_sigma(self, dt_days: float = 1.0, allow_missing: bool = False) -> float:
        """sigma for a filter that assimilates one observation every ``dt_days`` as if independent.

        A term with AR(1) correlation r = exp(-dt/tau) between successive observations carries,
        over a long record and for a slowly varying state, the information of independent
        observations with its variance multiplied by (1 + r) / (1 - r). Independent terms are left
        as they are.
        """
        if dt_days <= 0:
            raise ValueError("dt_days must be positive")
        v = 0.0
        for t in self._terms(allow_missing, True):
            if t.tau_days > 0:
                r = np.exp(-dt_days / t.tau_days)
                v += t.sigma ** 2 * (1 + r) / (1 - r)
            else:
                v += t.sigma ** 2
        return float(np.sqrt(v))

    def covariance(self, times_days, allow_missing: bool = False) -> np.ndarray:
        """Error covariance of a series of observations from one sensor at ``times_days``."""
        t = np.asarray(times_days, dtype="float64")
        d = np.abs(t[:, None] - t[None, :])
        C = np.zeros_like(d)
        for term in self._terms(allow_missing, True):
            if term.tau_days > 0:
                C += term.sigma ** 2 * np.exp(-d / term.tau_days)
            else:
                C += term.sigma ** 2 * (d == 0)
        return C

    def scaled(self, k: float) -> "ObservationErrorModel":
        """The same budget with every sigma multiplied by k, as when observations are rescaled to
        the model's climatology (``rescale_to_model`` multiplies anomalies and errors by k)."""
        return replace(self, terms=tuple(replace(t, sigma=t.sigma * k) for t in self.terms))

    def with_term(self, name: str, sigma: float, tau_days: float | None = None,
                  note: str | None = None) -> "ObservationErrorModel":
        """Fill in or change one term, e.g. a per-measurement dv/v error from codameter."""
        if name not in [t.name for t in self.terms]:
            raise KeyError(f"{self.kind} has no term {name!r}")
        out = []
        for t in self.terms:
            if t.name == name:
                t = replace(t, sigma=float(sigma),
                            tau_days=t.tau_days if tau_days is None else float(tau_days),
                            note=t.note if note is None else note)
            out.append(t)
        return replace(self, terms=tuple(out))


NAN = float("nan")

# Budgets as far as the repository can support them today. Every number names its source; nan
# marks a term that matters and has not been measured. These are starting points to be replaced by
# estimates (innovation statistics, collocation, paired wells), not calibrated values.
BUDGETS: dict[str, ObservationErrorModel] = {
    "insitu": ObservationErrorModel("insitu", "m3/m3", (
        ErrorTerm("instrument", 0.03, 0.0,
                  "nominal; the whole of SIGMA['insitu'] in scripts/run_soil_state_enkf.py today"),
        ErrorTerm("representativeness", NAN, NAN,
                  "point probe (5-81 cm) against a 90 m, 1 m bucket; not estimated. The held-out "
                  "probes show level offsets, so part of it is correlated in time"),
    )),
    "smap": ObservationErrorModel("smap", "m3/m3", (
        ErrorTerm("retrieval", 0.04, 0.0,
                  "SMAP accuracy target, 0.04 m3/m3 ubRMSE (Entekhabi et al. 2010, Proc. IEEE); "
                  "SIGMA['smap'] in scripts/run_soil_state_enkf.py"),
        ErrorTerm("depth mismatch", NAN, NAN,
                  "0-5 cm sensing depth against the 1 m root zone; not estimated, correlated over "
                  "dry-down times"),
    )),
    "well": ObservationErrorModel("well", "m", (
        ErrorTerm("measurement", 0.25, 0.0,
                  "nominal; SIGMA['well'] in scripts/run_soil_state_enkf.py"),
        ErrorTerm("representativeness", 2.64, NAN,
                  "upper bound: half the mean squared difference of median depths at 7,935 well "
                  "pairs < 500 m apart (docs/soil_state_reanalysis.md in PR #376). Mostly a level "
                  "offset, so its correlation time is long; not estimated"),
        ErrorTerm("datum and screen", NAN, NAN,
                  "well datum and screen depth (#9, #284); bypassed today by assimilating "
                  "depth-to-water anomalies"),
    )),
    "dvv": ObservationErrorModel("dvv", "fraction", (
        ErrorTerm("measurement", NAN, 0.0,
                  "per measurement, from coherence and bandwidth (codameter); fill with "
                  "with_term('measurement', ...) for each observation"),
        ErrorTerm("thermoelastic residual", NAN, NAN,
                  "error of the fitted and removed temperature term; correlated over weeks to a "
                  "season, and collinear with water storage over a Pacific Northwest season"),
        ErrorTerm("tectonic residual", NAN, NAN,
                  "error of removed coseismic drops and their recovery; correlated over the "
                  "recovery time"),
    )),
}


def budget(kind: str) -> ObservationErrorModel:
    try:
        return BUDGETS[kind]
    except KeyError:
        raise KeyError(f"no error budget for {kind!r}; known: {', '.join(BUDGETS)}") from None
