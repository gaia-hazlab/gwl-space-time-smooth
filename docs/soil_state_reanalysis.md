# Soil-water reanalysis, forecasts and near-surface mechanics: methods

*Working document, started 2026-12-03, updated as each piece runs. Written for geophysicists,
hydrologists and atmospheric scientists working on the Mount Rainier to Puget Sound debris-flow
twin. Built with AI assistance (Claude Code); the code it describes is in this repository and every
number below can be traced to a script and a run directory.*

## 1. What the system does

The goal is a daily map of how wet the ground is between the summit of Mount Rainier and Tacoma,
and what that wetness does to the stiffness of the top 30 m. It has three stages:

1. **Nowcast (reanalysis).** A physical water-budget model runs every day on a 90 m grid, driven by
   observed weather. Each day an ensemble Kalman filter pulls the model toward the soil-moisture,
   satellite and well observations that exist that day. The result is a best estimate of root-zone
   soil moisture and water-table depth, with an uncertainty.
2. **Forecast.** From the nowcast on a given day, the same model runs forward with no observations,
   driven by precipitation forecasts from the ACE2 machine-learning atmosphere model, raw at 1° and
   downscaled to about 4 km.
3. **Mechanical properties.** Each day's water state is turned into shear-wave velocity (Vs),
   compressional-wave velocity (Vp) and density over the top 30 m, with rock physics chosen by the
   mapped geology. The summary numbers are Vs30, Vp30 and ρ30.

Test area: the corridor from the summit down the Puyallup, Carbon and White River valleys to
Commencement Bay, EPSG:5070 box x −2,000,000 to −1,925,000 m, y 2,900,000 to 2,985,000 m (75 × 85 km,
about 790,000 cells of 90 m). Test period: 2025, with the December 2025 storms as the main event.

## 2. Grid and inputs

All fields are on one grid: "western-cascades-v0.4", EPSG:5070 (Albers equal area), 90 m cells,
1890 × 1567 for the full domain. Paths are recorded in `data/processed/soil_state_inputs.json`.

| Input | What it gives | Native resolution | Time convention | Code |
|---|---|---|---|---|
| SOLUS100 soils (USDA-NRCS) | wilting point, field capacity, porosity (theta_sat), sand, clay, soil thickness over the 1 m root zone | 100 m | static | `src/data/solus_domain` |
| 3DEP terrain | HAND (height above nearest drainage), slope, TWI | 10 m → 90 m | static | `terrain_domain` |
| PRISM daily | precipitation, mean temperature; PET by Hargreaves–Samani (FAO-56 eq. 52) from Tmax/Tmin | 4 km | 24 h ending 12Z on the date | `src/data/fetch_prism_daily.py` |
| In-situ soil moisture | SNOTEL / SCAN / USCRN volumetric water content at several depths | point | daily | `src/data/fetch_insitu_sm.py`, `fetch_uscrn.py` |
| Wells | depth to water, USGS continuous and field-visit records | point | daily mean | `src/data/download_nwis_domain.py` |
| SMAP L3 Enhanced | surface (top ~5 cm) soil moisture | 9 km EASE grid | daily composite of AM/PM passes | `src/data/fetch_smap.py` |
| WA DNR geology 1:100,000 | map units → four lithology classes | polygons → 90 m | static | `src/data/prepare_dnr_geology.py`, `rasterize_geology.py` |
| ACE2 forecasts (B. Kerns, UW) | precipitation forecasts near Paradise, raw 1° and downscaled ~4 km | point series | 24 h ending 12Z | `scripts/run_ace2_forecast.py` |

PRISM is interpolated bilinearly from its 4 km longitude–latitude grid to each 90 m cell centre,
once per day. Ocean cells in PRISM are filled from the nearest land cell first, so coastal land
near Tacoma is not lost.

In-situ soil moisture is reduced to one number per station per day: the mean of the quality-flagged
sensors at or above 1 m, and only on days with at least two depths. That is a crude match to a 1 m
bucket, and it is the largest representativeness error in the system.

Only three soil-moisture stations fall inside the corridor (SNOTEL 679, 942 and 1085), all at
elevation. Wells and SMAP carry most of the information in the lowlands.

## 3. The physical model

The model is the project's daily water budget (`src/models/water_budget.py`,
`coupled_water_budget`), stepped one day at a time (`water_budget_step`). Per cell it carries
root-zone storage S (mm water in a 1 m column) and a water-table head anomaly h (m); soil moisture
is theta = S / 1000 mm and the water-table depth is wt0 − h. Each day:

- a degree-day snow model (`src/models/forecast.py`, `snow_step`) splits precipitation into rain and
  snow and releases melt;
- rain and melt infiltrate, except where the water table is at the surface (saturated-area runoff)
  or the root zone is full;
- evapotranspiration draws on the root zone at a rate set by PET and how wet the soil is;
- drainage below field capacity goes partly downslope as interflow and partly down as recharge;
- the water table rises with recharge (through the specific yield) and recedes as baseflow, under
  one of two drainage laws (`--drainage`, see "The water table: starting map and drainage law"
  in Section 4);
- where the table is shallow, capillary rise feeds water back into the root zone.

Mass balance closes every step for every flux except capillary rise under the default drainage law,
which adds capillary rise to the root zone without taking it from the table. The linear law takes
it from the table and closes the balance to round-off. The parameters (specific yield, recession
time, anisotropy) were calibrated earlier against wells and stream gauges (issue #98). The starting
water-table depth wt0 comes from `--wt0-zarr` when given; otherwise from the baseline water-table map
in the manifest when it is staged; otherwise from a TOPMODEL estimate around a 5 m mean, with the
topographic wetness index setting valleys shallow and ridges deep. Every run records which one it
used in `summary.json` (`water_table`).

One behaviour matters for everything below. The root zone drains back to field capacity within
about two days after rain. Soil-moisture anomalies therefore have a short memory, while the water
table integrates months of recharge.

## 4. The ensemble Kalman filter (nowcast)

Code: `src/models/soil_state_enkf.py`, driver `scripts/run_soil_state_enkf.py`.

**Ensemble.** 16 to 32 copies of the model ("members") run side by side. Each member gets its own
weather, made by perturbing PRISM every day:

- precipitation multiplied by a lognormal factor with log-standard deviation 0.3 (about ±30%),
  mean-preserving;
- temperature shifted by a normal error with standard deviation 1 °C;
- PET multiplied by a lognormal factor with 15% spread.

The perturbation fields are correlated over 25 km and remember the previous day with a 3-day time
constant. They are drawn on a coarse 25 km grid and interpolated, which is why the spread maps show
blocky structure. The starting water-table depth also gets a 1 m spread.

Each member also gets its own model parameters, drawn once and fixed in time, correlated over about
10 km:

- field capacity shifted by a normal error with standard deviation 0.03 m³/m³;
- drainage time multiplied by a lognormal factor with log-standard deviation 0.5;
- specific yield multiplied by a lognormal factor with log-standard deviation 0.3, kept between 0.02
  and 0.45. The groundwater recession is rescaled with it, so that the starting water table stays an
  equilibrium in every member;
- under `--drainage linear` only, the water-table recession time τ multiplied by a lognormal factor
  with log-standard deviation 0.29 (median-preserving), and each member's initial water-table offset
  kept as its long-term level.

Without the parameter spread, every member drains to the same field capacity within a few days of
rain. The spread then falls to almost nothing: in trial 3 it was 0.0002 m³/m³ at station 1085 against
an error of 0.011. The filter then gives the observations almost no weight. With it, the spread at
the stations in a 46-day test (October to mid-November 2025, 8 members) was 0.02 to 0.035 m³/m³,
larger than the error against the rescaled observations. That may now be too much. The 2025 run
writes every member's value at every site (`site_members.parquet`), so rank histograms can settle
it. All of these values are nominal, not tuned. The parameters are perturbed, not estimated: no
observation updates them.

**Observations and what the model predicts for them.**

| Kind | Model equivalent | Error σ (observation units) | Localization radius |
|---|---|---|---|
| In-situ soil moisture | theta in the station's cell | 0.03 m³/m³ | 15 km |
| SMAP | mean theta over the valid 90 m cells inside the 9 km pixel | 0.04 m³/m³ | 10 km |
| Well depth to water | wt_depth in the well's cell | 0.25 m | 5 km |

The error σ is stated in the observation's own units. The rescaling below multiplies each series'
anomalies by a factor k (model standard deviation over observation standard deviation) and the error
by the same k. The error the filter uses is therefore σ·k, different at each site, and the driver
writes it per site to `summary.json` (`obs_sigma_effective`). Before 3 December 2026 the code already
did this, but the documentation described σ as the error after rescaling.

**Rescaling.** Before the filter sees an observation series, the series is rescaled to the
open-loop model at the same place, so that its mean and standard deviation match the model's.
The open loop is the ensemble run with no observations. This is the standard way to assimilate
soil moisture whose absolute level is not comparable to a model's: the sensor depth, the SMAP 5 cm
layer and the model's 1 m bucket all differ. It also means the filter corrects anomalies (wetter or
drier than usual), never bias. For wells it removes datum and screen-depth problems (#9, #284), at
the cost of not using the absolute depth.

The mean and standard deviation can be fitted on a separate period (`--rescale-start`,
`--rescale-end`). The scores then use only the days outside it. Fitted on the whole window, which is
the default, the rescaling uses future observations, and the open-loop RMSE equals its ubRMSE by
construction. `summary.json` records which was done.

**Update.** Observations are processed one at a time with the serial ensemble square-root filter
(Whitaker & Hamill 2002). Point observations go first, then SMAP. Soil-moisture observations (stations
and SMAP) change only the root-zone storage S in nearby cells. A well changes both S and the water
table h. Soil moisture used to move the water table too, through the ensemble correlation between
theta and h. With 16 members and a starting water-table spread that is one number per member, that
correlation is mostly sampling noise, and the rescaled observations carry no information on the
water-table level. The panel review of 3 December 2026 asked for the change.

This has a known cost, seen in the synthetic test: with per-member field capacities, pulling S above
a member's own field capacity drains into that member's water table. In the twin experiment
(`tests/test_soil_state_enkf.py`) theta error on unobserved cells fell from 0.039 to 0.027 m³/m³,
but water-table error rose from 0.43 to 0.53 m. The water table from this filter is not a result
until it has its own model and wells (section 8).

A test checks the update against the exact Kalman filter: with one observation, localization
effectively off and no spread relaxation, the posterior mean and covariance of every state variable
match the Kalman values to 1e-9, for a station operator and for a block-mean (SMAP-type) operator. The influence tapers to zero at twice the localization radius, using the
Gaspari–Cohn function (Gaspari & Cohn 1999). An observation more than 5 standard deviations from
the ensemble is rejected as a gross error.

After the update, the ensemble spread is relaxed halfway back to its value before the update
("relaxation to prior spread", RTPS, α = 0.5). Without that step the spread would collapse after a
few days and later observations would be ignored. States are clipped to physical bounds afterwards.

**Sensors that never coincide.** The stations, wells and SMAP never sample the same place at the same
time, and the filter never pairs them. Each observation is compared with the model at its own place
and on its own day. The ensemble's covariances spread a correction to nearby cells (and, for wells,
between the water table and soil moisture), and the model carries it forward to later days. Each observation of Pacific calendar day D
is assimilated after PRISM day D: that state (04:00 PST on D) is 8 h from the observation's centre,
against 16 h for PRISM day D + 1. A one-day shift used in trial 3 was wrong; the lag test in
`scripts/check_day_alignment.py` showed it on the 2025 run (see "Checks on the 2025 run" below).
The full explanation is in the twin docs: [`docs/twin/04-assimilation.qmd`](https://github.com/gaia-hazlab/gwl-space-time-smooth/blob/b30dcf2/docs/twin/04-assimilation.qmd) (removed from the site; kept at commit b30dcf2), section "Sensors that never sample the same place at the same
time".

**Scoring.** About 30% of stations and wells are held out and never assimilated. Each held-out
site's score row carries `max_taper`, the largest localization weight any assimilated site of the
same kind puts on it. At zero the analysis cannot differ from the open loop, and the score tests
nothing. In trial 3 that was station 942 (36.6 km from 1085); Paradise had 0.07. On those sites we
compare the open loop and the analysis with the rescaled observations, using:

- ubRMSE, the root-mean-square error after removing each site's mean offset;
- r, the correlation.

Because of the rescaling, these numbers measure how well day-to-day and seasonal anomalies are
tracked, not absolute accuracy.

**Synthetic test** (`tests/test_soil_state_enkf.py`): a model run is taken as the truth and the
filter is fed observations of it. Water-table error on unobserved cells fell from 0.45 m to 0.13 m
in a wet regime. Soil moisture improved only in dry spells (by 16–25%), because in wet weather the
bucket returns to field capacity before the information is needed.

### Checks on the 2025 run

`scripts/check_day_alignment.py <run>` writes `checks.json` with three tests. The numbers below are
for the calendar-2025 corridor run (`cal2025_nosmap`: 2025-01-01 to 2026-06-30, 16 members, no SMAP,
rescaling fitted on January–June 2026, scores on 2025 only).

- **Day alignment.** The test correlates the day-to-day change in each station's observations with
  the change in the open-loop model, with the model shifted −2 to +2 days. The best match is the
  shift the filter should use. All three corridor stations peak at 0: 1085 0.32, 679 0.46,
  942 0.39. With a one-day shift they score 0.27, 0.33 and 0.33.
- **Spread.** For a well-spread ensemble, the RMSE of the ensemble mean is about equal to the
  spread, and the observation falls below every member, or above every member, on about 1/17 of
  days each (16 members). The results by station:
  - Paradise (679), held out: RMSE/spread is 0.93, and the observation is above every member on 8%
    of days.
  - 942, held out: the observation is above every member on 55% of days. That is a level offset,
    not missing spread. The rescaling fitted on January–June 2026 does not hold for 2025 at this
    station.
  - 1085, assimilated: in the open loop the ratio is 1.68.
- **Innovations.** At 1085, E[d²]/(var_y + R) is 0.31; it would be about 1 if the spread and the
  observation error together accounted for the misfit. Spread plus error is therefore about three
  times the misfit, and the spread may now be too large there.

Held-out skill is not measurable in this corridor. Station 942 is beyond the reach of the only
assimilated station (taper weight 0). Paradise gets weight 0.07, and its ubRMSE moved from 0.0237
(open loop) to 0.0241 (analysis).

### The starting water table against corridor wells

The runs start the water table from a terrain rule: TOPMODEL spread of the topographic wetness
index around a 5 m mean, because no baseline map had been built. `scripts/well_baseline_corridor.py`
compares it with depth to water at corridor wells. The wells are USGS field visits from 1980 to
August 2025 (`nwis_dtw_corridor_1980-01-01_2026-06-30_bbox_fv.parquet`, QC passed): 15,957
readings at 4,389 wells inside the grid. 76% of the wells have a single reading, mostly a static
level taken at drilling, with a median first reading in 1989. Readings are more frequent in June to
August than in winter, so they lean toward the seasonal low.

We use the median per well. A static level in a deep or confined well is a potentiometric head,
not the water table, and the files carry no screen depths. We therefore treat wells 30 m deep or
less as water-table wells. This is an assumption, not a classification. 1,917 wells pass it, and
1,877 of them sit on unconsolidated deposits.

At those wells:

| | Median depth | Median error (model − well) | Median absolute error | RMSE | Spearman ρ |
|---|---|---|---|---|---|
| Wells, observed | 7.0 m | | | | |
| Terrain-rule start | 4.3 m | −2.9 m | 3.3 m | 6.65 m | 0.17 |
| 2025 mean of `cal2025_nosmap` | | −2.6 m | 3.3 m | | 0.28 |
| One constant (the well median) | | | | 5.59 m | |

The model table is too shallow, by about 3 m in the median, and a year of filtering does not move
it: the filter assimilates no well in the corridor in 2025. The ranking is weak too. Observed depth
increases with height above the nearest drainage (HAND; ρ = 0.34), from a median of 5.8 m where
HAND < 5 m to 10.8 m where HAND > 100 m. The terrain rule follows HAND more closely (ρ = 0.64) but
spans only 4.0 to 5.2 m over the same classes.

**A baseline map from these wells.** `src.models.baseline_wt_domain` (a random forest on terrain
and soil covariates, block cross-validated on 10 km blocks, blended into a TOPMODEL prior where the
covariates lie far from any well) now takes `--wells`. Trained on the 1,916 shallow wells with
valid covariates, it scores a block-CV RMSE of 5.11 m. A constant scores 5.59 m and the terrain rule
6.65 m. Most of the gain over the terrain rule is the bias; terrain and soil explain little of the
scatter from well to well. HAND is the most important covariate (0.22), then soil thickness (0.15).
The map's median depth is 9.9 m. Its confidence is below 0.25 on 56% of the corridor cells, which
are mostly the Rainier flanks, where there are no wells.

The map is written to `data/processed/baseline_wt_corridor_90m.zarr`. Using it under the old
drainage law would deepen the starting table, and that law's sink is anchored to HAND − wt0, so the
share of cells with no outlet (HAND ≤ wt0) would rise. (The 9.1% and 11.6% quoted here on
2026-12-04 do not match a recount on the corridor's valid cells on 2026-12-07: 12.8% with the
terrain rule and 17.2% with this map; the source of the earlier numbers was not traced.) That sink
is the part of the column model the panel review of 2026-12-03 found wrong
(`docs/reviews/2026-12-03-soil-state-panel/`). The next section adds a flag to start from the map,
a second drainage law, and an ablation of both.

### The water budget against river gauges

`scripts/score_gauge_budget.py` reruns the open loop of `cal2025_nosmap` (same 16 members, seed and
parameter perturbations, corridor box) and keeps every member's fluxes, averaged over each gauge's
NLDI drainage basin. Model streamflow is runoff + interflow + baseflow on the same day, with no
channel routing and no glacier store. Observed flow is USGS daily discharge in mm/day over the
basin, split into baseflow and quickflow by the Lyne–Hollick filter (α = 0.925, three passes). The
gauges are the Puyallup network of the sed2hydro project (`gaia-hazlab/seis-hydro-2-sed`) plus
Newaukum and Clarks creeks. A gauge is scored when at least 90% of its basin is on model cells. The
three White River gauges (79–82%) and Puyallup at Puyallup (just under 90%) are not scored. Scores
are for calendar 2025, ensemble mean.

| Gauge | P | Q obs | Q model | Aug–Sep Q obs | Aug–Sep Q model | Dec Q obs | Dec Q model | r (daily) |
|---|---|---|---|---|---|---|---|---|
| Nisqually nr National | 2206 | 1956 | 1622 | 2.95 | 2.87 | 17.3 | 8.8 | 0.87 |
| Puyallup nr Electron | 2297 | 2144 | 1695 | 4.96 | 2.98 | 16.1 | 8.9 | 0.75 |
| Puyallup nr Orting | 1846 | 1441 | 1465 | 2.48 | 2.78 | 12.7 | 7.4 | 0.82 |
| Carbon nr Fairfax | 2126 | 1827 | 1663 | 2.74 | 2.91 | 17.6 | 9.4 | 0.78 |
| South Prairie Cr | 1515 | 966 | 1298 | 0.32 | 2.57 | 12.7 | 6.7 | 0.91 |
| Puyallup at Alderton | 1673 | 1269 | 1350 | 1.62 | 2.61 | 13.9 | 6.9 | 0.87 |
| Clarks Cr | 953 | 1177 | 623 | 2.87 | 1.42 | 4.7 | 2.3 | 0.74 |
| Newaukum Cr | 1243 | 611 | 742 | 0.39 | 1.52 | 6.9 | 3.7 | 0.92 |

P and annual Q in mm/yr; seasonal and monthly Q as mean mm/day.

What the gauges say:

- **The drainage sink has no recession.** The median daily recession constant Q(t+1)/Q(t) on
  falling days in July–September is 0.92–0.98 at the gauges and 0.99–1.00 in the model. In the
  rain-fed basins the model's late-summer flow is far too high: 2.57 against 0.32 mm/day at South
  Prairie Creek, 1.52 against 0.39 at Newaukum Creek. This is the panel's finding that hill cells
  drain a fixed rate whatever the head, now seen in river data: the reservoir does not run down
  in summer.
- **December flow is about half the observed.** Every gauge, by a factor of 1.8–2.1 in the monthly
  mean. Same-day flow without routing does not explain a monthly deficit. Too little storm rain
  reaches the rivers in the model, whether from the forcing (PRISM, snow partition) or from the
  runoff and interflow split. This is not resolved here.
- **Annual totals** are within −23% to +34%. The model is low in the glacier-fed headwaters
  (Electron −21%, Nisqually −17%), which carry ice melt the model does not have, and high in the
  rain-fed lowland basins (South Prairie +34%, Newaukum +21%), where it also overestimates the
  baseflow index (0.75 and 0.83 against 0.49 and 0.59).
- **Clarks Creek** carries more water than falls on its basin (1177 against 953 mm/yr, baseflow
  index 0.93): it is spring-fed from groundwater beyond its surface basin. A column model cannot
  represent that; a lateral groundwater model can.
- Daily correlation is 0.74–0.92 and KGE 0.20–0.40. The timing of events is right; their size and
  the dry-season recession are not.

These are open-loop numbers: the filter assimilates no discharge.

### The water table: starting map and drainage law (2026-12-07)

Two changes to the water table, each behind a flag, and a 2 × 2 ablation of them on the
`cal2025_nosmap` configuration. Neither is the default (see "Defaults" below).

**Starting from the well map** (`--wt0-zarr`). The filter can start the water table from any map on
its grid. The loader (`scripts/soil_state_inputs.py`, `wt0_from_zarr`) reads the variable named by
`--wt0-var` (default `dtw_m`), requires EPSG:5070 and the same cell centres as the filter grid after
the box subset, and stops otherwise; it does not resample. Values are depth to water below land
surface in metres, positive down, as the map stores them. Cells the map leaves empty take the
TOPMODEL value of the default start, and cells the default start does not carry are dropped, so the
set of valid cells does not depend on the map. On the corridor the train-only map below has no empty
valid cell and no value above ground (minimum 0.62 m, median 9.70 m; the full map: 0.60 m and
9.82 m). `summary.json` records the map, its
well count and the counts of filled and clipped cells under `water_table`.

**Leakage.** The well map was built from every shallow corridor well (1,916 of 1,917), and those
wells are the only ones that can score the water table in the corridor: the 2025 filter
assimilates one well and holds out none. A run started from that map and scored on those wells
would be scored on its training data. `scripts/wt_well_holdout.py` therefore splits the wells by the
10 km blocks the map's own cross-validation uses: each of the 42 blocks is held out with probability
0.3 (seed 0). 720 wells in 10 blocks are held out; the other 1,197 build a second map
(`python -m src.models.baseline_wt_domain --wells wells_train.parquet`; 1,195 wells with valid
covariates, block-CV RMSE 4.87 m). The ablation starts from that train-only map and scores only on
the 720 held-out wells. The train-only map differs from the full map by a median 0.17 m (5th to 95th
percentile −0.75 to +0.83 m). Seven of the ten held-out blocks lie in the Puyallup and White River
lowlands; three hold one to three wells. The held-out set says how the map does in the lowlands, not
on the Rainier flanks.

**The old drainage law** (`drainage="hand_anchored"`, still the default). The water table drains to
the nearest channel at a rate proportional to its height above it, HAND − depth, with a coefficient
set per cell so that the starting table is in equilibrium at a reference recharge of 3 mm/day. Where
HAND − wt0 is tens of metres, the implied time constant is years: the table drains about 3 mm/day
whatever it does. Cells with HAND ≤ wt0 get a coefficient of zero and never drain (12.8% of
corridor cells with the terrain-rule start, 16.1% with the train-only well map). This law also adds
capillary rise to the root zone without taking it from the table, so the column's water balance is
off by the capillary rise. The statement in Section 3 that mass balance closes every step was not
true of capillary rise. In cells with no outlet the head only rises, and in the open loop the table
goes above the land surface (by up to 0.98 m at held-out wells in run (i) below). The filter's
analysis pass caps it at the surface and drops that water without counting it.

**The new drainage law** (`--drainage linear`). The table is a linear reservoir above a drainage
base:

  q = S_y · max(H, 0) / τ,  H = h − h_eq + Δ,  Δ = R_ref · τ / S_y,

where q is the outflow (m of water per day), S_y the specific yield, h the head anomaly (depth =
wt0 − h), h_eq the member's long-term anomaly, R_ref = 3 mm/day and τ the recession time constant.
The base sits Δ below the long-term table, so at recharge R_ref the table stays where it started, and
any departure from it decays as exp(−t/τ). With τ = 28.7 d and S_y = 0.30, Δ = 0.29 m: in a long dry
spell drainage takes the table at most 0.29 m below its long-term level, where the outflow falls to
zero; capillary rise can take it lower. A mean recharge r̄ other than R_ref shifts the mean level by
(r̄ − R_ref)·τ/S_y, 0.096 m per mm/day. Every
cell drains under the same law, valley cells included. Capillary rise is taken out of the table
(`cap_debit`), and water pushed above the land surface leaves as return flow, counted in runoff and
reported as `exfiltration`. HAND is not used.

The step solves the reservoir exactly for recharge spread evenly over the step
(`linear_reservoir_step`): H₁ = H₀·e^(−a) + r·(1 − e^(−a))/a with a = Δt/τ and r the head added by the
step's recharge; below the base there is no outflow, and a table that crosses the base inside the
step drains only for the rest of it. With no recharge the result is H₀·e^(−t/τ) to round-off at any
step length. Tests (`tests/test_water_table_drainage.py`) check that recession at Δt = 1 day and
Δt = 1 hour, the steady state at R_ref, the crossing against a fine explicit integration, and the
balance (storage change = rain and melt − ET − runoff − interflow − baseflow) to 1e-9 mm every step
over 200 days of random forcing at both step lengths.

Why the base is not HAND, as first planned: with the gauge τ, a base at the channel would drain a
cell with HAND − wt0 = 53 m (the corridor median) at 0.30 × 53 / 28.7 = 0.55 m of water per day, and
every hillslope table would fall to within R_ref τ / S_y = 0.29 m of channel level, tens of metres
below the 7–11 m the wells show. And on valley floors the wells sit below the HAND channel level
(median depth 5.8 m where HAND < 5 m), so the channel there is not the table's base either. The
anchored base is the simplest law that drains every cell, recedes at the gauge rate, and keeps the
table near the depth the wells give.

In the ensemble, τ varies by member (lognormal, median-preserving, log-SD 0.29, correlated over
10 km like the other parameters), and each member keeps its initial water-table offset (1 m spread)
as its long-term level h_eq. Without that, every member would relax to the shared wt0 within about
τ and the ensemble would lose the uncertainty of the level. A member drawn above the land surface
starts, and stays anchored, at the surface; otherwise the first step would release the excess as
return flow. The draw of τ comes after the other parameter fields, so switching the law leaves
field capacity, drainage time, specific yield and the initial table of every member unchanged.

**τ from gauge recessions, not wells** (`scripts/gauge_recession_tau.py`). For each gauge, recession
days are runs of at least five days of falling discharge, minus the first two days of each run, on
which the basin had less than 1 mm of PRISM rain on each day from t − 2 to t + 1. Each day gives
τ = −1/ln(Q(t+1)/Q(t)), and each gauge its median. The window is January–June 2026, outside the
calendar-2025 window the gauge score uses. τ is the geometric mean of the two rain-fed gauges, South
Prairie Creek (24.8 d, 49 days) and Newaukum Creek (33.2 d, 43 days): 28.7 d. The member spread is the
standard deviation of ln τ over those two and the five unregulated glacier-fed gauges (14.2 to
26.4 d): 0.29. Clarks Creek is left out: it is spring-fed and its recessions do not follow a
storage–discharge relation (Brutsaert–Nieber exponent b = 10.5; b = 1 for a linear reservoir). The
rain-fed gauges give b = 0.91 (South Prairie) and 1.21 (Newaukum), close to linear. A first version
without the rain screen, which also used Clarks Creek, gave 27.5 d and a spread of 0.95, set almost
entirely by Clarks; it was replaced after the hydrogeology review, before any run used it. For
information only, the same method without the rain screen on July–September 2025, inside the scored
window and not used, gives 19.4 d at South Prairie and 39.8 d at Newaukum.

A linear reservoir needs τ not to grow as flow falls. Binned by flow, the rain-screened recession
days of January–June 2026 show no such trend: South Prairie gives 22.9 d below 1 mm/day (11 days),
18.3 d at 1–2 mm/day (21) and 29.9 d at 2–4 mm/day (17); Newaukum gives 32.5 d at 1–2 mm/day (20) and
33.2 d at 2–4 mm/day (23), and has no recession day below 1 mm/day in the window. The window does
not reach summer low flow, so this says nothing about Newaukum in August.

**The ablation.** Four runs with the configuration of `cal2025_nosmap` (2025-01-01 to 2026-06-30, 16
members, seed 0, in-situ holdout 0.3, no SMAP, rescaling fitted on January–June 2026, corridor box),
changing one thing at a time: (i) the current model; (ii) the train-only well map as starting table;
(iii) the linear drainage law; (iv) both. Each run keeps every member's mean depth over calendar
2025 at the 720 held-out wells (`--score-wells`). One held-out well, 470345122100701, is the well the
filter assimilates; the scorer drops it, leaving 719 wells in 10 blocks. The gauges are scored as
in the section above, by rerunning each run's open loop with its own water-table settings. Run (i)
reproduces the stored `cal2025_nosmap` to within 6.4e-6 in volumetric soil moisture at the stations
and 3.2e-5 in single members; it is not bit-identical, and the cause was not traced.

    python scripts/score_wt_ablation.py --runs i=<runs>/i_current ii=<runs>/ii_wt0 \
        iii=<runs>/iii_drain iv=<runs>/iv_both --wells <split>/wells_heldout.parquet \
        --train-wells <split>/wells_train.parquet --out <ablation> \
        --static-maps terrain=terrain train_map=<split>/baseline_train_90m.zarr \
        user_full_map_in_sample=data/processed/baseline_wt_corridor_90m.zarr

| Run | Wells RMSE (m) | Bias (m) | CRPS (m) | Spread-skill | k_rec error | BFI error | Aug–Sep \|ln ratio\| | Dec \|ln ratio\| | Annual \|ln ratio\| | In-situ ubRMSE, 679 / 942 |
|---|---|---|---|---|---|---|---|---|---|---|
| (i) current | 6.59 | −4.04 | 4.53 | 8.0 | 0.0538 | 0.181 | 0.665 | 0.641 | 0.215 | 0.0241 / 0.0466 |
| (ii) well map | 5.79 | −2.28 | 3.93 | 6.9 | 0.0536 | 0.179 | 0.655 | 0.663 | 0.208 | 0.0239 / 0.0466 |
| (iii) linear law | 6.62 | −4.01 | 4.46 | 7.3 | 0.0225 | 0.066 | 2.326 | 0.273 | 0.357 | 0.0239 / 0.0466 |
| (iv) both | 5.64 | −2.12 | 3.76 | 6.2 | 0.0224 | 0.066 | 2.327 | 0.273 | 0.357 | 0.0239 / 0.0466 |

Wells: analysis pass, error = model − observed depth, so a negative bias is a table too shallow.
CRPS is that of the 16-member ensemble of 2025-mean depths. Spread-skill is RMSE over the RMS
ensemble spread; 1 is a well-spread ensemble. Gauges: open loop, calendar 2025, mean over the eight
scored gauges of the absolute error in the recession constant k_rec (median Q(t+1)/Q(t) on falling
days, July–September) and in the baseflow index (Lyne–Hollick on both the model and the observed
flow), and of |ln(model/observed)| for August–September, December and annual flow. The BFI metric
was set to the Lyne–Hollick form before the gauge results were in, because the linear law moves
return flow from the model's baseflow to its runoff. In-situ: ubRMSE (m³/m³) at the two held-out
stations, Paradise (679) and 942.

Paired differences against (i), negative = better, with 95% intervals from 10,000 bootstrap draws
of the held-out blocks (wells) or of the gauges:

| | ΔRMSE (m) | ΔCRPS (m) | Δbias (m) | wells with smaller error |
|---|---|---|---|---|
| (ii) − (i) | −0.80 [−1.06, −0.53] | −0.60 [−0.82, −0.39] | +1.75 [+1.40, +2.27] | 481 of 719 |
| (iii) − (i) | +0.04 [−0.14, +0.19] | −0.08 [−0.29, +0.11] | +0.03 [−0.26, +0.37] | 376 of 719 |
| (iv) − (i) | −0.95 [−1.19, −0.68] | −0.78 [−1.01, −0.57] | +1.92 [+1.62, +2.33] | 503 of 719 |

At the gauges (mean over the eight gauges of the change in each error, with the number of gauges
where the error falls):

| | k_rec error | BFI error | Aug–Sep \|ln ratio\| | Dec \|ln ratio\| | Annual \|ln ratio\| | −KGE |
|---|---|---|---|---|---|---|
| (ii) − (i) | −0.0001 [−0.0002, −0.0001], 7/8 | −0.002 [−0.007, +0.004], 7/8 | −0.011 [−0.071, +0.051], 5/8 | +0.022 [+0.004, +0.047], 1/8 | −0.007 [−0.052, +0.038], 4/8 | −0.002 [−0.007, +0.002], 5/8 |
| (iii) − (i) | −0.0313 [−0.0413, −0.0185], 7/8 | −0.115 [−0.207, +0.016], 7/8 | +1.661 [+0.914, +2.441], 1/8 | −0.368 [−0.500, −0.257], 8/8 | +0.142 [+0.006, +0.256], 2/8 | −0.101 [−0.226, +0.013], 6/8 |
| (iv) − (i) | −0.0314 [−0.0414, −0.0185], 7/8 | −0.115 [−0.206, +0.017], 7/8 | +1.662 [+0.879, +2.437], 1/8 | −0.369 [−0.498, −0.256], 8/8 | +0.142 [−0.001, +0.256], 2/8 | −0.101 [−0.228, +0.013], 6/8 |

Per gauge, observed and model for (i) and (iv) (`scores.csv` of each run; flow in mm/day):

| Gauge | Aug–Sep obs | (i) | (iv) | Dec obs | (i) | (iv) | k_rec obs | (i) | (iv) | KGE (i) | KGE (iv) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Nisqually nr National | 2.95 | 2.87 | 0.41 | 17.3 | 8.8 | 12.0 | 0.916 | 0.992 | 0.943 | 0.40 | 0.49 |
| Puyallup nr Electron | 4.97 | 2.98 | 0.51 | 16.1 | 8.9 | 11.2 | 0.931 | 0.992 | 0.952 | 0.34 | 0.34 |
| Puyallup nr Orting | 2.48 | 2.78 | 0.30 | 12.7 | 7.4 | 9.8 | 0.917 | 0.996 | 0.954 | 0.36 | 0.43 |
| Carbon nr Fairfax | 2.74 | 2.91 | 0.37 | 17.6 | 9.4 | 11.3 | 0.945 | 0.995 | 0.954 | 0.33 | 0.33 |
| South Prairie Cr | 0.32 | 2.57 | 0.063 | 12.7 | 6.7 | 9.2 | 0.949 | 1.000 | 0.974 | 0.27 | 0.56 |
| Puyallup at Alderton | 1.62 | 2.61 | 0.20 | 13.9 | 6.9 | 9.2 | 0.917 | 0.997 | 0.958 | 0.31 | 0.41 |
| Clarks Cr | 2.87 | 1.42 | 0.032 | 4.69 | 2.33 | 4.70 | 0.989 | 0.999 | 0.974 | 0.20 | 0.02 |
| Newaukum Cr | 0.39 | 1.52 | 0.053 | 6.94 | 3.66 | 6.99 | 0.976 | 0.999 | 0.972 | 0.30 | 0.72 |

The starting maps alone, with no model, at the same 719 wells:

| Starting depth | RMSE | Bias | Wells in cells with HAND ≤ wt0 |
|---|---|---|---|
| Terrain rule (runs i, iii) | 6.91 m | −4.47 m | 47% |
| Train-only well map (runs ii, iv) | 5.83 m | −2.57 m | 55% |
| One constant, 6.86 m (median of the map-building wells) | 5.71 m | −1.56 m | |
| Full well map, built with these wells (in-sample, not a score) | 2.81 m | −0.19 m | 66% |

What the wells say:

- **The gain at the wells is the starting map's.** (ii) and (iv) improve RMSE by 0.80 and 0.95 m, and
  most of it is bias: the table moves 1.75 to 1.92 m deeper. (iv) lowers the mean absolute error in
  9 of the 10 blocks (sign test p = 0.021); the block that gets worse (20 wells) gets worse by
  0.16 m. Dropping one block at a time leaves ΔRMSE of (iv) between −1.03 and −0.86 m, and the
  jackknife interval with 9 degrees of freedom, −1.27 to −0.62 m, is wider than the bootstrap one
  but excludes zero too. The drainage law
  alone, (iii), is indistinguishable from (i) at the wells: ΔRMSE +0.04 m, interval −0.14 to +0.19.
- **Neither run beats a constant by much.** (iv) scores RMSE 5.64 m; one constant depth everywhere
  scores 5.71 m, and the train-only map alone 5.83 m. Out of sample, the well map does not rank the
  held-out wells better than a constant does; its value here is that it is deeper. The full map's
  2.81 m at the same wells is what scoring a map on its own training wells looks like.
- **The table is still too shallow.** Bias −2.12 m in (iv); the model median depth at the wells is
  5.94 m against an observed 7.62 m. The observed depths are mostly single static levels taken at
  drilling, decades ago, and lean toward the seasonal low (see above), so part of the bias is in the
  observations' support, not the model. How much is not known.
- **The ensemble spread is far too small for these errors.** Spread-skill is 8.0 in (i) and 6.2 in
  (iv): the members differ by 0.82 to 0.91 m (RMS) while the error is 5.6 to 6.6 m. Some of that error
  is a point reading against a 90 m cell mean and a 1989 reading against a 2025 model, which no
  water-table spread should cover. The rest says the 1 m spread of the starting table is too small.
- **Seasonal swing.** The 2025 drop from the annual mean to August–September at the held-out wells
  is 0.06 m in the median under the old law (10th to 90th percentile −0.06 to 0.56 m) and 0.125 m
  under the linear law (0.10 to 0.15 m), where it cannot exceed Δ = 0.29 m by construction. The wells
  carry no seasonal signal to score this against.

In-situ, the no-harm check: ubRMSE at Paradise is 0.0241 in (i) and 0.0239 in (ii), (iii) and (iv);
at 942 it is 0.0466 in all four. At Paradise the model soil moisture of (i) and (iii) is identical
until 2026-02-04 and differs after it; the observation rescaling is fitted on January–June 2026, so
the 2025 score moves too.

A side finding on the old law. In (i), the analysis and the open loop disagree at 130 of the
held-out wells, by up to 0.98 m in a member's 2025 mean (median 0.014 m), although all 130 lie 57 to
82 km from the only assimilated station, whose update reaches 30 km. All 130 sit in cells with
HAND ≤ wt0. Those cells have no outlet under the old law, and in the open loop their table rises
above the land surface, by up to 0.98 m. The analysis pass caps the table at the surface over the
whole grid (`_clip`) on every day it assimilates an observation, and drops the capped water without
counting it; the open loop never caps. The debugging review reproduced this on a synthetic grid:
removing the cap removes the difference, turning off the inflation does not. It changes the
RMSE of (i) at the wells by 0.001 m. Under the linear law water above ground leaves as return flow
inside the step, and the analysis and the open loop agree at every well to 6e-15 m.

What the gauges say:

- **The map moves the wells; the law moves the gauges.** (ii) changes no mean gauge error by more
  than 0.03. Its one interval that excludes zero is December flow, slightly worse (+0.022) at 7 of 8
  gauges. (iii) and (iv) agree at every gauge to the precision of `scores.csv`: under the linear
  law the outflow depends on the table's height above its own base, not on its depth.
- **The linear law gets the wet season and the shape of the recession closer.** December flow goes
  from about half the observed to 0.64–1.01 of it, at all eight gauges (Newaukum 6.99 against
  6.94 mm/day). The July–September recession constant moves from 0.992–1.000 to 0.943–0.974, against
  0.916–0.989 observed. KGE rises at South Prairie (0.27 to 0.56) and Newaukum (0.30 to 0.72) and
  falls at Clarks (0.20 to 0.02).
- **It empties the store by late summer.** August–September flow goes from too high to far too low:
  0.063 against 0.32 mm/day at South Prairie, 0.053 against 0.39 at Newaukum, and 0.30–0.51 against
  2.5–5.0 at the glacier-fed gauges, where the missing ice melt adds to the deficit. Monthly means
  show where it happens. At the rain-fed gauges the model follows the observed flow through May
  (South Prairie 1.40 against 1.37 mm/day) and then falls by a factor of five from July to September,
  while the observed flow falls by about a third (0.41 to 0.28 mm/day at South Prairie, 0.48 to 0.36
  at Newaukum). The late-summer baseflow drains on a time scale of months; the τ of 28.7 d, from the
  daily ratios of falling days, describes the faster recessions of the wet season. One linear
  reservoir with one τ does not produce both. This is the hydrogeology review's warning that a
  gauge τ is biased short for groundwater, now seen in the scored window. A second, slow store, or a
  τ that grows as storage falls, would have to be fitted outside 2025; neither was tried.
- **Annual flow falls at every gauge** under the linear law, by 77 to 411 mm/yr. It moves closer to
  the observed at South Prairie (+34% to −6%) and Newaukum (+21% to +9%) and further away elsewhere.
  The old law's totals are not a fair reference: in 2025 its basin baseflow exceeds basin recharge
  by 108 to 345 mm at seven of the eight gauges. The fixed hillslope sink drains about R_ref whatever
  the recharge, and the table pays for it. Under the linear law recharge exceeds baseflow by 42 to
  95 mm, so the table ends the year higher than it started.
- Capillary debit and return flow are small at basin scale. Capillary rise, in the basin means, is
  0.01–1.4 mm/yr in (iii) and 0.14–3.3 in (iv), against 0.5–7.8 in (i) and 0.7–9.9 in (ii); return
  flow is at most 0.01 mm/yr.

**What n allows.** The well intervals come from resampling the 10 held-out blocks, three of which
hold one to three wells, so they rest on seven lowland blocks, and a percentile bootstrap over ten
clusters runs narrow (hence the jackknife above); resampling single wells instead gives
intervals about half as wide (`ablation.json`, `*_ci_well`) and overstates the evidence, because
wells in one block share their errors. The gauge intervals come from resampling eight gauges, but
four of them (Electron, Orting, Carbon, South Prairie) drain into a fifth (Alderton): there are about
four independent basins (Puyallup above Alderton, Nisqually, Clarks, Newaukum). With that n the
bootstrap can confirm a change of the same sign at nearly every gauge and nothing finer. It cannot
separate rain-fed from glacier-fed behaviour (two rain-fed gauges), it cannot say whether a change
at one gauge is real, and its intervals are too narrow because the nested gauges are counted as
independent. And τ was fitted on the recessions of South Prairie and Newaukum, in January–June 2026,
so the recession score at those two gauges in 2025 is a test of the same rivers in another season,
not of new rivers.

**Defaults.** The rule set for this task was to make (iv) the default only if it is no worse than
(i) on the held-out wells and on the gauges, within the intervals, and better on at least one. (iv)
is better at the wells and worse at the gauges: August–September flow at 7 of 8 gauges, with an
interval of +0.88 to +2.44 in the mean |ln ratio|. The defaults therefore stay as they were, the
terrain-rule start and `hand_anchored`, and both changes stay behind `--wt0-zarr` and
`--drainage linear`. A separate reason holds the linear law back: `run_ace2_forecast.py` cannot
restart a run made with it, because the checkpoints carry neither h_eq nor τ. The rule covered (iv)
only. Starting from the well map under the old law, (ii), improves the wells and moves the gauges by
little; whether to make that the default is the user's call, not this ablation's.

**What the ablation does not establish.**

- That the water table is right. The linear law ties the long-term level of every cell to the
  starting map: after about τ = 29 days, a member's table sits at the map's depth plus its own
  offset, shifted by (r̄ − R_ref)·τ/S_y for a mean recharge r̄, with a seasonal swing around it. The level is the map's, and the map has
  no skill over a constant at held-out wells. The filter cannot move the level either: an analysis
  increment to the head decays in about τ, because h_eq is a parameter, not part of the state.
  Assimilating wells would need h_eq in the state.
- That S_y = 0.30 is right. It was calibrated with the old law. Under the linear law the seasonal
  swing scales as R_ref·τ/S_y; with a smaller specific yield the swing is larger. Nothing here tests
  the amplitude: each held-out well is scored on one median depth.
- How valley cells drain. The linear law drains every cell the same way, toward a base 0.29 m below
  its own long-term level. On valley floors the real outlet is the channel, and the wells there sit
  below the HAND channel level; neither law represents that.
- What the hillslope table is. On cells with HAND > 20 m the starting depth is 4.4 to 6.5 m (5th to
  95th percentile) with the terrain rule and 6.5 to 16.6 m with the train-only map, and the base sits
  0.29 m below it whatever the HAND. Such a reservoir is shallow groundwater storage over till, or
  perched water. Over
  fractured volcanic rock the regional table can lie tens of metres down and drain on a spring's
  time scale (hydrogeology review). The wells cannot settle it: the 30 m depth cut truncates the
  deep tables, and few wells sit where HAND > 100 m.
- Anything about the glacier-fed gauges. The model has no ice melt, so their dry-season flow is not a
  water-table signal.
- Whether the filter's water table improves with data. No well is assimilated in these runs; every
  well difference above is a difference between open loops with different starting tables.
- That pore pressure or Vs at 0.5–3 m improve. The in-situ stations measure soil moisture in the
  root zone, and they did not change.

## 5. From water to mechanical properties

Code: `src/models/near_surface_mechanics.py`, driver `scripts/run_near_surface_mechanics.py`.

### 5.1 Geology

The WA DNR 1:100,000 surface geology was downloaded on 2026-12-03 and joined to its unit
descriptions. Each map unit was assigned to one of four classes. The crosswalk is in
`data/processed/lithology_crosswalk.json` and has not yet been reviewed by a geologist:

| Class | Includes | Excludes (and why) |
|---|---|---|
| 0 unconsolidated | glacial drift, Vashon outwash and till, alluvium, landslide deposits, lahars (Osceola, Electron), pyroclastic deposits | |
| 1 fractured bedrock | Western Cascades volcanics (Ohanapecosh, Fifes Peak, Stevens Ridge), Miocene plutons (Tatoosh, Carbon River), Puget Group and older sedimentary rocks, metamorphic rocks | |
| 2 young volcanic | Mount Rainier andesite lavas, other Quaternary and Pliocene lava flows | Rainier plugs and dikes go to class 1 |
| 3 Columbia River Basalt | Grande Ronde, Wanapum | Ellensburg Formation goes to class 1 |

Water and glacier ice are left without a class. The DNR legend-text field mislabels most Vashon
outwash polygons as Mesozoic metavolcanic rock. The crosswalk ignores that field and uses the unit
code instead.

### 5.2 The 30 m column

Each 90 m cell is a stack of layers from the surface to 30 m, 0.5 m thick down to 5 m and 1 m
thick below (35 layers; 0.5 m everywhere gives the same Vs30 to within 1 m/s):

- a **soil layer** down to the SOLUS soil thickness (clipped to 0.3–3 m), with SOLUS porosity and a
  van Genuchten water-retention curve from sand and clay content;
- below it, the **substrate** of the cell's lithology class.

Water content down the column:

- top 1 m: the filter's root-zone theta (capped at porosity);
- from 1 m to the water table: the retention curve at capillary equilibrium, suction
  ψ = ρ_w g (wt − z);
- below the water table: saturated.

Then, per layer:

- **Density**: ρ = ρ_grain (1 − φ) + ρ_w θ.
- **Effective stress**: overburden σ_v is the weight of everything above. Below the water table the
  pore pressure is hydrostatic, u = ρ_w g (z − wt). Above it the pore water is in suction, and it
  adds a suction stress S_e ψ to the effective stress (Bishop's χ = S_e, as in Lu & Likos 2006). The
  mean effective stress is p′ = σ′_v (1 + 2K₀)/3 with K₀ = 0.5.
- **Shear modulus**: G = G_ref (p′ / 100 kPa)^n. The exponent n is 1/3 for soil (Hertz–Mindlin, the
  value already used in `dvv_coupling.py`), 0.5 for sediment (Hardin's empirical law), and 0.05–0.15
  for fractured and volcanic rock, whose stiffness depends little on stress.
- **Vs** = √(G/ρ). Water carries no shear, so wetting lowers Vs in two ways: it adds mass, and it
  removes suction or adds pore pressure, which lowers p′.
- **Vp**: the dry frame's bulk modulus follows from G and a dry Poisson ratio. Gassmann's equation
  (1951) adds the stiffness of the pore fluid. The fluid modulus mixes water and air by Brie's law
  (Brie et al. 1995, exponent 3), so Vp rises steeply only as saturation approaches 1. That rise is
  why the water table shows strongly in Vp.

Averages over the column follow the definitions used for site classification:

- Vs30 = 30 m / Σ(h_i / Vs_i), the travel-time average used for NEHRP site classes;
- Vp30, defined the same way;
- ρ30, the thickness-weighted mean.

### 5.3 Parameters (nominal, provisional)

| Material | Porosity | Grain density (kg/m³) | G_ref at 100 kPa (MPa) | n | Dry Poisson | Mineral K (GPa) |
|---|---|---|---|---|---|---|
| soil | SOLUS | 2650 | 75 | 1/3 | 0.20 | 37 |
| unconsolidated | 0.30 | 2650 | 150 | 0.50 | 0.20 | 37 |
| fractured bedrock | 0.05 | 2700 | 1200 | 0.10 | 0.25 | 50 |
| young volcanic | 0.12 | 2800 | 600 | 0.15 | 0.27 | 60 |
| Columbia River Basalt | 0.08 | 2900 | 3000 | 0.05 | 0.25 | 70 |

These are textbook-range values, not fitted to boreholes or measured dv/v in this area (#338, #342).

### 5.4 Anchoring to a static Vs30 map

G_ref is the least known number. So each cell's stiffness is scaled by one factor so that, at the
reference state, its Vs30 equals a static Vs30 map. The reference state is the run-mean soil
moisture and water table. The static map is the Wald & Allen (2007) slope proxy (active-tectonic
table), or the Soil Velocity Model of Grant, Wirth & Stone (2025) once it is staged.

The static map sets the level and the physics sets the change. The reported change, dVs30 in
percent, therefore barely depends on G_ref. It depends on the stress exponent, the porosity, the
retention curve and K₀.

Single-column checks (`tests/test_near_surface_mechanics.py`) give these orders of magnitude.
Raising the water table from 40 m to 1 m with a wet root zone lowers Vs30 by about 19% in
unconsolidated sediment (310 → 252 m/s), 7% in fractured bedrock and 8% in basalt. Vp30 in the
sediment goes from about 540 to 1780 m/s.

**Spread.** The ensemble spread of Vs30 is estimated by perturbing theta and the water table
separately by their ensemble spreads and adding the two effects in quadrature. This ignores the
correlation between the two in the ensemble.

### 5.5 What the mechanics do not include

- Weathering gradients inside rock.
- Cementation.
- Hysteresis in the retention curve.
- Frequency dependence beyond the Brie exponent.
- The real soil-moisture profile below 1 m; the column assumes capillary equilibrium there.
- Wildfire, freezing and frozen ground.

## 6. Forecasts with ACE2 precipitation

Code: `scripts/run_ace2_forecast.py`.

**Data.** Brandon Kerns (UW Atmospheric Sciences) ran ACE2 forecasts initialized through 2025 and
downscaled the precipitation to the ~4 km Stage IV grid with a U-Net (v4.3). The subsets used here
are public zarr stores (`https://s3.kopah.uw.edu/gaia/bkerns/public/ace2/paradise/`):

- **raw**: one 1° cell centred at 46.37°N, 121.50°W, 6-hourly mean rates in mm/h. We sum the four
  6-hour values ending 18Z, 00Z, 06Z and 12Z into 24-hour totals ending 12Z. This reproduces the
  daily values in Kerns's processed series.
- **downscaled**: daily 24-hour totals ending 12Z, averaged over the 3 × 2 Stage IV cells around
  Paradise and weighted by their overlap with the area of interest. Forecasts were initialized every
  10 days from January 1 to November 27, 2025, then daily to December 7, each 29 days long.

Over 2025 the downscaled series averages about twice the raw one at Paradise (8.4 vs 4.1 mm/day at
1–10 day leads), and its storm days are much heavier.

**Spatial assumption.** Both products are a single series at Paradise. To force the 90 m grid, the
series is spread by the PRISM pattern:

P(x, t) = P_ACE2(t) × P̄(x) / P̄(Paradise box),

where P̄ is each cell's mean PRISM precipitation over the run. The forecast sets the amount and the
PRISM climatology sets where it falls (wetter on the mountain, drier toward Tacoma). A third
"forecast", **prism**, uses PRISM's own Paradise-box series in the same way. It is the control that
separates the error of this assumption from the error of the forecast itself.

**Other forcing.** Temperature and PET on forecast days are the PRISM observations. The experiment
therefore isolates the effect of the precipitation forecast; it is not a full weather forecast.
Snow versus rain follows the observed temperature.

**Timing.** ACE2 starts at 00Z on date D. The forecast starts from the filter's analysis at the end
of PRISM day D (12Z on D), so the start state has seen 12 hours of observed weather after the
forecast was issued. Forecast day 1 is the 24 hours ending 12Z on D + 1.

**Reference.** The forecasts are compared with the reanalysis on the same days. Following Kerns's
suggestion, the 11–20 and 20–29 day lead bands can be read as an ensemble of possible outcomes for
a given week.

## 7. How to reproduce a run

```bash
# nowcast: Rainier-Tacoma corridor, saving the ensemble on ACE2 start dates
pixi run python scripts/run_soil_state_enkf.py --out <run_dir> --start 2025-09-01 --end 2026-01-10 \
    --members 16 --bbox -2000000 2900000 -1925000 2985000 \
    --checkpoint-dates 2025-09-08 2025-09-18 ... 2025-12-07
pixi run python scripts/plot_soil_state_enkf.py <run_dir>            # GIFs and dashboard tables
pixi run python scripts/run_near_surface_mechanics.py <run_dir>      # Vs30, Vp30, rho30
pixi run python scripts/run_ace2_forecast.py <run_dir>               # ACE2-driven forecasts

# the water-table ablation of 2026-12-07 (Section 4); <out> is any scratch directory
pixi run python scripts/wt_well_holdout.py --out <out>/wells_split
pixi run python -m src.models.baseline_wt_domain --wells <out>/wells_split/wells_train.parquet \
    --out <out>/wells_split/baseline_train_90m.zarr
pixi run python scripts/gauge_recession_tau.py --out <out>/tau.json \
    --precip data/processed/soil_state_enkf/cal2025_nosmap/gauge_budget/basin_fluxes_mean.parquet
C="--start 2025-01-01 --end 2026-06-30 --members 16 --seed 0 --holdout 0.3 --no-smap --no-state-zarr \
   --bbox -2000000 2900000 -1925000 2985000 --rescale-start 2026-01-01 --rescale-end 2026-06-30 \
   --score-wells <out>/wells_split/wells_heldout.parquet"
pixi run python scripts/run_soil_state_enkf.py --out <out>/i_current $C
pixi run python scripts/run_soil_state_enkf.py --out <out>/ii_wt0 $C --wt0-zarr <out>/wells_split/baseline_train_90m.zarr
pixi run python scripts/run_soil_state_enkf.py --out <out>/iii_drain $C --drainage linear
pixi run python scripts/run_soil_state_enkf.py --out <out>/iv_both $C --drainage linear --wt0-zarr <out>/wells_split/baseline_train_90m.zarr
for r in i_current ii_wt0 iii_drain iv_both; do pixi run python scripts/score_gauge_budget.py --run <out>/$r; done
pixi run python scripts/score_wt_ablation.py --runs i=<out>/i_current ii=<out>/ii_wt0 iii=<out>/iii_drain \
    iv=<out>/iv_both --wells <out>/wells_split/wells_heldout.parquet --out <out>/ablation
```

Each run directory holds `summary.json`, which records the window, area, ensemble size, filter
settings, observation errors, the inputs used and the held-out scores.

## 8. Known limitations

- Three soil-moisture stations in the corridor, all at high elevation.
- SMAP senses the top ~5 cm; the state is a 1 m bucket. Rescaling handles the level, not the
  difference in dynamics.
- Observation-error values, perturbation sizes and localization radii are nominal.
- No model parameters are estimated by the filter.
- The ACE2 forcing is one point series spread by a climatological pattern. Storm-scale structure
  (rain shadow, freezing level, orographic banding within an event) is not represented.
- The mechanical parameters and the lithology crosswalk are provisional and unreviewed.
- The water table is not a result. Under the default law it starts from a terrain rule that is
  about 3 m too shallow at corridor wells, hill cells drain a fixed rate whatever the head, and
  cells with HAND ≤ wt0 (12.8% of the corridor's valid cells) have no outlet. Under
  `--drainage linear` every cell drains and the table recedes at a gauge rate, but its long-term
  level is the starting map: the law holds the table within about (R − R_ref)·τ/S_y of it, and a
  well increment decays back in about τ (Section 4, "The water table: starting map and drainage
  law"). With τ = 28.7 d it also empties the store by late summer: August–September flow at the
  gauges falls to a fifth or less of the observed. Out of sample, the well map does no better than
  a constant (same section). Under the default law, basin baseflow exceeded basin recharge by
  108–345 mm in 2025 at seven of eight gauges.

## References

- Brie, A., et al. (1995). Shear sonic interpretation in gas-bearing sands. SPE 30595.
- Gaspari, G., & Cohn, S. E. (1999). Construction of correlation functions in two and three
  dimensions. *QJRMS*, 125, 723–757.
- Gassmann, F. (1951). Über die Elastizität poröser Medien. *Vierteljahrsschrift der
  Naturforschenden Gesellschaft in Zürich*, 96, 1–23.
- Grant, A., Wirth, E., & Stone, I. (2025). Soil Velocity Model for the Pacific Northwest.
  *Seismica*, doi:10.26443/seismica.v4i2.1672.
- Lu, N., & Likos, W. J. (2006). Suction stress characteristic curve for unsaturated soil. *J.
  Geotech. Geoenviron. Eng.*, 132(2), 131–142.
- Wald, D. J., & Allen, T. I. (2007). Topographic slope as a proxy for seismic site conditions and
  amplification. *BSSA*, 97(5), 1379–1395.
- Whitaker, J. S., & Hamill, T. M. (2002). Ensemble data assimilation without perturbed
  observations. *MWR*, 130, 1913–1924.
- Whitaker, J. S., & Hamill, T. M. (2012). Evaluating methods to account for system errors in
  ensemble data assimilation. *MWR*, 140, 3078–3089.
