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
is theta = S / 1000 mm and the water-table depth is wt0 − h. The step is now a parameter: the
filter can also run hourly, with Stage IV precipitation (`docs/hourly_step.md`, which lists every
daily assumption and what each became). This section describes the daily step. Each day:

- a degree-day snow model (`src/models/forecast.py`, `snow_step`) splits precipitation into rain and
  snow and releases melt;
- rain and melt infiltrate, except where the water table is at the surface (saturated-area runoff)
  or the root zone is full;
- evapotranspiration draws on the root zone at a rate set by PET and how wet the soil is;
- drainage below field capacity goes partly downslope as interflow and partly down as recharge;
- the water table rises with recharge (through the specific yield) and recedes as baseflow;
- where the table is shallow, capillary rise feeds water back into the root zone.

Mass balance closes every step. The parameters (specific yield, recession time, anisotropy) were
calibrated earlier against wells and stream gauges (issue #98). The starting water-table depth wt0
comes from the baseline water-table map when it is staged; otherwise from a TOPMODEL estimate around
a 5 m mean, with the topographic wetness index setting valleys shallow and ridges deep. Every run
records which one it used.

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
  equilibrium in every member.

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

The map is written to `data/processed/baseline_wt_corridor_90m.zarr`. The filter does not use it
yet. Using it would deepen the starting table, and the drainage sink is anchored to HAND − wt0, so
the share of cells with no outlet (HAND ≤ wt0) would rise from 9.1% to 11.6%. That sink is the part
of the column model the panel review of 2026-12-03 found wrong
(`docs/reviews/2026-12-03-soil-state-panel/`), and MODFLOW 6 is meant to replace it.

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
- The water table is not a result. It starts from a terrain rule that is about 3 m too shallow at
  corridor wells, hill cells drain a fixed rate whatever the head, and cells with HAND ≤ wt0
  (9.1% of the corridor) have no outlet.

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
