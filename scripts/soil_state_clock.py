"""Step clocks for the soil-state filter: which instants the model stops at, and its forcing there.

``scripts/run_soil_state_enkf.run`` advances the filter one clock step at a time. A clock gives:

  times        the step ends (UTC instants for the hourly clock, PRISM day labels for the daily one)
  dt_days      the step length, used to build the budget constants
  noise_dt_days  the model time between draws of the forcing noise (``SoilStateEnKF``)
  forcing(k)   (precip mm/step, tmean degC, pet mm/step) on the grid for step k
  day_end(k)   (index, PRISM day) when step k ends a PRISM day, else None: daily snapshots,
               the state writer and checkpoints happen there
  obs_times(dates)  the step at which a daily observation dated ``dates`` is assimilated

DailyClock is the original behaviour: one step per PRISM day (24 h ending 12:00 UTC), PRISM
forcing, and an observation of calendar day D assimilated after PRISM day D
(``soil_state_inputs.OBS_TO_MODEL_DAY_OFFSET`` = 0). Its ``precip`` hook swaps the PRISM
precipitation for another daily field, e.g. the Stage IV sum over the same 24 h.

HourlyClock steps one hour at a time, labelled by the hour each step ends (Stage IV's convention).
Precipitation is the Stage IV accumulation of that hour, remapped to 90 m (``src.data.
stage4_regrid``). Temperature and PET are PRISM daily values spread over the hours of their PRISM
day (``src.models.subdaily_forcing``). With ``shape="flat"`` every hour gets 1/24 of the Stage IV
PRISM-day total, the PRISM daily mean temperature and 1/24 of the daily PET, which isolates the
effect of the step length from the effect of the sub-daily forcing. A daily-mean observation of
Pacific calendar day D is assimilated after the step ending ``obs_hour_utc`` on D (default 20:00
UTC = 12:00 PST, the middle of the day it averages).

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.models.subdaily_forcing import (daylight_weights, diurnal_temperature, prism_day,
                                         prism_day_hours)

OBS_HOUR_UTC = 20       # 12:00 PST: the centre of a Pacific calendar day's daily mean


class DailyClock:
    """One step per PRISM day, PRISM forcing: what ``run`` always did."""
    dt_days = 1.0
    noise_dt_days = 1.0
    log_every = 10

    def __init__(self, inp, precip=None, label="daily"):
        self.inp = inp
        self.times = inp.days
        self.days = inp.days
        self._precip = precip
        self.label = label

    def __len__(self):
        return len(self.times)

    def forcing(self, k):
        p, t, e = self.inp.forcing(self.times[k])
        if self._precip is not None:
            p = self._precip(self.times[k])
        return p, t, e

    def day_end(self, k):
        return k, self.times[k]

    def obs_times(self, dates):
        return pd.to_datetime(dates)


class HourlyClock:
    """One-hour steps from ``start`` (exclusive) to ``end`` (inclusive), both UTC instants.

    ``start`` should be the end of a PRISM day (12:00 UTC), the instant a daily checkpoint holds;
    ``inp`` must hold the PRISM days of every hour (``prism_day``)."""
    dt_days = 1.0 / 24.0
    log_every = 24 * 5

    def __init__(self, inp, stage4, start, end, shape="diurnal", noise_dt_days=1.0,
                 obs_hour_utc=OBS_HOUR_UTC, label=None):
        if shape not in ("diurnal", "flat"):
            raise ValueError("shape is 'diurnal' or 'flat'")
        start, end = pd.Timestamp(start), pd.Timestamp(end)
        self.times = pd.date_range(start + pd.Timedelta(hours=1), end, freq="h")
        self.pday = prism_day(self.times)
        missing = set(self.pday) - set(inp.days)
        if missing:
            raise ValueError(f"PRISM days not loaded: {sorted(missing)[:3]}")
        ends = self.times[self.times.hour == 12]
        self.days = pd.DatetimeIndex(prism_day(ends))          # PRISM days that end in the run
        self.inp, self.stage4, self.shape = inp, stage4, shape
        self.noise_dt_days = float(noise_dt_days)
        self.obs_hour_utc = int(obs_hour_utc)
        self.label = label or f"hourly-{shape}"
        self._day = None
        X, Y = np.meshgrid(inp.xs, inp.ys)
        from pyproj import Transformer
        self.lon, self.lat = Transformer.from_crs(5070, 4326, always_xy=True).transform(X, Y)

    def __len__(self):
        return len(self.times)

    def _load_day(self, day):
        inp = self.inp
        hours = prism_day_hours(day)
        tmean, tmin, tmax, pet = (inp.field(v, day) for v in ("tmean_c", "tmin_c", "tmax_c",
                                                               "pet_mm"))
        self._hours = {t: i for i, t in enumerate(hours)}
        if self.shape == "diurnal":
            self._T = diurnal_temperature(tmean, tmin, tmax, hours)
            self._W = daylight_weights(hours, self.lat, self.lon)
            self._pet = pet
        else:
            self._tmean = tmean
            self._pet = pet
            self._P = self.stage4.day_sum(hours) / 24.0
        self._day = day

    def forcing(self, k):
        t, day = self.times[k], self.pday[k]
        if day != self._day:
            self._load_day(day)
        i = self._hours[t]
        valid = self.inp.valid
        if self.shape == "diurnal":
            p = self.stage4.hour(t)
            tm = np.where(valid, self._T[i], 0.0)
            e = np.where(valid, self._pet * self._W[i], 0.0)
        else:
            p = self._P
            tm = self._tmean
            e = self._pet / 24.0
        return p, tm, e

    def day_end(self, k):
        t = self.times[k]
        if t.hour != 12:
            return None
        d = self.pday[k]
        return int(self.days.get_loc(d)), d

    def obs_times(self, dates):
        return pd.to_datetime(dates) + pd.Timedelta(hours=self.obs_hour_utc)
