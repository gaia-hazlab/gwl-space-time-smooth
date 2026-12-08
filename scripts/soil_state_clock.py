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
effect of the step length from the effect of the sub-daily forcing. ``SHAPES`` also holds two steps
in between: Stage IV hours with the daily-mean temperature and flat PET (``stage4``), and the same
with each 6 h block of Stage IV hours made flat (``stage4-6h``). A daily-mean observation of
Pacific calendar day D is assimilated after the step ending ``obs_hour_utc`` on D (default 20:00
UTC = 12:00 PST, the middle of the day it averages).

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.models.subdaily_forcing import (daylight_weights, diurnal_temperature, prism_day,
                                         prism_day_hours)

# 12:00 PST: the centre of a Pacific calendar day's daily mean. [provisional, chosen by the agent:
# the alternatives are 12 UTC, the daily run's instant, or a time-averaged operator]
OBS_HOUR_UTC = 20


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


# sub-daily shape presets: (precipitation, temperature, PET)
SHAPES = {
    "flat": ("flat", "mean", "flat"),          # the daily forcing, 1/24 per hour: step length only
    "stage4": ("hourly", "mean", "flat"),      # + Stage IV hourly timing of the rain
    "stage4-6h": ("6h", "mean", "flat"),       # Stage IV, each 6 h block (ending 00/06/12/18Z) flat
    "diurnal": ("hourly", "diurnal", "daylight"),  # + cosine temperature day and daylight PET
}


class HourlyClock:
    """One-hour steps from ``start`` (exclusive) to ``end`` (inclusive), both UTC instants.

    ``start`` must be the end of a PRISM day (12:00 UTC), the instant a daily checkpoint holds,
    whenever the noise is held for more than one step: the noise is redrawn by step count, so a
    start at another hour would put the draws out of step with the PRISM days. ``inp`` must hold
    the PRISM days of every hour (``prism_day``).

    ``shape`` is one of ``SHAPES``: how precipitation (``flat``: 1/24 of the PRISM-day Stage IV
    total; ``6h``: the mean of the Stage IV hours of the 6 h block; ``hourly``: the Stage IV
    hour), temperature (``mean``: PRISM daily mean; ``diurnal``: the cosine day) and PET
    (``flat``: 1/24; ``daylight``: daylight weights) are spread over the hours of a PRISM day."""
    dt_days = 1.0 / 24.0
    log_every = 24 * 5

    def __init__(self, inp, stage4, start, end, shape="diurnal", noise_dt_days=1.0,
                 obs_hour_utc=OBS_HOUR_UTC, label=None):
        if shape not in SHAPES:
            raise ValueError(f"shape is one of {sorted(SHAPES)}")
        start, end = pd.Timestamp(start), pd.Timestamp(end)
        if noise_dt_days > self.dt_days and start != start.normalize() + pd.Timedelta(hours=12):
            raise ValueError("an hourly run with held noise must start at 12:00 UTC, the end of a "
                             f"PRISM day; got {start}")
        self.times = pd.date_range(start + pd.Timedelta(hours=1), end, freq="h")
        self.pday = prism_day(self.times)
        missing = set(self.pday) - set(inp.days)
        if missing:
            raise ValueError(f"PRISM days not loaded: {sorted(missing)[:3]}")
        ends = self.times[self.times.hour == 12]
        self.days = pd.DatetimeIndex(prism_day(ends))          # PRISM days that end in the run
        self.inp, self.stage4, self.shape = inp, stage4, shape
        self.p_shape, self.t_shape, self.e_shape = SHAPES[shape]
        self.noise_dt_days = float(noise_dt_days)
        self.obs_hour_utc = int(obs_hour_utc)
        self.label = label or f"hourly-{shape}"
        self._day = None
        if self.e_shape == "daylight":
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
        self._tmean, self._pet = tmean, pet
        if self.t_shape == "diurnal":
            self._T = diurnal_temperature(tmean, tmin, tmax, hours)
        if self.e_shape == "daylight":
            self._W = daylight_weights(hours, self.lat, self.lon)
        if self.p_shape == "flat":
            self._P = self.stage4.day_sum(hours) / 24.0
        self._day = day

    def forcing(self, k):
        t, day = self.times[k], self.pday[k]
        if day != self._day:
            self._load_day(day)
        i = self._hours[t]
        valid = self.inp.valid
        if self.p_shape == "hourly":
            p = self.stage4.hour(t)
        elif self.p_shape == "6h":
            p = self.stage4.block_mean(t, 6)
        else:
            p = self._P
        tm = np.where(valid, self._T[i], 0.0) if self.t_shape == "diurnal" else self._tmean
        e = np.where(valid, self._pet * self._W[i], 0.0) if self.e_shape == "daylight" \
            else self._pet / 24.0
        return p, tm, e

    def day_end(self, k):
        t = self.times[k]
        if t.hour != 12:
            return None
        d = self.pday[k]
        return int(self.days.get_loc(d)), d

    def obs_times(self, dates):
        return pd.to_datetime(dates) + pd.Timedelta(hours=self.obs_hour_utc)
