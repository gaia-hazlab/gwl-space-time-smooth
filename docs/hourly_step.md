# Hourly steps for the soil-state filter: December 2025

The soil-state filter (`docs/soil_state_reanalysis.md`) ran at a daily step, one PRISM day at a time.
On 3 December 2026 the user set hourly as the target step ("it will definitely matter for floods"),
and on 6 December chose Stage IV hourly precipitation for December 2025. This page describes how the
step became a parameter, how the hourly forcing is built, and what changed when December 2025 was
run at both steps from the same starting ensemble.

Everything here is written by an AI agent (Claude Code) working unattended overnight on
2026-12-07, and reviewed by other agents. Choices marked *provisional* were made by the agent and are
waiting for the user.

## In short

The daily path is unchanged: the new code reproduces the reference run bit for bit. With constant
forcing the scheme is first order in the step, and one term carries most of the error: a daily
step drains 39% of a day's input above field capacity within that day, hourly steps 22%.

In December 2025, going from a 24 h to a 1 h step with the same forcing makes the stations wetter
by 0.003–0.007 m³/m³ on average (at most 0.029) and the probe-well water tables deeper by
0.6–1.8 cm (at most 7.8 cm). A second realization of the forcing noise gives the same signs and
80–99% of these sizes. Changing PRISM for Stage IV moves the water table more than five times as
far (at most 44 cm). Stage IV's hourly timing changes the state much less than the step
does, but it raises the correlation of 6-hour soil-moisture changes at the two held-out stations
from 0.23 and 0.31 to 0.49.

Two findings matter for floods and for the filter. The saturation-excess runoff term is not
consistent across steps: on a cell with a 5 mm deficit, the same 60 mm day gives 55 mm of runoff at
a 24 h step and none at a 1 h step, and December basin runoff falls by 16% (10% with a second
noise seed). And the held-out
correlation rises when the model is read at the centre of the observed day, whatever the step; a
time-averaged observation operator may be worth more to the filter than the hourly step.

A cosine temperature day fits SNOTEL hourly temperature worse than the flat daily mean, so the main
hourly run keeps the daily mean every hour.

## 1. Time convention

All times are UTC. An hourly step is labelled by the hour at which it **ends**, as Stage IV labels
its files: the step labelled 13:00 covers 12:00–13:00 UTC (the GRIB header of `ST4.2025121012.01h`
has reference time 11:00 and valid time 12:00).

A **PRISM day** D is the 24 h ending 12:00 UTC on D, which is 04:00 Pacific standard time (PST, UTC −
8 h; December has no daylight saving). It is made of the hourly steps ending 13:00 UTC on D − 1
through 12:00 UTC on D. The daily filter's state for day D is the state at 12:00 UTC on D, and the
hourly filter's state after the step ending 12:00 UTC on D is the same instant. Daily snapshots,
checkpoints and the field writer act at those instants only.

The data support this labelling to within a few hours. The corridor-mean PRISM daily
precipitation of December 2025 correlates with the Stage IV sum over the 24 h ending 12:00 UTC on
the same date at r = 0.973, and with the windows one day later and one day earlier at r = 0.42
and 0.48. A finer search by a reviewer found r = 0.990 for this window and 0.996 for the window
ending three hours earlier; these data cannot separate windows a few hours apart.

For temperature, the hourly air temperature at the corridor's three SNOTEL stations gives a
partial check (section 2). PRISM's maximum and minimum for day D correlate with the station's
maximum and minimum over the Pacific calendar day D − 1 (r = 0.92–0.99) a little better than over
the PRISM-day window (r = 0.88–0.96), and much better than over Pacific day D (r = 0.59–0.72). The
first two windows share 19 of their 24 hours. These stations feed PRISM, so the result may only
say how PRISM files their daily values; it is not an independent test of PRISM's temperature day.
The hourly runs use the PRISM-day window for temperature, as the rest of the repository does.

Observations are daily means. SNOTEL soil moisture (element SMV) is the mean of hourly readings over a
Pacific-standard-time calendar day, so an observation of day D is centred at 12:00 PST = 20:00 UTC on
D. The daily filter assimilates it at the end of PRISM day D (12:00 UTC on D, 8 h before its centre;
the lag test of 3 December chose this over D + 1). The hourly filter assimilates it after the step
ending 20:00 UTC on D, the centre of the averaging window. In both, the model equivalent is the
instantaneous state at that step, not a model mean over the day. *Provisional:* 20:00 UTC was chosen
by the agent; a time-averaged operator is listed under "Not done".

## 2. Forcing

### Precipitation: Stage IV hourly, remapped by area

Stage IV is the NCEP/EMC multi-sensor (radar and gauge) precipitation analysis on the HRAP polar
stereographic grid, about 4.76 km cells. The files `data/raw/stage4/ST4.YYYYMMDDHH.01h.grib` cover
2025-11-30 01:00 to 2026-01-01 00:00 UTC, 768 hours. In the corridor no value is missing.

Each 90 m cell takes the area-weighted mean of the Stage IV cells it overlaps
(`src/data/stage4_regrid.py`). The overlap fractions come from 5 × 5 points placed in each 90 m
cell (18 m apart): a cell's weight on a Stage IV cell is the share of its points that fall in it.
This gives a fixed sparse matrix W whose rows sum to one. Two checks, both run by the December
driver on the real grid:

- **Mass.** For every Stage IV cell entirely inside the corridor, the 90 m area that W assigns to it
  is compared with its true area in EPSG:5070 (an equal-area projection), computed from its outline.
  Over 286 interior cells the largest relative error is 0.026% and the mean is 1.4 × 10⁻⁷. With
  one point per 90 m cell (nearest neighbour) the largest error on a test grid was 0.27%.
- **Daily totals.** Because W is linear and fixed, the sum of the 24 remapped hours of a PRISM day
  equals the remapped 24 h sum. Over the 31 December days the largest difference is 8.5 × 10⁻¹⁴ mm.

Most 90 m cells lie inside a single Stage IV cell, so the 90 m field is blocky at 4.76 km. The remap
conserves water; it adds no detail.

Over the corridor, the December total is 467.4 mm in PRISM and 467.1 mm in Stage IV (mean over the
749,268 valid 90 m cells, 1–31 December). The two are not independent: the atmospheric-science
reviewer notes that the NWRFC precipitation analysis behind Stage IV in the Northwest distributes
gauge totals with PRISM climatology. Basin totals differ more than the corridor mean (section 6).

On the US West Coast the hourly Stage IV field comes from the River Forecast Center's analysis, and
the 6-hourly NWRFC product is the one with full quality control (`scripts/fetch_stage4_hourly.py`).
According to the same reviewer (not checked here), the hourly fields there are the 6-hourly
gauge-based totals split into hours with the radar's hourly pattern, so the timing inside a 6-hour
block is radar timing. Within 6-hour blocks the hourly fields are not flat: of 91 wet 6-hour blocks
in the corridor, one had six equal hours. The `stage4-6h` run (section 6) makes each block flat to
test whether the within-block timing matters.

### Temperature: PRISM minimum and maximum with a cosine day

No HRRR is on disk, and no large download was started. Within PRISM day D the hourly temperature is

T(t) = T̄_D + ½ (T_max,D − T_min,D) cos(2π (t_PST − 15 h) / 24 h),

evaluated at the middle of each hour (`src/models/subdaily_forcing.py`). T̄_D is PRISM's daily mean.
The cosine peaks at 15:00 PST and is lowest at 03:00 PST. The 24 hourly values average to T̄_D
exactly, so the daily mean the daily run uses is unchanged. The window 04:00 PST on D − 1 to 04:00
PST on D holds one afternoon and one night. The real December minimum is near sunrise (about 07:45
PST), not 03:00; the cosine is a stated simplification, not a fit.

**The cosine day does not fit December.** `scripts/check_diurnal_temperature.py` compares it with
the hourly air temperature (element TOBS) at the corridor's three SNOTEL stations (Cayuse Pass
1085, Paradise 679, Burnt Mountain 942; 1,270–1,600 m), December 2025. The hourly mean is taken as
the mean of the readings at the two ends of the hour. The root-mean-square error of hourly
temperature is larger with the cosine than with the flat daily mean at every station, on wet,
dry and other days: 1.9–3.7 °C against 1.3–3.0 °C, both built from PRISM at the station's 90 m
cell. Built from the station's own daily mean, maximum and minimum, which removes PRISM's level
error, the cosine still loses: 1.5–2.6 °C against 1.1–2.0 °C. The mean observed diurnal anomaly
reaches about 0.57 (dry days) and 0.33 (wet days) of the half daily range, against 1.0 for the
cosine, with its minimum near 07:00–08:00 PST: in December most of the daily range at these sites
is weather passing, not a diurnal cycle.

![Mean diurnal temperature anomaly at three SNOTEL stations against the cosine day](assets/hourly_step/diurnal_shape.png)

What this means for snow: the model splits precipitation into rain and snow with a linear ramp
from 0 °C (all snow) to 4 °C (all rain). Fed hour by hour with Stage IV at each station cell, the
share of December precipitation falling as rain is 0.353, 0.397 and 0.851 with the flat daily
mean, 0.381, 0.419 and 0.833 with the cosine, and 0.476, 0.557 and 0.764 with the station's own
hourly temperature (stations 1085, 679, 942). The cosine moves the share by 2–3 percentage points;
the difference between PRISM and station temperature (+0.73, +0.27 and −0.97 °C on average) moves
it by 8–16. Because of this check, the main hourly run uses the daily-mean temperature every hour
(`stage4`), and the cosine run (`diurnal`) is kept as a sensitivity run. *Provisional*, chosen by
the agent.

### PET: daily value spread by daylight

The daily Hargreaves–Samani PET (FAO-56 eq. 52, from PRISM T_min and T_max) is spread over the 24
hours of its PRISM day in proportion to the hourly mean of max(cos θ_z, 0), where θ_z is the solar
zenith angle at the cell (NOAA general solar position formulas, Spencer 1971; six samples per hour).
The weights sum to one, so the daily PET is kept. PET is zero at night. December PET in the corridor
is a few tenths of a millimetre per day, so this choice has little effect.

## 3. What assumed a daily step, and what each became

| Where | Daily assumption | Now |
|---|---|---|
| `water_budget.budget_constants` | rates per step from `dt_days` | unchanged; called with the run's step. Drainage removes 1 − exp(−Δt/τ) of the storage above field capacity per step (τ = 2 d), which is exact for water already stored. Groundwater discharge to the river network, capillary rise and the legacy recession are linear in Δt (explicit Euler). |
| `water_budget.water_budget_step` | rain, runoff, AET and drainage applied in sequence within a step | unchanged. Water added during a step is drained as if it had all arrived at the start: a 24 h step drains 39% of a day's input above field capacity within that day, 24 one-hour steps drain 22%, and constant inflow in continuous time 21%. This is the main step error (section 5); it has a sign, and the hourly model keeps more water in the root zone. The saturation-excess test compares each step's liquid input with the storage left above the water table (specific yield × depth). A cell with a positive deficit makes this runoff only when one step's input exceeds the deficit, so the result depends on the step itself, not only on its error: on a 60 mm day with a 5 mm deficit, 55 mm runs off at a 24 h step and none at a 1 h step (section 5). |
| `forecast.snow_step` | degree-day melt factor per day; rain/snow ramp 0–4 °C and melt threshold 1 °C applied to a daily mean temperature | melt factor scaled by `dt_days`. The ramp and the threshold are unchanged and see the step's temperature. With the daily mean every hour (`flat`, `stage4`, `stage4-6h`) they see what the daily run sees. With the cosine (`diurnal`) they see hourly values, and a ramp chosen for daily means then counts a warm afternoon a second time (section 2). |
| `SoilStateEnKF` | constants built for one day; `forecast(dt_days=1.0)` default | the filter is built with `dt_days`, and `forecast` raises on any other step. |
| `CorrelatedNoise`, `ForcingPerturber` | AR(1) coefficient exp(−1 d / τ), τ = 3 d, one draw per call | `noise_dt_days` sets the time between draws. The hourly runs draw once per PRISM day and hold the draw for 24 steps, so each member gets the same perturbation factors as in the daily run with the same seed. *Provisional:* the other option, an hourly AR(1) with the same 3-day memory, is `--noise-step hourly`. |
| per-member parameters | drainage multiplier applied as 1 − (1 − d)^(1/m) | valid at any step (it rescales τ); unchanged. |
| `run_soil_state_enkf.run` | one loop iteration per PRISM day; observations matched by date | steps through a clock (`scripts/soil_state_clock.py`); observations matched to a step by `clock.obs_times`. |
| state writer, checkpoints | every step | at the end of each PRISM day (12:00 UTC) only. No hourly fields are written. |
| site series | one row per day | one row per step. |
| observation rescaling | each site's observations mapped to the daily reference run's open-loop mean and spread (fitted January–June 2026) | reused unchanged by every December run, hourly included. A step-dependent offset between the hourly and daily model at a site becomes a bias in the hourly innovations (section 6). |
| observation operator | the model state at the end of PRISM day D stands for the daily mean of day D | hourly runs: the state after the step ending 20:00 UTC on D. Still an instantaneous value for a 24 h mean, and R has no term for that. |
| forcing perturbations | one factor per member per day | the same; a member's rain keeps the Stage IV timing, so the ensemble has no spread in the timing of rain within a day. |
| PRISM interpolation | — | see section 7 (PROJ network grids). |

Two things do not change with the step. The relaxation to prior spread (RTPS) runs after each
analysis, and analyses still happen once a day because the observations are daily. Localization
and the gross-error check act on observations, not on steps.

## 4. The daily path is unchanged

`scripts/check_step_repro.py` reruns the reference run `cal2025_nosmap` (16 members, seed 0,
corridor box) with the new code at the daily step for 2025-01-01 to 2025-01-15, assimilating the
reference's own rescaled observations. Every member's value at every site (1,920 values, open loop
and analysis) and every cell of the daily mean and spread fields (4 × 11,807,775 values) are equal
to the reference, bit for bit. `tests/test_hourly_step.py` also holds a synthetic run frozen from the
code before the change. The restart from a checkpoint, which this check does not cover, is checked
against the reference's December in section 6.

This holds only with `PROJ_NETWORK=ON` (section 7).

## 5. The step alone: constant forcing on corridor cells

`scripts/step_convergence.py` applies constant forcing to corridor cells as one 24 h step a day
and as 2, 4, 8, 24, 48 and 96 steps a day, starting from the reference ensemble mean at each cell
on 30 November. The cells are the three SNOTEL stations, five wells picked at quantiles of height
above the nearest drainage, and five cells whose saturation deficit (specific yield × water-table
depth) is closest to 5, 15, 30, 45 and 60 mm. The forcings are idealized: storm (60 mm/day at
6 °C), mixed (20 mm/day at 2 °C) and dry (no precipitation at 3 °C), PET 0.3 mm/day.

**Stations and wells.** Largest difference in root-zone storage S after one day from the
15-minute step, over the eight cells:

| Scenario | 24 h | 12 h | 6 h | 3 h | 1 h | 30 min |
|---|---|---|---|---|---|---|
| storm (mm) | 13.32 | 6.89 | 3.45 | 1.67 | 0.46 | 0.15 |
| mixed (mm) | 2.27 | 1.17 | 0.59 | 0.28 | 0.08 | 0.03 |
| dry (mm) | 1.02 | 0.53 | 0.26 | 0.13 | 0.04 | 0.01 |

The observed order of convergence, from three successive solutions at steps in the ratio 2, is
0.90, 0.95 and 1.00 (24/12/6 h, 12/6/3 h, 1 h/30/15 min) in all three scenarios: the scheme is
first order in the step, as operator splitting predicts. On the storm day the storage difference
is 0.166–0.172 of the day's liquid input at every cell, the drained-fraction difference of
section 3 (0.39 − 0.22 = 0.17). By Richardson extrapolation the 1 h step itself is still about
0.6 mm from the converged storage after one storm day, and 1.5 mm after ten. The same storm
repeated for 10 days moves the 24 h result 33.6 mm of storage, 8.4 cm of head and 25.3 mm of
recharge from the 15-minute one.

![Step convergence, root-zone storage after one day of constant forcing](assets/hourly_step/step_convergence.png)

**Cells with a shallow water table.** Saturation-excess runoff on the storm day:

| Deficit | 24 h | 12 h | 6 h | 3 h | 1 h | 15 min |
|---|---|---|---|---|---|---|
| 5 mm | 55.0 | 50.0 | 40.0 | 20.1 | 0.0 | 0.0 |
| 15 mm | 45.1 | 30.1 | 0.2 | 0.0 | 0.0 | 0.0 |
| 30 mm | 30.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 45 mm | 15.1 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 60 mm | 1.25 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |

This runoff does not shrink smoothly with the step. It switches off once a step's input (2.5 mm in
an hour) is below the deficit, because infiltration within the step does not reduce the deficit
the test compares with. Over 10 storm days the water table reaches the surface and the runoff
does converge, to 474–479 mm at the 5 and 15 mm cells (1 h and 15 min agree within 4 mm), but
the 24 h step gives 520–550 mm there, 8–16% more. For a single storm on cells with a deficit of a few tens of
millimetres the two steps give different answers, and neither is the converged answer of a model
in which the deficit fills as rain infiltrates. A step-consistent form of this term belongs to the model, not
to this change; see section 8.

## 6. December 2025: six runs from the same state

**Set-up.** Every run starts from the reference run's checkpoint at 12:00 UTC on 30 November (16
members, seed 0) and ends at 12:00 UTC on 31 December. The checkpoint is the reference's
*analysis* ensemble. Each run is made twice: a free run, with no assimilation from 1 December on
(the files call it `ol`, but it is not the reference's open loop), and an analysis run. The
analysis assimilates the 30 daily observations of SNOTEL Cayuse Pass (sm:1085), 1–30 December;
all 30 are used in every run. Paradise (sm:679) and Burnt Mountain (sm:942) are held out, as in
the reference. No well observation falls in the corridor in December, so the water table is never
updated and its differences below are free-run differences.

| Run | Step | Precipitation | Temperature | PET |
|---|---|---|---|---|
| daily-prism | 24 h | PRISM | PRISM daily mean | PRISM daily |
| daily-stage4 | 24 h | Stage IV, 24 h ending 12:00 UTC | same | same |
| hourly-flat | 1 h | 1/24 of the same 24 h Stage IV total | daily mean | 1/24 of daily |
| hourly-stage4-6h | 1 h | Stage IV, flat within each 6 h block | daily mean | 1/24 of daily |
| hourly-stage4 | 1 h | Stage IV hour | daily mean | 1/24 of daily |
| hourly-diurnal | 1 h | Stage IV hour | cosine day | daylight weights |

Each run differs from the one above it in one thing, except the last, which changes temperature
and PET together. hourly-stage4 is the main hourly configuration (section 2). The tables are
written by `scripts/compare_hourly_step.py`.

### Forcing

The December totals over the corridor agree (PRISM 467.4 mm, Stage IV 467.1 mm), but the basins do
not. Over the eight gauge basins, Stage IV gives 22% less than PRISM above the Nisqually River near
National (12082500: 516.8 against 666.7 mm) and 39% more above gauge 12102078 (325.0 against 233.5
mm).

The forcing noise matters as much. The ensemble-mean liquid input (rain + melt) of a basin is the
precipitation times the members' mean perturbation factor, and 16 members need not average to 1.
The daily PRISM run made with the reference's own noise (`--continue-noise`, below) gets 377.4 mm
of liquid input averaged over the eight basins; the same run with new noise gets 414.9 mm, from
the same 503.0 mm of precipitation.

### Soil moisture and the water table

Free runs, daily values at 12:00 UTC, December. For each pair: the mean difference (second run
minus first) and the largest absolute difference, over the three stations (θ, m³/m³) and over
eleven water-table sites (ten probe cells and one corridor well; depth, m, positive down).

| Change | θ mean difference | θ largest | Water-table mean difference | Water-table largest |
|---|---|---|---|---|
| PRISM → Stage IV (daily) | −0.0048 to +0.0017 | 0.029 | −0.25 to −0.07 m | 0.44 m |
| 24 h → 1 h step (flat) | +0.0033 to +0.0072 | 0.029 | +0.006 to +0.018 m | 0.078 m |
| Stage IV timing between 6 h blocks | 0.0000 to +0.0004 | 0.0059 | −0.000 to +0.002 m | 0.017 m |
| Stage IV timing within 6 h blocks | −0.0001 | 0.0007 | −0.001 to −0.000 m | 0.003 m |
| cosine temperature, daylight PET | +0.0005 to +0.0023 | 0.029 | +0.000 m | 0.001 m |

For scale, the December standard deviation of the daily values is 0.017–0.035 for θ at the
stations and 0.25–0.51 m for the water-table depth.

The step changes θ by as much as the precipitation source does. Its sign is the same at every
station: the hourly model is wetter, by the drainage difference of section 5. For the water table
the step is small next to the precipitation source (a largest difference of 8 cm against 44 cm);
the hourly table is slightly deeper. Stage IV's timing within the day moves θ by at most 0.006 and
the table by at most 2 cm, and nearly all of it comes from which 6-hour block the rain falls in.
The cosine day moves θ by up to 0.029 at the stations, through snow (below).

These are differences in one ensemble mean with one realization of the forcing noise. The 24 h →
1 h pair was run again, free runs only, with a second seed for the forcing noise (`--seed 1`).
The members' parameters keep the reference seed, so they still match the checkpoint states.
The step difference has the same sign at every site. Its mean is 84–99% of the first seed's and
its largest value 80–96%: θ +0.0031 to +0.0063 on average (at most 0.026), water table
+0.5 to +1.6 cm (at most 7.1 cm). The second realization has 10% less liquid input over the
basins (376.8 against 420.4 mm, eight-basin mean), which is consistent with the smaller
differences. The basin runoff drop is where the seeds disagree most: 10% (3.95 → 3.55 mm), and
4–20% in single basins, against 16% and 6–37% with the first seed. Its size depends on the noise
realization; its sign does not. Two seeds give no interval.

Within a day the hourly runs move more than the daily snapshots show: the median daily range of θ
at the stations is 0.004–0.006 and the largest 0.08–0.13; for the water table, 2 cm and 15–17 cm.

![Station theta and probe-well water table, daily and hourly free runs](assets/hourly_step/sites_hourly_vs_daily.png)

### Where the water goes: basin totals

Averaged over the eight basins (free run, ensemble mean, December; the basins are nested, and the
mean is not area-weighted):

| Run | Liquid input | Runoff | Interflow | Baseflow | Recharge |
|---|---|---|---|---|---|
| daily-stage4 | 420.35 | 5.36 | 135.28 | 79.32 | 273.16 |
| hourly-flat | 420.35 | 4.52 | 135.26 | 79.06 | 273.24 |
| hourly-stage4-6h | 420.25 | 4.81 | 135.10 | 79.06 | 273.03 |
| hourly-stage4 | 420.23 | 4.87 | 135.07 | 79.06 | 272.98 |
| hourly-diurnal | 430.37 | 4.75 | 139.13 | 79.08 | 278.04 |

(mm.) The step leaves the monthly interflow, baseflow and recharge within 0.4% of the daily run's,
so the daily calibration targets (runoff ratio, baseflow index) should survive it. It changes
their timing: the daily step releases 39% of a day's input above field capacity the same day,
the hourly step 22%. Runoff drops by 16% (5.36 → 4.52 mm), and by 6–37% in single basins (37% at
12092000), as section 5 predicts for saturation excess; with the second noise seed the drop is
10%. Stage IV's hourly intensities give some of
it back (4.87 mm).

Liquid input of hourly-stage4 equals that of hourly-flat to 0.1 mm: Stage IV's timing does not
change the rain/snow split when the temperature is the daily mean. The cosine day adds 10.1 mm
(2.4%) to hourly-stage4, up to 23.5 mm (6%) above the Nisqually gauge (12082500) and 19.2 mm (4%)
above Electron (12092000), the high basins. Section 2 found the cosine too large in December, so this is an
upper bound on what a diurnal cycle would add, not an estimate of it.

![Cumulative precipitation and liquid input above Electron, hourly runs](assets/hourly_step/liquid_input_12092000.png)

### Timing against river gauges

The model has no channel routing; it makes streamflow generation (runoff + interflow + baseflow,
of which interflow and baseflow are 89–99% depending on the basin) over each gauge's basin.
Against USGS hourly discharge (eight gauges, values averaged over the hour ending at each label),
the hourly runs' best lagged
correlation is 0.81–0.94 (hourly-stage4) at lags of −3 to +11 h. Basin precipitation passed through
a 2-day linear reservoir, with no soil model at all, scores 0.85–0.94; it beats the model at four
gauges and loses at four. Hourly correlation cannot tell whether the model's timing is right.
At daily resolution the step changes the correlation of daily totals by up to 0.05 either way
(12092000: 0.914 → 0.864; 12102078: 0.796 → 0.856).

Storm peaks (scipy `find_peaks` on the observed hourly series, model peak sought in a window
bounded by the neighbouring peaks) give 20 peak-gauge pairs, nearly all from the 9–12 December
storms. Leaving out model peaks on a window edge, the median |observed − model| peak time is 4 h
for hourly-stage4 (18 peaks), with single peaks off by up to 23 h. A daily run's peak is the
24 h step that ends at 12:00 UTC, so its time is known to within a day only, and the daily runs
are not ranked on peak time. With three storms the peak times do not rank the hourly runs
either. At Electron the model's generation peaks at 1.4 mm/h (hourly-stage4) and
1.05 mm/h as a daily mean (daily-stage4), against 4.65 mm/h observed: December generation is too
low in every run (the deficit was known before this work).

![Hourly discharge at Puyallup River near Electron against model generation](assets/hourly_step/hydrograph_12092000.png)

### Timing against hourly soil moisture

The three stations report soil moisture every hour (AWDB, the same depths the daily observations
average). The correlation of 6-hour changes in observed and model θ (free run) at lag 0:

| Run | 1085 | 679 | 942 |
|---|---|---|---|
| hourly-flat | 0.14 | 0.23 | 0.31 |
| hourly-stage4-6h | 0.19 | 0.45 | 0.45 |
| hourly-stage4 | 0.20 | 0.49 | 0.49 |
| hourly-diurnal | 0.20 | 0.49 | 0.49 |

Stage IV's timing raises the correlation at the two held-out stations from 0.23 and 0.31 to 0.49,
mostly through the 6-hour blocks. This is the one place where the hourly forcing shows up
against an independent hourly observation. Successive 6-hour changes overlap, so the effective sample is far below the 744
hours, and no interval was computed. In the Stage IV runs the best lag is −1 to −4 h: the model's
change comes after the observed one. Stage IV precipitation at the station cells and the
stations' own hourly precipitation agree on the hour (their correlation peaks at lag 0: r = 0.71
at 679, 0.74 at 942; 1085 reports no hourly precipitation), so the hour labels do not explain the
lag. Its cause was not found.

### The filter

The hourly model is wetter than the daily one at the stations, by 0.003–0.010 on average in the
free run, at both 12:00 and 20:00 UTC. The observations are rescaled to the daily reference's climatology, so
the hourly innovations should shift. Paired on the same observations, the mean innovation at 1085
minus daily-stage4's is −0.0017 ± 0.0009 (hourly-flat), −0.0018 ± 0.0013 (hourly-stage4) and
−0.0025 ± 0.0010 (hourly-diurnal); ± is a 5-day-block standard error, six blocks. Changing PRISM
to Stage IV shifts it by −0.0019 ± 0.0013. A bias of about 0.002 carried by the rescaling is
consistent with these numbers. Per run, the mean innovation is within about one standard error of
zero.

The mean of d²/(var_y + R) is 0.087–0.121 in every run: in root-mean-square terms the innovations
are about a third of what ensemble spread plus observation error predict, at the hourly and the
daily step alike. At this
level the statistic cannot show whether the hourly filter is consistent.

### Held-out stations

The held-out RMSE uses observations rescaled to the daily model, so it cannot rank daily and hourly
runs. Correlation is unchanged by that rescaling. Correlation of the free run with the held-out
observations, as the difference from daily-stage4 (679, 942; n = 28 and 30 days):

| Run, model read at | 679 | 942 |
|---|---|---|
| hourly-flat, 12:00 UTC | 0.000 | +0.004 |
| hourly-stage4, 12:00 UTC | −0.008 | +0.011 |
| hourly-diurnal, 12:00 UTC | −0.055 | −0.002 |
| hourly-flat, 20:00 UTC | +0.014 | +0.068 |
| hourly-stage4, 20:00 UTC | +0.004 | +0.068 |
| daily-stage4, interpolated to 20:00 UTC | +0.013 | +0.057 |

Read at the same instant as the daily run, the hourly runs correlate no better. Read at 20:00 UTC,
the centre of the observed day, every run gains at 942, and the daily run interpolated in time
between its 12:00 UTC values gains 0.057 of the 0.068. The gain is in where the model is read,
not in the step. With 5-day blocks (six of them) the bootstrap interval for the interpolated
daily run at 942 is 0.031 to 0.108 and leaving out any one block keeps the difference between
0.038 and 0.066; these intervals are rough. The cosine day lowers the correlation at 679 by 0.055
at 12:00 UTC (leaving out one block: −0.080 to −0.007).

### The restart

The free run starts from an analysis, and the December runs draw new forcing noise, so they are
not the reference's December. The analysis run of daily-prism differs from the reference's
December analysis by up to 0.024 in the ensemble mean (679). With `--continue-noise` the noise is
advanced by the 334 daily draws the reference made before the checkpoint, and every member value
at the four reference sites then matches the reference through 30 December to float32 rounding of
the checkpoint (at most 3 × 10⁻⁸ in θ and 1 × 10⁻⁶ m in water-table depth). On 31 December the
reference assimilated an observation the December runs leave out, and the values part by up to
0.0043. The restart path is correct, and the
0.024 is the new noise.

### Run time

With 6 threads, two runs at a time: the daily runs take 45–55 s (free) and 131–135 s (analysis)
for 31 steps; the hourly runs 1,026–1,244 s and 1,302–1,466 s for 744 steps. An hourly month costs
about 20 times a daily month in the free run and 10 times in the analysis run.

## 7. PROJ network grids and bit-for-bit reproduction

`soil_state_inputs` interpolates PRISM to the 90 m cell centres after converting them to
longitude and latitude with pyproj. With PROJ's network grids on, the NAD83 → WGS84 step uses a
grid shift; with them off it is a null transformation. The two put the cell centres about 0.2 m
apart, which changes the interpolated forcing by about 10⁻⁵ relative and the member values at the sites
by up to 1.9 × 10⁻⁶ over the 15-day check. The reference run `cal2025_nosmap` was made with network grids
on, so every run here sets `PROJ_NETWORK=ON`, and `check_step_repro.py` records the setting. Pinning
the transformation in code would remove the dependence on the environment; that is a decision for
the user (it changes every PRISM-forced run by this amount).

## 8. What is not done

- **Task A's drainage law.** A parallel change (task A) replaces the drainage law in
  `water_budget.py`. This work passes the step to the drainage functions and does not edit them.
  The step error of section 5 is mostly drainage, so the hourly runs and the convergence study
  should be repeated once both changes are merged.
- **Saturation-excess runoff.** The term is not consistent across steps (section 5): it compares
  one step's input with a deficit that infiltration does not fill within the step. A form in which
  the deficit fills as rain infiltrates would converge as the step shrinks. That is a change to the
  model, not to the step plumbing, and it should come after task A's.
- **Observation operator.** The model equivalent of a daily-mean observation is still the
  instantaneous state at one step, and R has no term for representing a daily mean by one instant.
  Reading the model at 20:00 UTC instead of 12:00 UTC raises the held-out correlation at Burnt
  Mountain by about 0.06 in the daily and the hourly runs alike (section 6), so a time-averaged
  operator over the observed day (for example an asynchronous EnKF, Sakov et al. 2010) may matter
  more for the filter than the step does. The 20:00 UTC choice also uses up to 12 h of forcing
  from after the start of the observed day.
- **Rescaling.** Observations are mapped to the daily reference run's climatology. The hourly
  model is 0.003–0.010 m³/m³ wetter at the stations, and the paired innovations at Cayuse Pass
  shift by about −0.002. No rescaling was refitted on hourly runs: that needs an hourly run outside
  the scored window.
- **Water table.** No well observation falls in the corridor in December, so the water table is
  not updated in any of these runs; its differences are free-run differences.
- **Forcing noise.** The perturbations scale each member's daily rain by one factor, so every
  member keeps the Stage IV timing and the ensemble has no spread in the timing of rain within a
  day. With 16 members the ensemble-mean factor over a basin and a month is not 1: two noise
  realizations differ by 9% in basin liquid input (section 6).
- **Temperature.** No HRRR or RTMA field is on disk and no large download was started. Both would
  give hourly temperature with fronts in it, which the flat and cosine days lack. The freezing
  level and rain-on-snow are resolved no better than PRISM's 4 km temperature allows. Canopy
  interception is not in the model at any step.
- **Routing.** The model makes basin-mean runoff, interflow and baseflow but does not route them,
  so discharge timing can only be compared as a lag, and hourly correlation does not separate the
  model from a 2-day linear reservoir of the same rain.
- **Gauges.** Regulation and diversions upstream of each gauge were not checked.
- **Statistics.** The intervals on held-out correlation come from six 5-day blocks and are rough.
  The station-timing correlations and the peak timing have no intervals. All differences are for
  one ensemble of 16 members; the second seed (section 6) checks the step differences only.
- **Station timing lag.** In the Stage IV runs the model's soil moisture changes 1–4 h after the
  stations'. The hour labels agree, and the cause was not found.

## 9. How to reproduce

All runs set `PROJ_NETWORK=ON` (section 7) and read the reference run
`data/processed/soil_state_enkf/cal2025_nosmap` and its checkpoint for 2025-11-30. `OUT` is any
output directory; nothing is written under `data/`.

```bash
export PROJ_NETWORK=ON
# the daily path against the reference, bit for bit
python scripts/check_step_repro.py --start 2025-01-01 --end 2025-01-15 --out $OUT/repro
# the step alone (steps of 24 h down to 15 min; --shallow adds the 5-60 mm deficit cells)
python scripts/step_convergence.py --shallow --out $OUT/convergence_1d
python scripts/step_convergence.py --shallow --days 10 --out $OUT/convergence_10d
# December 2025, six runs (hourly: about 40 min each with 6 threads)
python scripts/run_hourly_step.py --step daily --precip prism  --out $OUT/runs/daily-prism
python scripts/run_hourly_step.py --step daily --precip stage4 --out $OUT/runs/daily-stage4
for s in flat stage4-6h stage4 diurnal; do
  python scripts/run_hourly_step.py --step hourly --subdaily $s --out $OUT/runs/hourly-$s
done
# the restart check: continue the reference's noise
python scripts/run_hourly_step.py --step daily --precip prism --continue-noise \
    --out $OUT/runs/daily-prism-continue
# a second seed for the forcing noise (the parameters keep the reference seed), free runs only
python scripts/run_hourly_step.py --step daily --precip stage4 --seed 1 --no-da \
    --out $OUT/runs_seed1/daily-stage4
python scripts/run_hourly_step.py --step hourly --subdaily flat --seed 1 --no-da \
    --out $OUT/runs_seed1/hourly-flat
# observations at the hour (public USGS and NRCS services), and the checks
mkdir -p $OUT/usgs_iv $OUT/snotel_hourly
python -c "from src.data.fetch_usgs_discharge import fetch_discharge_mm_hour as f; \
f(['12082500','12092000','12093500','12094000','12095000','12096500','12102078','12108500'], \
'2025-11-30', '2026-01-02').to_parquet('$OUT/usgs_iv/discharge_hourly_2025-11-30_2026-01-02.parquet')"
python -c "import pandas as pd; from src.data.fetch_snotel import fetch_sms_hourly as f; \
pd.concat([f(s, (2, 4, 8, 20, 32, 40), '2025-11-29 00:00', '2026-01-01 23:00') \
for s in ('1085:WA:SNTL', '679:WA:SNTL', '942:WA:SNTL')]).to_parquet(\
'$OUT/snotel_hourly/sms_hourly_2025-11-29_2026-01-01.parquet')"
python scripts/check_diurnal_temperature.py --out $OUT/diurnal_check
python scripts/compare_hourly_step.py --runs $OUT/runs/* \
    --discharge $OUT/usgs_iv/discharge_hourly_2025-11-30_2026-01-02.parquet \
    --snotel-hourly $OUT/snotel_hourly/sms_hourly_2025-11-29_2026-01-01.parquet \
    --convergence $OUT/convergence_1d/convergence_maxabs.csv --out $OUT/compare
python scripts/compare_hourly_step.py --runs $OUT/runs_seed1/* \
    --discharge $OUT/usgs_iv/discharge_hourly_2025-11-30_2026-01-02.parquet --out $OUT/compare_seed1
```

Hourly discharge is the mean of the 15-minute readings in the hour ending at each label, in mm/h
over the gauge's basin. The two fetch commands were run once for this page; the files they wrote
are the ones the comparison read. Stage IV files must be in `data/raw/stage4`
(`scripts/fetch_stage4_hourly.py`).
