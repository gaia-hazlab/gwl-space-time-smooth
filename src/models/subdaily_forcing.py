"""Spread daily forcing over hours, preserving the daily value.

Time convention (UTC throughout). An hourly step is labelled by the hour at which it ENDS, as Stage
IV labels its files: the step labelled 13:00 covers 12:00-13:00 UTC. A PRISM day D is the 24 h
ending 12:00 UTC on D (04:00 PST), so it is made of the hourly steps ending 13:00 UTC on D-1
through 12:00 UTC on D. ``prism_day`` maps an hour to its PRISM day. On the December 2025 corridor
data, PRISM daily precipitation correlates at r = 0.97 with the Stage IV sum over exactly that
window, and at r = 0.42-0.48 with the windows one day earlier or later (docs/hourly_step.md).

Temperature. PRISM gives daily minimum and maximum. Within PRISM day D the hourly temperature is

    T(t) = Tmean_D + (Tmax_D - Tmin_D) / 2 * cos(2 pi (t_local - 15 h) / 24 h),

evaluated at the middle of each hour, with t_local in Pacific standard time (UTC - 8 h): a
symmetric cosine with its maximum at 15:00 and its minimum at 03:00 local. The 24 hourly values
average to Tmean_D exactly (the cosine sums to zero over 24 evenly spaced points), so the daily
mean the daily run sees is unchanged. The window 04:00 PST on D-1 to 04:00 PST on D holds one
afternoon (D-1) and one night, which is where PRISM's maximum and minimum for day D come from. The
real minimum is near sunrise (about 07:45 PST in December), not at 03:00; the cosine is a stated
simplification, not a fit.

PET. The daily Hargreaves PET is spread over the PRISM day in proportion to the hourly mean of
max(cos(solar zenith), 0) at each cell (NOAA / Spencer 1971 solar position), normalised so that the
24 hourly values sum to the daily value. PET is zero at night.

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

LOCAL_UTC_OFFSET_H = -8.0      # Pacific standard time; December has no daylight saving
T_PEAK_LOCAL_H = 15.0          # hour of the cosine's maximum, local standard time
PRISM_DAY_END_UTC_H = 12       # a PRISM day ends at 12:00 UTC on its date


def prism_day(t_end):
    """PRISM day of the hourly step ending at ``t_end`` (UTC): the D with 12Z(D-1) < t_end <= 12Z(D).

    Accepts a Timestamp or a DatetimeIndex; returns the same kind, at midnight."""
    return (pd.to_datetime(t_end) - pd.Timedelta(hours=PRISM_DAY_END_UTC_H)).ceil("D")


def prism_day_hours(day):
    """The 24 hourly step ends (UTC) that make up PRISM day ``day``."""
    day = pd.Timestamp(day).normalize()
    end = day + pd.Timedelta(hours=PRISM_DAY_END_UTC_H)
    return pd.date_range(end - pd.Timedelta(hours=23), end, freq="h")


def _mid_hours_local(t_end):
    """Middle of each hourly step, as hours since local midnight (local standard time)."""
    t = pd.to_datetime(t_end) - pd.Timedelta(minutes=30) + pd.Timedelta(hours=LOCAL_UTC_OFFSET_H)
    return np.asarray(t.hour + t.minute / 60.0, dtype="float64")


def diurnal_temperature(tmean, tmin, tmax, t_end):
    """Hourly temperature for the steps ending ``t_end`` (all in one PRISM day), shape (24, ...).

    ``tmean``, ``tmin``, ``tmax`` broadcast against each other (one PRISM day). The amplitude is
    clipped at zero, so a day with tmax < tmin (it happens after interpolation in a few cells) gets
    a flat profile."""
    h = _mid_hours_local(t_end)
    shape = np.cos(2.0 * np.pi * (h - T_PEAK_LOCAL_H) / 24.0)
    amp = 0.5 * np.clip(np.asarray(tmax, float) - np.asarray(tmin, float), 0.0, None)
    return np.asarray(tmean, float)[None] + amp[None] * shape.reshape((-1,) + (1,) * np.ndim(amp))


def cos_zenith(t_utc, lat_deg, lon_deg):
    """Cosine of the solar zenith angle at instants ``t_utc`` (1-D) and points ``lat``/``lon``
    (same shape, degrees east), from the NOAA general solar position formulas (Spencer 1971).
    Returns shape (len(t_utc), *lat.shape)."""
    t = pd.to_datetime(t_utc)
    lat = np.deg2rad(np.asarray(lat_deg, float))
    lon = np.asarray(lon_deg, float)
    hour = np.asarray(t.hour + t.minute / 60.0 + t.second / 3600.0, float)
    doy = np.asarray(t.dayofyear, float)
    g = 2.0 * np.pi / 365.0 * (doy - 1.0 + (hour - 12.0) / 24.0)
    eqt = 229.18 * (0.000075 + 0.001868 * np.cos(g) - 0.032077 * np.sin(g)
                    - 0.014615 * np.cos(2 * g) - 0.040849 * np.sin(2 * g))          # minutes
    dec = (0.006918 - 0.399912 * np.cos(g) + 0.070257 * np.sin(g) - 0.006758 * np.cos(2 * g)
           + 0.000907 * np.sin(2 * g) - 0.002697 * np.cos(3 * g) + 0.00148 * np.sin(3 * g))
    ex = (slice(None),) + (None,) * lat.ndim
    tst = hour[ex] * 60.0 + eqt[ex] + 4.0 * lon[None]                               # minutes
    ha = np.deg2rad(tst / 4.0 - 180.0)
    return (np.sin(lat)[None] * np.sin(dec)[ex]
            + np.cos(lat)[None] * np.cos(dec)[ex] * np.cos(ha))


def daylight_weights(t_end, lat_deg, lon_deg, sub=6):
    """Weights (24, ...) that spread a daily total over the hourly steps ending ``t_end`` (one
    PRISM day) in proportion to the hour's mean max(cos zenith, 0), sampled at ``sub`` instants
    per hour. They sum to one over the day at every point."""
    t_end = pd.to_datetime(t_end)
    lat = np.asarray(lat_deg, float)
    w = np.empty((len(t_end),) + lat.shape)
    offs = [pd.Timedelta(minutes=60.0 * (k + 0.5) / sub) for k in range(sub)]
    for i, te in enumerate(t_end):
        start = te - pd.Timedelta(hours=1)
        inst = pd.DatetimeIndex([start + o for o in offs])
        w[i] = np.clip(cos_zenith(inst, lat, lon_deg), 0.0, None).mean(axis=0)
    tot = w.sum(axis=0)
    if np.any(tot <= 0):
        raise ValueError("no daylight in this PRISM day at some points")
    return w / tot[None]
