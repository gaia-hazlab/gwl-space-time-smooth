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
are mostly the Rainier flanks, where there are no wells. The 5.11 m is the forest alone. Out of
sample, the map as written (forest blended with the TOPMODEL prior by confidence) does worse: a
leave-one-block-out check over all 42 blocks gives 5.55 m, against 5.62 m for the median and 5.50 m
for the mean of the other blocks' wells; neither difference is distinguishable from zero (see "The
water table: starting map and drainage law").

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
  runoff and interflow split. This is not resolved here. The linear drainage law of the next
  section raises December flow to the observed at Newaukum and to 0.64–0.77 of it at the six
  Puyallup and Nisqually gauges. That is consistent with the default law holding part of the storm
  recharge in storage, and with the forcing or the snow partition accounting for the rest at the
  mountain gauges; it is one month of one year.
- **Annual totals** are within −23% to +34%. The model is low in the glacier-fed headwaters
  (Electron −21%, Nisqually −17%), which carry ice melt the model does not have, and high in the
  rain-fed lowland basins (South Prairie +34%, Newaukum +21%), where it also overestimates the
  baseflow index (0.75 and 0.83 against 0.49 and 0.59). These totals are paid for in part from
  storage: in 2025 basin baseflow exceeded basin recharge by 107.5 to 345.4 mm at seven of the eight
  gauges (next section).
- **Clarks Creek** carries more water than falls on its basin (1177 against 953 mm/yr, baseflow
  index 0.93): it is spring-fed from groundwater beyond its surface basin. A column model cannot
  represent that; a lateral groundwater model can.
- Daily correlation is 0.74–0.92 and KGE 0.20–0.40. The timing of events is right; their size and
  the dry-season recession are not.

These are open-loop numbers: the filter assimilates no discharge.

### The water table: starting map and drainage law (2026-12-07)

Two changes to the water table, each behind a flag, and a 2 × 2 ablation of them on the
`cal2025_nosmap` configuration. Neither is the default (see "Defaults" below). Calendar 2025 is a
development year for this work, not a test year: the 2025 gauge diagnostics of the previous section
motivated the new law and its metrics, and observed 2025 recessions were looked at before τ was
fixed (see "τ from gauge recessions").

**Starting from the well map** (`--wt0-zarr`). The filter can start the water table from any map on
its grid. The loader (`scripts/soil_state_inputs.py`, `wt0_from_zarr`) reads the variable named by
`--wt0-var` (default `dtw_m`), requires EPSG:5070 and the same cell centres as the filter grid after
the box subset, and stops otherwise; it does not resample. Values are depth to water below land
surface in metres, positive down, as the map stores them. Cells the map leaves empty take the
TOPMODEL value of the default start, and cells the default start does not carry are dropped, so the
set of valid cells does not depend on the map. On the corridor the train-only map below has no empty
valid cell and no value above ground (minimum 0.62 m, median 9.70 m; the full map: 0.60 m and
9.82 m). `summary.json` records the map, its well count and the counts of filled and clipped cells
under `water_table`.

**Leakage.** The well map was built from every shallow corridor well (1,916 of 1,917), and those
wells are the only ones that can score the water table in the corridor: the 2025 filter
assimilates one well and holds out none. A run started from that map and scored on those wells
would be scored on its training data. `scripts/wt_well_holdout.py` therefore splits the wells by the
10 km blocks the map's own cross-validation uses: each of the 42 blocks is held out with probability
0.3 (seed 0). 720 wells in 10 blocks are held out; the other 1,197 build a second map
(`python -m src.models.baseline_wt_domain --wells wells_train.parquet`; 1,195 wells with valid
covariates, block-CV RMSE 4.87 m). The ablation starts from that train-only map and scores only on
the held-out wells. Over the valid cells, the train-only map minus the full map has a median of
−0.19 m (5th to 95th percentile −1.26 to +0.81 m). The held-out blocks hold 138, 148, 95, 146, 118,
33, 20, 17, 3 and 1 scored wells. They are not ten independent clusters: they form four clumps of
touching blocks, and five touching blocks hold 645 of the 719 scored wells (audit review, from the
block ids). Most lie in the Puyallup and White River lowlands, so the held-out set says how the map
does there, not on the Rainier flanks. Held-out wells also sit close to map-building wells across
block edges: the nearest is a median 2.6 km away, within 1 km for 185 wells and within 500 m for
106.

**The old drainage law** (`drainage="hand_anchored"`, still the default). The water table drains to
the nearest channel at a rate proportional to its height above it, HAND − depth, with a coefficient
set per cell so that the starting table is in equilibrium at a reference recharge of 3 mm/day. Where
HAND − wt0 is tens of metres, the implied time constant is years: the table drains about 3 mm/day
whatever it does. Cells with HAND ≤ wt0 get a coefficient of zero and never drain (12.8% of
corridor cells with the terrain-rule start, 16.1% with the train-only well map). This law also adds
capillary rise to the root zone without taking it from the table, so the column's water balance is
off by the capillary rise. The statement in Section 3 that mass balance closes every step was not
true of capillary rise. In cells with no outlet the head only rises. In the open loop of run (i)
below, 71 of the 11,520 member-well pairs (720 wells × 16 members) have a 2025-mean table above the
land surface, by up to 0.98 m. 29 of them were drawn above the surface at the start (the old law does
not cap the initial draw); the other 42 started 0.01 to 0.79 m below it and rose. The filter's
analysis pass caps the table at the surface and drops that water without counting it.

**The new drainage law** (`--drainage linear`). The table is a linear reservoir above a drainage
base:

  q = S_y · max(H, 0) / τ,  H = h − h_eq + Δ,  Δ = R_ref · τ / S_y,

where q is the outflow (m of water per day), S_y the specific yield, h the head anomaly (depth =
wt0 − h), h_eq the member's long-term anomaly, R_ref = 3 mm/day and τ the recession time constant.
The base sits Δ below the long-term table, so at recharge R_ref the table stays where it started, and
any departure from it decays as exp(−t/τ). With τ = 28.7 d and S_y = 0.30, Δ = 0.29 m for the median
member; Δ varies by member with τ and S_y, both perturbed. In a long dry spell drainage takes the table at most Δ below its
long-term level, where the outflow falls to zero; capillary rise can take it lower. A mean recharge
r̄ other than R_ref shifts the mean level by (r̄ − R_ref)·τ/S_y, 0.096 m per mm/day. R_ref keeps the
value calibrated to the baseflow index under the old law; here it sets only Δ, and S_y = 0.30 is kept
from the same calibration [both provisional, chosen by the agent]. Every cell drains under the same
law, valley cells included. Capillary rise is taken out of the table (`cap_debit`), and water pushed
above the land surface leaves as return flow, counted in runoff and reported as `exfiltration`.
HAND is not used.

The step solves the reservoir exactly for recharge spread evenly over the step
(`linear_reservoir_step`): H₁ = H₀·e^(−a) + r·(1 − e^(−a))/a with a = Δt/τ and r the head added by the
step's recharge; below the base there is no outflow, and a table that crosses the base inside the
step drains only for the rest of it. With no recharge the result is H₀·e^(−t/τ) to round-off at any
step length. Tests (`tests/test_water_table_drainage.py`) check that recession at Δt = 1 day and
Δt = 1 hour, the steady state at R_ref, the crossing against a fine explicit integration, and the
balance (storage change = rain and melt − ET − runoff − interflow − baseflow) to 1e-9 mm every step
over 200 days of random forcing at both step lengths.

Why the base is not HAND, as the task first asked [provisional, chosen by the agent]: with the gauge
τ, a base at the channel would drain a cell with HAND − wt0 = 53 m (the corridor median) at
0.30 × 53 / 28.7 = 0.55 m of water per day, and every hillslope table would fall to within
R_ref τ / S_y = 0.29 m of channel level, tens of metres below the 7–11 m the wells show. And on valley
floors the wells sit below the HAND channel level (median depth 5.8 m where HAND < 5 m), so the
channel there is not the table's base either, unless those wells read a head below the water table or
the 90 m channel elevations are off (see "What the wells say"). The anchored base is the simplest law
that drains every cell, recedes at the gauge rate, and keeps the table near the depth the wells give.

In the ensemble, τ varies by member (lognormal, median-preserving, log-SD 0.29, correlated over
10 km like the other parameters). The 0.29 is a spread between basins applied at 10 km support; it
does not cover a structural error such as the late-summer deficit below. Each member keeps its
initial water-table offset as its long-term level h_eq. That offset is one number per member for the
whole grid (`soil_state_enkf.py`, a standard normal draw of shape (members, 1, 1)); for seed 0 the 16
offsets have mean +0.27 m (deeper) and standard deviation 0.91 m. Without h_eq, every member would
relax to the shared wt0 within about τ and the ensemble would lose the uncertainty of the level. A
member drawn above the land surface starts, and stays anchored, at the surface; otherwise the first
step would release the excess as return flow. This cap touches 0.23% of cells in member 6, 0.09% in
member 7, 0.03% in member 2, 0.01% in member 5 and none elsewhere. The draw of τ comes after the
other parameter fields, so switching the law leaves field capacity, drainage time, specific yield
and the initial table of every member unchanged, except in those capped cells.

The runner refuses `--drainage linear` when a well observation would update h
(`head_updates` in `scripts/run_soil_state_enkf.py`, with a test): h_eq is not part of the analysed
state, so an increment to h would be read as a departure from the base and drained away within
about τ, as extra baseflow if upward and as shut-off outflow if downward. In these runs the one
assimilated well has a single raw reading in the window and none after rescaling, so the check
passes and no run updated h.

**τ from gauge recessions, not wells** (`scripts/gauge_recession_tau.py`). For each gauge, recession
days are runs of at least five days of falling discharge, minus the first two days of each run, on
which the basin had less than 1 mm of PRISM rain on each day from t − 2 to t + 1. Each day gives
τ = −1/ln(Q(t+1)/Q(t)), and each gauge its median. The window is January–June 2026, outside the
calendar-2025 window the gauge score uses. τ is the geometric mean of the two rain-fed gauges, South
Prairie Creek (24.8 d, 49 days) and Newaukum Creek (33.2 d, 43 days): 28.7 d. The member spread is the
standard deviation of ln τ over those two and the five unregulated glacier-fed gauges (14.2 to
26.4 d): 0.29. This method is [provisional, chosen by the agent]. Clarks Creek is left out: it is
spring-fed and its recessions do not follow a storage–discharge relation (Brutsaert–Nieber exponent
b = 10.5 with the rain screen, 11.7 without; b = 1 for a linear reservoir). The rain-fed gauges give
b = 0.91 (South Prairie) and 1.21 (Newaukum); no standard error was computed for b.

τ was not fixed blind to 2025. A first version, without the rain screen and with Clarks Creek, gave
27.5 d and a spread of 0.95, set almost entirely by Clarks. Two information-only files were computed
alongside it: `tau_2025JAS_infoonly.json` (July–September 2025, inside the scored window: 19.4 d at
South Prairie, 39.8 d at Newaukum) and `tau_full_infoonly.json` (January 2025 to June 2026). The
hydrogeology review saw the 2025 values and asked for the rain screen and the exclusion of Clarks;
the version above replaced the first one before any run used it. No 2025 score was looked at before
τ was fixed, but observed 2025 recessions were, and τ moved from 27.5 to 28.7 d.

A linear reservoir needs τ not to grow as flow falls. Binned by flow, the rain-screened recession
days of January–June 2026 show no such trend: South Prairie gives 22.9 d below 1 mm/day (11 days),
18.3 d at 1–2 mm/day (21) and 29.9 d at 2–4 mm/day (17); Newaukum gives 32.5 d at 1–2 mm/day (20) and
33.2 d at 2–4 mm/day (23). The window does not reach summer low flow at either gauge: its lowest
recession-day flow is 0.63 mm/day at South Prairie and 1.02 mm/day at Newaukum, against
August–September means of 0.32 and 0.39 mm/day.

**The ablation.** Four runs with the configuration of `cal2025_nosmap` (2025-01-01 to 2026-06-30, 16
members, seed 0, in-situ holdout 0.3, no SMAP, rescaling fitted on January–June 2026, corridor box),
changing one thing at a time: (i) the current model; (ii) the train-only well map as starting table;
(iii) the linear drainage law; (iv) both. Each run keeps every member's mean depth over calendar
2025 at the 720 held-out wells (`--score-wells`). One held-out well, 470345122100701, is the well the
filter assimilates; the scorer drops it, leaving 719 wells in 10 blocks. The gauges are scored as
in the section above, by rerunning each run's open loop with its own water-table settings. Run (i)
reproduces the stored `cal2025_nosmap` to within 6.4e-6 in volumetric soil moisture at the stations
and 3.2e-5 in single members; it is not bit-identical, and the cause was not traced. There is no
spin-up: scoring starts on the first day of the run.

At the 719 held-out wells:

| Run | RMSE (m) | Bias (m) | Centred RMSE (m) | r | CRPS (m) | Spread-skill |
|---|---|---|---|---|---|---|
| (i) current | 6.59 | −4.04 | 5.21 | 0.32 | 4.53 | 8.0 |
| (ii) well map | 5.79 | −2.28 | 5.32 | 0.33 | 3.93 | 6.9 |
| (iii) linear law | 6.62 | −4.01 | 5.27 | 0.30 | 4.46 | 7.3 |
| (iv) both | 5.64 | −2.12 | 5.23 | 0.33 | 3.76 | 6.2 |

Analysis pass; the open loop gives the same RMSE to 0.001 m. Error = model − observed depth, so a
negative bias is a table too shallow. Centred RMSE is the RMSE with the mean error removed, and r the
correlation of model and observed depth across wells. CRPS is that of the 16-member ensemble of
2025-mean depths; with a spread this small it mostly tracks the absolute error. Spread-skill is RMSE
over the RMS ensemble spread. With error-free observations its target is 1; with a representativeness
error σ_rep it is √(1 + σ_rep²/σ_ens²). Half the mean squared difference of median depths at the 7,935
well pairs less than 500 m apart gives σ_rep = 2.64 m, and a target of 3.1 to 3.4 at the spreads of
these runs. Pairs up to 500 m apart include real gradients, so this σ_rep and the target are upper
bounds. The scorer uses the standard CRPS estimator, not the fair one; the DA review puts the
difference at about 0.03 m.

At the eight gauges (open loop, calendar 2025; means over the gauges, daily correlation as a range):

| Run | k_rec error | BFI error, Lyne–Hollick | BFI error, model component | Aug–Sep \|ln ratio\| | Dec \|ln ratio\| | Annual \|ln ratio\| | r, daily flow | In-situ ubRMSE, 679 / 942 |
|---|---|---|---|---|---|---|---|---|
| (i) current | 0.0538 | 0.181 | 0.100 | 0.665 | 0.641 | 0.215 | 0.74–0.92 | 0.0241 / 0.0466 |
| (ii) well map | 0.0536 | 0.179 | 0.097 | 0.655 | 0.663 | 0.208 | 0.73–0.92 | 0.0239 / 0.0466 |
| (iii) linear law | 0.0225 | 0.066 | 0.094 | 2.326 | 0.273 | 0.357 | 0.52–0.84 | 0.0239 / 0.0466 |
| (iv) both | 0.0224 | 0.066 | 0.095 | 2.327 | 0.273 | 0.357 | 0.52–0.84 | 0.0239 / 0.0466 |

k_rec is the median Q(t+1)/Q(t) on falling days in July–September. The two BFI columns disagree, and
the choice between them makes the BFI result. The Lyne–Hollick column separates the model flow with
the same filter as the observed flow; the component column uses the model's own baseflow, as the
section above does. The scorer was switched to the Lyne–Hollick form at 16:16 PST (commit cf89c54),
after the four filter runs had finished and before the gauge score files now on disk were written
(16:50 to 17:24 PST); the files cannot show whether an earlier gauge scoring was seen first.
|ln ratio| is |ln(model/observed)| for mean August–September, December and annual flow. In-situ:
ubRMSE (m³/m³) at the two held-out stations, Paradise (679) and 942.

Paired differences at the wells, negative = better except for bias, with 95% intervals from 10,000
bootstrap draws of the held-out blocks and, beside them, a delete-one-block jackknife with 9 degrees
of freedom:

| | ΔRMSE (m) | Jackknife | ΔCRPS (m) | Δbias (m) | ΔCentred RMSE (m) | Wells with smaller error | Blocks with smaller mean error |
|---|---|---|---|---|---|---|---|
| (ii) − (i) | −0.80 [−1.06, −0.53] | [−1.14, −0.46] | −0.60 [−0.82, −0.39] | +1.75 [+1.40, +2.27] | +0.11 [−0.10, +0.24] | 481 of 719 | 8 of 10 |
| (iii) − (i) | +0.04 [−0.14, +0.19] | [−0.18, +0.25] | −0.08 [−0.30, +0.11] | +0.03 [−0.27, +0.37] | +0.06 [−0.03, +0.16] | 376 of 719 | 4 of 10 |
| (iv) − (i) | −0.95 [−1.19, −0.69] | [−1.27, −0.62] | −0.78 [−1.00, −0.56] | +1.92 [+1.62, +2.32] | +0.02 [−0.15, +0.12] | 503 of 719 | 9 of 10 |
| (iv) − (ii) | −0.15 [−0.26, −0.04] | [−0.29, +0.003] | −0.17 [−0.24, −0.11] | +0.17 [−0.15, +0.49] | −0.09 [−0.17, +0.002] | 402 of 719 | 9 of 10 |

The change in correlation is +0.005 for (ii) and (iv) against (i), with intervals of about −0.05 to
+0.12. The (iv) − (ii) row is a separate scoring against (ii) (`ablation_vs_ii/`).

Paired differences at the gauges: mean over the eight gauges of the change in each error, 95%
interval from 10,000 bootstrap draws of the gauges, and the number of gauges where the error falls.
−KGE and −r are used so that negative is better throughout:

| Metric | (ii) − (i) | (iii) − (i) | (iv) − (i) |
|---|---|---|---|
| k_rec error | −0.0001 [−0.0002, −0.0001], 7/8 | −0.0313 [−0.0413, −0.0187], 7/8 | −0.0314 [−0.0413, −0.0188], 7/8 |
| BFI error, Lyne–Hollick | −0.002 [−0.007, +0.004], 7/8 | −0.115 [−0.206, +0.018], 7/8 | −0.115 [−0.207, +0.018], 7/8 |
| BFI error, model component | −0.002 [−0.007, +0.004], 6/8 | −0.005 [−0.054, +0.043], 4/8 | −0.005 [−0.055, +0.044], 4/8 |
| Aug–Sep \|ln ratio\| | −0.011 [−0.070, +0.052], 5/8 | +1.661 [+0.869, +2.435], 1/8 | +1.662 [+0.879, +2.436], 1/8 |
| Dec \|ln ratio\| | +0.022 [+0.004, +0.047], 1/8 | −0.368 [−0.503, −0.257], 8/8 | −0.369 [−0.504, −0.255], 8/8 |
| Annual \|ln ratio\| | −0.007 [−0.053, +0.037], 4/8 | +0.142 [+0.006, +0.257], 2/8 | +0.142 [+0.005, +0.256], 2/8 |
| −KGE, daily | −0.002 [−0.007, +0.002], 5/8 | −0.101 [−0.224, +0.017], 6/8 | −0.101 [−0.226, +0.014], 6/8 |
| −r, daily flow | +0.0014 [+0.0001, +0.0029], 1/8 | +0.101 [+0.071, +0.140], 0/8 | +0.101 [+0.071, +0.137], 0/8 |
| −r, log daily flow | −0.000 [−0.003, +0.003], 5/8 | +0.112 [+0.037, +0.190], 2/8 | +0.112 [+0.036, +0.191], 2/8 |

Per gauge, observed and model for (i) and (iv) (`scores.csv` of each run; flow in mm/day):

| Gauge | Aug–Sep obs | (i) | (iv) | Dec obs | (i) | (iv) | k_rec obs | (i) | (iv) | KGE (i) | KGE (iv) | r (i) | r (iv) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Nisqually nr National | 2.95 | 2.87 | 0.41 | 17.3 | 8.8 | 12.0 | 0.916 | 0.992 | 0.943 | 0.40 | 0.49 | 0.87 | 0.84 |
| Puyallup nr Electron | 4.97 | 2.98 | 0.51 | 16.1 | 8.9 | 11.2 | 0.931 | 0.992 | 0.952 | 0.34 | 0.34 | 0.75 | 0.68 |
| Puyallup nr Orting | 2.48 | 2.78 | 0.30 | 12.7 | 7.4 | 9.8 | 0.917 | 0.996 | 0.954 | 0.36 | 0.43 | 0.82 | 0.72 |
| Carbon nr Fairfax | 2.74 | 2.91 | 0.37 | 17.6 | 9.4 | 11.3 | 0.945 | 0.995 | 0.954 | 0.33 | 0.33 | 0.78 | 0.71 |
| South Prairie Cr | 0.32 | 2.57 | 0.063 | 12.7 | 6.7 | 9.2 | 0.949 | 1.000 | 0.974 | 0.27 | 0.56 | 0.91 | 0.83 |
| Puyallup at Alderton | 1.62 | 2.61 | 0.20 | 13.9 | 6.9 | 9.2 | 0.917 | 0.997 | 0.958 | 0.31 | 0.41 | 0.87 | 0.77 |
| Clarks Cr | 2.87 | 1.42 | 0.032 | 4.69 | 2.33 | 4.70 | 0.989 | 0.999 | 0.974 | 0.20 | 0.02 | 0.74 | 0.52 |
| Newaukum Cr | 0.39 | 1.52 | 0.053 | 6.94 | 3.66 | 6.99 | 0.976 | 0.999 | 0.972 | 0.30 | 0.72 | 0.92 | 0.79 |

The starting maps alone, with no model, at the same 719 wells:

| Starting depth | RMSE | Bias | Centred RMSE | r | Wells in cells with HAND ≤ wt0 |
|---|---|---|---|---|---|
| Terrain rule (runs i, iii) | 6.91 m | −4.47 m | 5.27 m | 0.30 | 47% |
| Train-only well map (runs ii, iv) | 5.83 m | −2.57 m | 5.23 m | 0.33 | 55% |
| Terrain rule + 3.72 m (its mean error at the map-building wells) | 5.32 m | −0.75 m | 5.27 m | 0.30 | |
| One constant, 6.86 m (median of the map-building wells) | 5.71 m | −1.56 m | 5.50 m | | |
| Full well map, built with these wells (in-sample, not a score) | 2.81 m | −0.19 m | 2.80 m | 0.89 | 66% |

Because the run scores follow the static maps (5.79 m against 5.83 m), the maps can also be scored
on all 42 blocks without a filter run. `scripts/wt_map_block_cv.py` leaves out one 10 km block at a
time, refits the map's random forest on the other 41, applies the map's confidence blend with the
TOPMODEL prior, and predicts the left-out wells (1,914 wells with a valid filter cell):

| Start, leave-one-block-out | RMSE | Bias | Centred RMSE | r |
|---|---|---|---|---|
| Well map (forest and confidence blend) | 5.55 m | −1.49 m | 5.34 m | 0.28 |
| Random forest alone | 5.17 m | +0.31 m | 5.17 m | 0.35 |
| One constant: median of the other blocks | 5.62 m | −1.13 m | 5.50 m | |
| One constant: mean of the other blocks | 5.50 m | −0.00 m | 5.50 m | |
| Terrain rule | 6.70 m | −4.01 m | 5.37 m | 0.19 |
| Terrain rule + offset fitted on the other blocks | 5.39 m | −0.00 m | 5.39 m | 0.17 |

Paired over the 42 blocks (bootstrap of blocks; jackknife with 41 degrees of freedom in brackets
after it). Against the median constant: map −0.07 m [−0.32, +0.13] [−0.30, +0.16]; forest alone
−0.44 m [−0.68, −0.24] [−0.67, −0.21]; terrain + offset −0.22 m [−0.35, −0.09]. Against the mean
constant, which carries no bias: map +0.04 m [−0.34, +0.33] [−0.30, +0.39]; forest alone −0.33 m
[−0.58, −0.13] [−0.57, −0.08]; terrain + offset −0.11 m [−0.31, +0.004] [−0.29, +0.07]. Map −
forest alone +0.37 m [+0.11, +0.60] [+0.11, +0.63], the map better in 20 of 42 blocks; map −
(terrain + offset) +0.15 m [−0.10, +0.37].

What the wells say:

- **The gain at the wells is the starting map's, and almost all of it is level.** (ii) and (iv)
  improve RMSE by 0.80 and 0.95 m. On all 719 wells their centred RMSE does not improve (+0.11 and
  +0.02 m, intervals across zero), nor does the correlation (+0.005): the gain is the 1.75 to 1.92 m
  by which the table moves deeper. The drainage law alone, (iii), is indistinguishable from (i) at
  the wells. At the 534 held-out wells at least 1 km from any map-building well (`ablation_far1km/`),
  (iv) − (i) is −1.00 m [−1.31, −0.64], with a smaller error in all 10 blocks. There the centred RMSE
  still does not improve (+0.10 [−0.15, +0.24] for (ii), −0.04 [−0.25, +0.10] for (iv)), but the
  correlation does: +0.094 [+0.037, +0.170] for (ii) and +0.095 [+0.027, +0.179] for (iv), from 0.13
  to 0.22; for (iii) it falls by 0.074 [0.023, 0.124]. Errors are smallest within 1 km of a training
  well for every start, the terrain rule included (5.12 m, against 8.38 m at 1–3 km and 6.67 m beyond
  3 km), so those are easier wells. The map's gain over the terrain rule is 0.70 m within 1 km,
  1.67 m at 1–3 km and 0.79 m beyond 3 km; that is consistent with no leakage across block edges, and
  does not prove it.
- **Out of sample, the map is not distinguishable from a constant; its random forest is better.** On
  the ten held-out blocks one constant depth scores 5.71 m against the map's 5.83 m, and the terrain
  rule shifted by one offset scores 5.32 m. Over all 42 blocks the map and the constant differ by
  −0.07 m, interval −0.32 to +0.13, and the map and the mean of the other blocks by +0.04 m. The
  forest alone beats the median constant by 0.44 m, but part of that is the median's −1.13 m bias;
  against the mean constant it is 0.33 m [0.13, 0.58]. The map's confidence blend with the TOPMODEL
  prior costs 0.37 m [0.11, 0.60] at the wells. The map's own block-CV figure (5.11 m, "A baseline
  map from these wells") is that of the forest alone. Once the bias is removed, the map and the
  terrain rule have slightly less scatter than a constant (centred RMSE 5.23 and 5.27 m against
  5.50 m). A terrain rule plus one offset does about as well as the map at the wells: over 42 blocks
  map − (terrain + offset) is +0.15 m, interval −0.10 to +0.37, and the ten-block score above (5.32
  against 5.83 m) has no interval. The full map's 2.81 m at the same wells is what scoring a map on
  its own training wells looks like.
- **The table is still too shallow, and the wells may not see the water table.** Bias is −2.12 m in
  (iv); the model median depth at the wells is 5.94 m against an observed 7.62 m. By total well depth,
  (iv) has a bias of +1.25 m at wells up to 10 m deep (70 wells), −0.05 m at 10–20 m (265) and
  −4.16 m at 20–30 m (384); (i) has −0.45, −1.90 and −6.17 m. This gradient says little by itself:
  a well's depth bounds the depth to water it can read (observed medians 2.4, 5.9 and 10.6 m in the
  three classes), so any map with r near 0.3 would show it. The files carry no screen depths, and a
  well 20–30 m deep in a recharge area, or under the lahar deposits of the valley floor, can read a
  screened-aquifer head below the water table; nothing here tests whether these wells do. The
  observed depths are also mostly single static levels taken at drilling, decades ago, leaning
  toward the seasonal low (see above).
- **Under both laws the table settles 0.29 to 0.46 m deeper than its starting map.** The bias
  moves from −2.57 m (the map alone) to −2.12 m in (iv) and from −4.47 m (terrain) to −4.01 m in
  (iii), and by 0.29 m in (ii) and 0.43 m in (i) under the old law. Part of it is the initial offset, whose mean over the
  16 members is +0.27 m. Under the linear law the rest is consistent with the level shift
  (r̄ − R_ref)·τ/S_y for a mean recharge below 3 mm/day. With a bias of −2 to −4 m any deepening scores
  as a gain, so the 0.15 m by which (iv) beats (ii) is of that kind and is not evidence for the law;
  its jackknife interval reaches +0.003 m.
- **The ensemble spread is far too small for these errors.** Spread-skill is 8.0 in (i) and 6.2 in
  (iv), against a target of at most 3.1 to 3.4 once the 2.64 m representativeness error is allowed
  for. The members differ by 0.82 to 0.91 m (RMS) and the error is 5.6 to 6.6 m. The spread at every
  well comes mostly from the same 16 offsets, so the change from 8.0 to 6.2 follows the RMSE, not a
  better-calibrated ensemble.
- **Seasonal swing.** The 2025 drop from the annual mean to August–September at the held-out wells
  is 0.06 m in the median under the old law in (i) (10th to 90th percentile −0.06 to 0.56 m), and
  −0.02 m in (ii): there the median well is higher in late summer than in its annual mean, which is
  consistent with no-outlet cells, where the table only rises. Under the linear law it is 0.125 m (0.10 to 0.15 m). The drop
  below the mean level is bounded by r̄·τ/S_y, the head that carries the mean outflow: 0.17 to 0.23 m
  for the basin-mean recharge of (iv) outside Clarks (0.12 m at Clarks). The calibration of S_y
  recorded an observed seasonal amplitude of 1.06 m from 26,816 well observations (`water_budget.py`); a
  peak-to-trough amplitude and a drop below the annual mean are not the same quantity, but the
  linear law's swing is small beside it. The held-out wells carry no seasonal signal to score either.

In-situ, the no-harm check: ubRMSE at Paradise is 0.0241 in (i) and 0.0239 in (ii), (iii) and (iv);
at 942 it is 0.0466 in all four. At Paradise the model soil moisture of (i) and (iii) is identical
until 2026-02-04 and differs after it; the observation rescaling is fitted on January–June 2026, so
the 2025 score moves too. What happens on 2026-02-04 was not identified. The check has little power:
soil-moisture observations update the root zone only, the root zone feels the table only through
capillary rise, and (ii), (iii) and (iv) give the same score at both stations to the digits shown.

A side finding on the old law. In (i), the analysis and the open loop disagree at 130 of the
held-out wells, by up to 0.98 m in a member's 2025 mean (median 0.014 m), although all 130 lie 57 to
82 km from the only assimilated station, whose update reaches 30 km. All 130 sit in cells with
HAND ≤ wt0, which have no outlet under the old law. In a column model the cap is the only way the
two passes can differ at a cell the update does not reach, so at each of the 130 wells some member's
open-loop table went above the surface on some day of 2025; at 38 of them a member's 2025-mean table
is above it (the 71 member-well pairs above). The analysis pass caps the table at the surface over the
whole grid (`_clip`) on every day it assimilates an observation, and drops the capped water without
counting it; the open loop never caps. The debugging review reproduced this on a synthetic grid:
removing the cap removes the difference, turning off the inflation does not. 53 of the 71
above-ground member-well pairs belong to members 6 and 7, the two members drawn shallowest (1.30 and
0.95 m above the starting map). It changes the RMSE of (i) at the wells by 0.001 m. For the
pore-pressure and Vs products of Section 5, the open loop's table above ground is a false saturated
column. Under the linear law water above ground leaves as return flow inside the step, and the
analysis and the open loop agree at every well to 6e-15 m.

What the gauges say:

- **The map moves the wells; the law moves the gauges.** (ii) changes no mean gauge error by more
  than 0.03. Three of its intervals exclude zero. December flow is slightly worse (+0.022) at 7 of 8
  gauges; one possible mechanism, not tested, is that the well map raises the share of no-outlet
  cells from 12.8% to 16.1%. Daily correlation is worse by 0.0014. The k_rec change (−0.0001) is
  rounding: `scores.csv` stores four significant figures. (iii) and (iv) differ by at most 2.4% in
  any gauge score (relative, KGE) and by less than 1% in flow: under the linear law the outflow
  depends on the table's height above its own base, not on its depth.
- **The linear law brings December flow and the recession constant closer, and lowers daily
  correlation at every gauge.** December flow goes from 0.495–0.585 of the observed to 0.64–0.77 at the
  six Puyallup and Nisqually gauges, South Prairie included, and to 1.01 at Newaukum (6.99 against
  6.94 mm/day). Clarks also reaches 1.00 (4.70 against 4.69), but its annual flow is 469 against
  1,177 mm, so the December match there is a coincidence. The July–September recession constant
  moves from 0.992–1.000 to 0.943–0.974, against 0.916–0.989 observed. KGE rises at South Prairie
  (0.27 to 0.56) and Newaukum (0.30 to 0.72) and falls at Clarks (0.20 to 0.02). Newaukum, the best
  gauge under the linear law, is where its mechanism is least defensible: the hydrogeology review
  infers from run (i)'s baseflow that up to about 40% of that basin's cells have the table below
  channel level and still discharge to the stream (not computed here). Daily correlation
  falls at all eight gauges, by 0.04 at Nisqually to 0.22 at Clarks (0.74–0.92 to 0.52–0.84), and the
  correlation of log flow falls at six. The December result is one month of one year.
- **It empties the store by late summer.** August–September flow goes from too high to far too low:
  0.063 against 0.32 mm/day at South Prairie, 0.053 against 0.39 at Newaukum, 0.30–0.51 against
  2.48–4.97 at the four glacier-fed gauges, where the missing ice melt adds to the deficit, and 0.20
  against 1.62 at Alderton below them. Monthly means show where it opens. At South Prairie the model
  follows the observed flow through May (1.40 against 1.37 mm/day); in June it is 0.50 against 0.85,
  and from July to September the model falls about fivefold while the observed flow falls by 31% at
  South Prairie (0.41 to 0.28 mm/day) and 25% at Newaukum (0.48 to 0.36; e-folding times of about
  160 and 210 days). Model basin recharge is zero, to within 0.003 mm/day, from June to September at both rain-fed gauges.
- **Why is not settled.** A 28.7 d store with no input cannot hold a decline that slow. But the
  observed recessions are not slow on falling days: South Prairie's July–September k_rec is 0.949
  (τ about 19 d), faster than the model's 0.974, the information-only 2025 value there is 19.4 d,
  and the binned τ shows no growth at low flow. What the model lacks is a near-steady floor of 0.3 to
  0.4 mm/day that daily ratios do not measure. The numbers are consistent with a parallel slow store,
  and equally with summer input the model does not deliver: its root zone may take all summer rain.
  A τ that grows as storage falls is not excluded either; 11 low-flow days cannot test it. None of
  these was tried. The k_rec score cannot tell them apart: its error fell from 0.054 to 0.022 while
  August flow collapsed.
- **The two laws are about equally wrong at the rain-fed gauges, and the old law's late-summer flow
  elsewhere is not groundwater.** The mean August–September |ln ratio| at South Prairie and Newaukum
  is 1.72 in (i) and 1.82 in (iv), in opposite directions: (i) is 7.9 and 3.9 times too high, (iv)
  5.2 and 7.4 times too low. South Prairie improves (2.07 to 1.64) and Newaukum worsens (1.36 to
  2.00). At the four glacier-fed gauges the mean is 0.18 in (i) and 2.10 in (iv). There the old law
  delivers 2.6–3.0 mm/day in August–September, as it does at South Prairie and Alderton: about R_ref
  times the draining fraction of the basin, whatever the recharge. Its match to the late-summer flow
  of rivers that carry ice melt the model lacks is a compensating error, not a groundwater result.
- **The old law mines the table, so its totals are not a fair reference.** In 2025 its basin
  baseflow exceeds basin recharge by 107.5 to 345.4 mm at seven of the eight gauges (Newaukum,
  +21.0 mm, is the exception). Its baseflow is 0.88–0.96 of R_ref (1,096 mm/yr) in the six Puyallup
  and Nisqually basins and 0.52–0.56 at Clarks and Newaukum, against a modelled recharge of 464 to
  856 mm/yr. At South Prairie, 319.5 mm over S_y = 0.30 is about 1.1 m of basin-mean head lost in
  the year. One year's basin budget implies that the default table is not stationary on any run
  length used here and that (i)'s well scores depend on how long it runs; neither was tested by
  scoring (i) over two windows. The annual totals in the section above (within −23% to +34%) are paid
  for in part by that storage release. Annual flow under the linear law falls at every gauge, by 77 to
  411 mm/yr; it moves closer to the observed at South Prairie (+34% to −6%) and Newaukum (+21% to
  +9%) and further away elsewhere. Recharge exceeds baseflow by 42 to 95 mm, so the table ends the
  year higher than it started; with a start at the R_ref steady state and a wet December (basin
  recharge 7.3 to 9.2 mm/day outside Clarks), one year cannot tell that from a trend.
- Capillary debit and return flow are small at basin scale. Capillary rise, in the basin means, is
  0.01–1.4 mm/yr in (iii) and 0.14–3.3 in (iv), against 0.5–7.8 in (i) and 0.7–9.9 in (ii); return
  flow is at most 0.01 mm/yr.

**What n allows.** Every gauge metric is one calendar year, and the December one is one month. The
well intervals come from resampling the 10 held-out blocks. Two hold one and three wells, so eight
carry the result, and those form clumps of touching blocks: five of them hold 645 of the 719 wells.
The bootstrap, the jackknife and the sign test all treat blocks as independent, and no variogram
supports a 10 km range, so all three overstate the evidence. A percentile bootstrap over ten clusters
also runs narrow, hence the jackknife beside it, but 9 degrees of freedom are generous when five
blocks carry 90% of the wells. The sign test p = 0.021 for (iv) needs the 1-well and 3-well blocks;
on the eight blocks with 17 or more wells it is 7 of 8, p = 0.07. The jackknife and the sign test
were added after the results existed. Resampling single wells gives intervals about half as wide
(`ablation.json`, `*_ci_well`) and overstates the evidence further, because wells in one block share
their errors. The sign of the well effect holds under every check here; its interval widths and
p-values deserve little weight. The 42-block check gives n = 42 for the static maps, not for the runs.
The gauge intervals come from resampling eight gauges, but four of them (Electron, Orting, Carbon,
South Prairie) drain into a fifth (Alderton): there are about four independent basins (Puyallup above
Alderton, Nisqually, Clarks, Newaukum). With four, even a unanimous sign gives a two-sided p of
0.125, so the gauge bootstrap can describe a change of the same sign at nearly every gauge and
nothing finer. It cannot separate rain-fed from glacier-fed behaviour (two rain-fed gauges), it
cannot say whether a change at one gauge is real, and its intervals are too narrow because the
nested gauges are counted as independent. The 27 gauge intervals carry no correction for
multiplicity; the marginal ones are (ii)'s December and daily correlation and the linear law's
annual flow. And τ was fitted on the recessions of South Prairie and Newaukum, in January–June 2026,
so the recession score at those two gauges in 2025 is a test of the same rivers in another season,
not of new rivers.

**Defaults.** The rule set for this task was to make (iv) the default only if it is no worse than
(i) on the held-out wells and on the gauges, within the intervals, and better on at least one. (iv)
is better at the wells and worse at the gauges on August–September flow (7 of 8 gauges, interval
+0.88 to +2.44 in the mean |ln ratio|) and on daily correlation (8 of 8, interval +0.071 to +0.137).
The defaults therefore stay as they were, the terrain-rule start and `hand_anchored`, and both
changes stay behind `--wt0-zarr` and `--drainage linear`.

The August–September count overstates the case against the linear law. Five of the seven gauges
where it is worse are glacier-fed or below glacier-fed rivers, and one is spring-fed Clarks; at the
two rain-fed gauges the two laws are about equally wrong, in opposite directions (1.72 against
1.82). The reasons that hold are that neither law gets late-summer flow at the rain-fed gauges, that
the linear law loses daily correlation at every gauge, and that `run_ace2_forecast.py` cannot restart
a run made with it, because the checkpoints carry neither h_eq nor τ. Keeping the default is not a
judgment that the old law is the better physics. It mines the table by about 1.1 m a year at South
Prairie and puts the table above ground in cells with no outlet; the linear law does neither. The
rule covered (iv) only. Starting from the well map under the old law, (ii), improves the wells but
fails the same rule on December flow (+0.022, interval +0.004 to +0.047). Whether to make it the
default anyway is the user's call. The hydrogeology review advises against it before the cells with
the table at or above the surface are counted, because the map enlarges the no-outlet class; that
count needs a state archive these runs did not write.

**What the ablation does not establish.**

- That the water table is right. The linear law ties the long-term level of every cell to the
  starting map: after about τ = 29 days, a member's table sits at the map's depth plus its own
  offset, shifted by (r̄ − R_ref)·τ/S_y for a mean recharge r̄, with a seasonal swing around it. The
  level is the map's, and the map is not distinguishable from a constant at held-out wells.
- That the filter can move the level. An analysis increment to the head would decay in about τ,
  because h_eq is a parameter, not part of the state; the runner now refuses that case. The
  observations carry no level either: `rescale_all` matches each well series to the open-loop mean
  and standard deviation at its site, which removes the level under both laws and the seasonal
  amplitude, the one well quantity that bears on R·τ/S_y. Assimilating wells would need, at least:
  h_eq in the state, updated together with H; a prior on h_eq that is a spatial field, with sill and
  range from the map's cross-validation residuals, not one number per member; an inflation floor for
  that static parameter, since relaxation to the prior spread lets its spread collapse within weeks;
  the surface cap applied to h_eq too; soil-moisture observations kept from updating h_eq; and a way
  around double counting, because the corridor wells already built the map. The DA review gives a
  linear-Gaussian twin as the decisive test.
- That the wells observe the water table. The files carry no screen depths, and the split of the
  bias by well depth cannot settle it.
- That S_y = 0.30 is right. It was calibrated with the old law. Under the linear law the swing scales
  with the recharge amplitude times τ/S_y; with a smaller specific yield the swing is larger. Each
  held-out well is scored on one median depth, so nothing here tests the amplitude.
- That τ = 28.7 d is right, or that it transfers. It comes from two rain-fed gauges in one half-year;
  no τ sweep was run, so the runs cannot separate a wrong τ from a wrong structure. The recession
  score says nothing about summer storage.
- That the old law is a valid reference. It mines the table at seven of eight gauges and floods cells
  with no outlet.
- How valley cells drain. The linear law drains every cell the same way, toward a base 0.29 m below
  its own long-term level. On valley floors the real outlet is the channel, and the wells there sit
  below the HAND channel level, or read a head below the table; neither law represents that.
- What the hillslope table is. On cells with HAND > 20 m the starting depth is 4.4 to 6.5 m (5th to
  95th percentile) with the terrain rule and 6.5 to 16.6 m with the train-only map, and the base sits
  0.29 m below it whatever the HAND. Such a reservoir is shallow groundwater storage over till, or
  perched water. Over fractured volcanic rock the regional table can lie tens of metres down and drain
  on a spring's time scale (hydrogeology review). The wells cannot settle it: the 30 m depth cut
  truncates the deep tables, and few wells sit where HAND > 100 m.
- Anything about the glacier-fed gauges. The model has no ice melt, so their dry-season flow is not a
  water-table signal.
- Anything outside 2025, which is a development year here, or about the first months of it: there is
  no spin-up, and the linear law starts every cell at its R_ref steady state.
- Whether the filter's water table improves with data. No well is assimilated in these runs; every
  well difference above is a difference between open loops with different starting tables.
- That pore pressure or Vs at 0.5–3 m improve. The in-situ stations measure soil moisture in the
  root zone, they did not change, and the check has little power.

**Next step** (hydrogeology review). Add a parallel slow store to the linear law, fed by a fixed share
of recharge, and treat it as groundwater storage rather than head, since flow constrains only storage.
The review's rough sizing is a τ of 150 to 250 days and 60 to 100 mm of dynamic storage, fed by a
fifth to a third of modelled recharge. Fit it on rain-screened July–October recessions at South
Prairie and Newaukum before 2025 and in 2026, then predict 2025 with no retuning. Inter-basin flow of
the Clarks kind and the regional table belong in the MODFLOW 6 corridor model (#295), not in this
column law.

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
S="--wells <out>/wells_split/wells_heldout.parquet --train-wells <out>/wells_split/wells_train.parquet"
M="--static-maps terrain=terrain train_map=<out>/wells_split/baseline_train_90m.zarr"
pixi run python scripts/score_wt_ablation.py --runs i=<out>/i_current ii=<out>/ii_wt0 iii=<out>/iii_drain \
    iv=<out>/iv_both $S --out <out>/ablation $M \
    user_full_map_in_sample=data/processed/baseline_wt_corridor_90m.zarr
pixi run python scripts/score_wt_ablation.py --runs ii=<out>/ii_wt0 iv=<out>/iv_both iii=<out>/iii_drain \
    $S --out <out>/ablation_vs_ii                                  # (iv) - (ii)
pixi run python scripts/score_wt_ablation.py --runs i=<out>/i_current ii=<out>/ii_wt0 iii=<out>/iii_drain \
    iv=<out>/iv_both $S --exclude-near-train-m 1000 --out <out>/ablation_far1km $M
pixi run python scripts/wt_map_block_cv.py --out <out>/map_block_cv      # the 42-block map check
pixi run python scripts/wt_ablation_diagnostics.py --runs <out> --split <out>/wells_split \
    --ablation <out>/ablation --out <out>/diagnostics/doc_numbers.json  # other numbers quoted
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
  gauges falls to a fifth or less of the observed. Out of sample, the well map is not
  distinguishable from a constant (same section). Under the default law, basin baseflow exceeded
  basin recharge by 107.5–345.4 mm in 2025 at seven of eight gauges, and in cells with no outlet the
  open-loop table rises above the land surface.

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
