"""Weather members for the forecast: a lagged ensemble from forecast start dates.

The forecast today uses one ACE2 series (raw 1 deg or Stage IV-downscaled, Brandon Kerns, UW) at
Paradise, spread over the 90 m grid by the PRISM pattern (``scripts/run_ace2_forecast.py``). One
series has no spread of its own, so the forecast ensemble's spread comes from the filter's members
and from noise, not from the weather (docs/twin/use-cases.qmd, "What is missing").

Until ACE2 is run as a true ensemble, forecasts started on different dates and valid on the same
days are the cheapest set of weather members: a lagged ensemble (Hoffman & Kalnay 1983). Kerns
suggested reading the 11-20 and 20-29 day lead bands this way (docs/soil_state_reanalysis.md,
Section 6). Each member here is one forecast run, kept whole, so its precipitation and, when it
has one, its temperature stay together; members are never assembled day by day from different runs
(#191: "Precipitation and temperature members are never independently shuffled").

What a lagged ensemble does not give. Its members differ in lead time, so the older ones are
worse, and equal weights overstate their value. The spread mixes forecast error with the change in
the atmosphere's state between start dates. It is a stand-in for an ensemble, to be replaced when
ACE2 members exist (#333 decides the forecast source by lead range).

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from src.models.forecast import ForecastForcing


@dataclass
class ForcingEnsemble:
    """Daily forcing members on a common window. Arrays are (n_members, n_days, ...)."""
    times: np.ndarray                  # (n_days,) datetime64, valid dates
    precip_mm: np.ndarray              # (m, n_days, ...) mm per day
    member_ids: tuple                  # one id per member, e.g. the start date
    lead_days: np.ndarray              # (m, n_days) lead of each value
    source: str
    tmean_c: np.ndarray | None = None  # (m, n_days, ...) from the same run as precip_mm, or None

    def __post_init__(self):
        m = len(self.member_ids)
        if self.precip_mm.shape[:2] != (m, len(self.times)):
            raise ValueError("precip_mm must be (n_members, n_days, ...)")
        if self.lead_days.shape != (m, len(self.times)):
            raise ValueError("lead_days must be (n_members, n_days)")
        if self.tmean_c is not None and self.tmean_c.shape != self.precip_mm.shape:
            raise ValueError("tmean_c must have the shape of precip_mm")

    @property
    def n_members(self) -> int:
        return len(self.member_ids)

    def member(self, i: int, pet_mm, tmean_c=None) -> ForecastForcing:
        """Member i as the one-trajectory ForecastForcing that forecast.py runs.

        ``pet_mm`` (n_days, ...) and, when the member has no temperature, ``tmean_c`` come from
        outside (PRISM today), and are the same for every member.
        """
        t = self.tmean_c[i] if self.tmean_c is not None else tmean_c
        return ForecastForcing(times=self.times, precip_mm=self.precip_mm[i],
                               pet_mm=np.broadcast_to(pet_mm, self.precip_mm[i].shape).copy(),
                               dt_days=1.0, tmean_c=t,
                               source=f"{self.source}/member={self.member_ids[i]}")


def lagged_ensemble(forecasts: dict, start, n_days: int, min_lead: int = 1, max_lead: int = 29,
                    source: str = "ace2/lagged", temperatures: dict | None = None) -> ForcingEnsemble:
    """Members from every run that covers ``start`` .. ``start + n_days - 1`` at leads
    ``min_lead`` .. ``max_lead`` days, newest first.

    ``forecasts``: {start date: pd.Series of daily totals indexed by valid date}, as returned by
    ``scripts/run_ace2_forecast.ace2_daily``. ``temperatures``, if given, has the same keys and
    the matching temperature series of each run. A run missing any day of the window is left out,
    never patched from another run.
    """
    start = pd.Timestamp(start).normalize()
    days = pd.date_range(start, periods=n_days, freq="D")
    ids, P, T, L = [], [], [], []
    for init in sorted(forecasts, reverse=True):
        init = pd.Timestamp(init).normalize()
        lead = np.asarray((days - init).days)
        if lead.min() < min_lead or lead.max() > max_lead:
            continue
        s = forecasts[init].reindex(days)
        if s.isna().any():
            continue
        if temperatures is not None:
            t = temperatures[init].reindex(days)
            if t.isna().any():
                continue
            T.append(t.to_numpy(dtype="float64"))
        ids.append(init.date().isoformat())
        P.append(s.to_numpy(dtype="float64"))
        L.append(lead)
    if not ids:
        raise ValueError(f"no run covers {days[0].date()}..{days[-1].date()} at leads "
                         f"{min_lead}-{max_lead} d")
    return ForcingEnsemble(times=days.to_numpy(), precip_mm=np.array(P), member_ids=tuple(ids),
                           lead_days=np.array(L), source=source,
                           tmean_c=np.array(T) if temperatures is not None else None)
