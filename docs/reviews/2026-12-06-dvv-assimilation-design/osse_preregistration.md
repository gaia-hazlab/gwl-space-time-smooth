# dv/v OSSE: pre-registered design, claim and thresholds

Written 2026-12-07 at 14:35 PST, before any OSSE run, by Claude (Claude Code, task C of the
overnight run). Committed before the first run. The thresholds X, Y and Z and the pass rule below
will not change after results are seen. A bug fix in the code may change results; it does not
change this file. Anything changed here after the first run is listed at the end with the reason.

**Every value in this file is [provisional, chosen by the agent, for the PI to confirm].** The
design README (Section 3, Stage 3) leaves X, Y and Z to the PI. The PI was offline; these are my
choices and my reasons.

## The claim under test

> Assimilating wells + dv/v beats assimilating wells only, at withheld points more than
> **X = 10 km** from any assimilated well and less than **Y = 3 km** from a seismic station, by
> more than **Z = 10 %** in the mean CRPS of the water-table depth.

**Pass** requires all three:

1. at least 10 qualifying withheld points (73 qualify in the geometry below);
2. mean CRPS (wells + dv/v) ≤ 0.90 × mean CRPS (wells only), averaged per point over the scoring
   days and then over the qualifying points;
3. the 95 % bootstrap interval of the relative CRPS reduction (2000 resamples of the qualifying
   points, seed 0) excludes zero.

Otherwise the claim **fails**, and the report says which condition failed. Fewer than 10
qualifying points makes it **untestable**.

### Why these values

- **X = 10 km.** The well update uses a Gaspari-Cohn taper with half-width c = 5 km, which is
  exactly zero beyond 2c = 10 km. Beyond 10 km a well cannot move the water table in this filter,
  so the test asks whether dv/v adds information where wells cannot reach. A smaller X would mix
  in points the wells already constrain.
- **Y = 3 km.** The dv/v update uses c = 3 km (`DvvConfig.loc_c_m`). At 3 km the taper weight is
  0.21; beyond it the update fades to zero at 6 km. Points within 3 km are those a station can
  move with at least a fifth of its full weight.
- **Z = 10 %.** CRPS is in metres of water-table depth. A 10 % cut is the smallest change I would
  call useful for a landslide pore-pressure estimate given the other errors in the chain; below
  it, the gain would be inside the run-to-run spread I expect from 16 members. This is a judgment,
  not a computed number.

## Set-up

| Item | Value |
|---|---|
| Domain | DA test zone, EPSG:5070 bbox (−2000000, 2900000, −1925000, 2985000), 90 m grid, 945 × 833 cells, 749,268 valid |
| Inputs | `data/processed/soil_state_inputs.json` as for `cal2025_nosmap`; wt0 is the TOPMODEL fallback (the manifest does not stage the well-based baseline) |
| Window | 2025-09-01 to 2026-01-31 (153 days) |
| Spin-up | 2025-09-01 to 2025-11-14 |
| Scoring days | 2025-11-15 to 2026-01-31 (78 days; includes the 8-12 Dec 2025 storm) |
| Ensemble | 16 members, seed 0, `PerturbationSpec` and `FilterConfig` defaults (well c = 5 km, RTPS 0.5) |

### Nature run (the synthetic truth)

A model the filter does not use, in three ways:

1. **Bucket parameters outside the ensemble spread.** Field capacity θ_fc + 2.5 × 0.03 (clipped as
   in the filter), drainage time × exp(2.5 × 0.5) = × 3.49, specific yield × exp(−2.5 × 0.3)
   = × 0.47 (recession rescaled as in the filter). The ensemble draws these as N(0, σ) per member,
   so +2.5 σ everywhere is outside 99 % of members at every cell.
2. **Initial water table** 1.5 m deeper than wt0 (ensemble: N(0, 1 m) around wt0).
3. **Forcing**: its own draw of the forcing perturbations (seed 101), not shared with any member.

The nature run uses the same water-budget equations as the filter. A Richards column or MODFLOW
nature run would be a stronger test; neither is wired to this filter yet.

### Synthetic dv/v

- **Stations:** the 45 velocity stations of `corridor_velocity_stations.json` inside the domain,
  minus any whose cell has no soil state. Footprint: the 3 × 3 cells around the station, equal
  weights, in nature and in the filter.
- **Nature operator:** `HydroSeismicObservationOperator` with **n_s = 1/2** in every layer and
  **Vs0** built from **1.3 × the static Vs30** of the station cell (Wald-Allen slope proxy), so
  both the top 30 m and the deep profile differ from the filter's. Hydrology cut-off 30 m.
- **Filter operator (base):** **n_s = 1/3**, Vs0 from the static Vs30 itself.
- **Measurement:** 3-day moving stack (uniform weights), referenced to the nature dv/v mean over
  2025-09-01 to 2025-09-30 (an unknown offset for the filter). One sample per station every third
  day, all stations on the same days.
- **Errors:** AR(1) in time with an e-folding time of 3 days and a marginal sd of 0.02 % (2e-4),
  half of the variance common to the three bands of a station and half per band. No measured
  Weaver σ exists yet for these stations (Stage 4a has not run); 0.02 % sits inside the
  0.01-0.05 % literature range the design quotes. The filter uses R = (2e-4)², white.
- **Thermal term:** 0.005 % per °C (5e-5 per °C) times the 15-day exponential moving average of
  the station-cell air temperature, minus that average's window mean. Same in all bands. The
  filter does not model it; the offset random walk is the only thing that can absorb it.
- **Source artefact:** a spurious drop from 2025-12-08 to 2025-12-13, with one-day linear ramps:
  −0.05 % at 4-8 Hz, −0.025 % at 2-4 Hz, 0 at 1-2 Hz; doubled at CC.PR01-PR05 (river-side). It has
  the same sign as a water-table rise, so it can fake the signal.
- **Assimilated band:** 4-8 Hz only, the band with the largest water-table response in the Stage 1
  table (−0.32 % per m in sediment at 5 m depth). The 1-2 and 2-4 Hz series are held back and their
  innovations reported as checks. This follows the design's first version (one band per station,
  because bands at one station share errors).
- **Gain and offset:** augmented state, priors from `DvvConfig` defaults: g = exp(N(0, 0.5)),
  o ~ N(0, 1e-3), offset random walk 2e-5 per day. dv/v updates h only (not S).

### Synthetic wells

- **Assimilated:** the 127 real well-site locations in the domain that the inputs list for this
  window, each reporting daily, nature depth to water plus N(0, 0.25 m) noise, R = 0.25². No
  rescaling: nature and filter share the wt0 datum.
- **Withheld points:** the 1,917 locations flagged `shallow` in
  `data/processed/well_baseline_corridor/wells.parquet`, deduplicated by cell, dropping those on
  invalid cells or within 0.5 km of an assimilated well. Scored against the noise-free nature
  depth to water.

## Experiments

All share the ensemble seed, so the forcing noise is identical across them and the comparisons
are paired.

| ID | Assimilates | Filter operator |
|---|---|---|
| E1 open loop | nothing | — |
| E2 wells only | wells | — |
| E3 wells + dv/v | wells, dv/v 4-8 Hz | base (n_s 1/3, Vs0 from static Vs30) |
| E4 dv/v only | dv/v 4-8 Hz | base |
| E5 wells + dv/v, mis-specified | wells, dv/v 4-8 Hz | **n_s = 1/6 and Vs0 from 0.6 × static Vs30** |
| E2d, E3d | as E2 and E3, with the secondary 41-well network | base |

If time allows, two single-factor variants of E5: E5a (n_s = 1/6 only) and E5b (0.6 × Vs30 only).

## Metrics, reported for every experiment

- The claim above (E3 against E2), pass or fail with the numbers.
- Water-table RMSE (of the ensemble mean) and CRPS at all withheld points and at the qualifying
  subset; both plotted against distance to the nearest assimilated well and to the nearest station.
- Spread-skill ratio (mean ensemble sd over RMSE) on the same subsets.
- θ RMSE at the withheld points (dv/v does not update S, so a change there comes only through the
  water budget's coupling).
- dv/v innovation mean and normalised innovation variance per band, including the held-back bands.
  The prior innovation mean must be nonzero (nature ≠ prior).
- Estimated g and o (ensemble mean on the last day) against effective true values, per station.
  The nature operator differs from the filter's, so there is no exact true g. The effective truth
  is the least-squares fit of the nature's clean 4-8 Hz stack (no noise, thermal term or artefact)
  on the filter operator applied to the nature state, d = g_eff H_filter(x_nature) + o_eff, over the
  scoring days. Secondary criterion (reported, not part of the claim): |g_est / g_eff − 1| < 0.3 at
  half or more of the stations whose nature signal sd exceeds 0.02 %.
- Mis-specification: E5 against E2 and against E3 with the same CRPS rule. If E5 is worse than E2,
  that is reported as a negative result.

Every figure is labelled "synthetic OSSE".

## Changes before the first run (2026-12-07, 14:42 PST)

Made after the setup stage computed the geometry and before the nature run or any experiment, so
no result had been seen. X, Y, Z and the pass rule are unchanged.

1. **Assimilated wells.** The text above says "the 127 real well-site locations in the domain".
   That count was wrong: the inputs list 127 well sites for the whole corridor, and only **one**
   of them lies inside the DA zone on a valid cell (the same single well `cal2025_nosmap`
   trained on). The primary network is therefore that one real site, as the wording intended
   ("real well-site locations in the domain"). With it, **60** withheld points qualify (the 73
   quoted above was computed against all 127 sites, most of them outside the domain).
2. **Secondary network, added as a sensitivity pair (E2d, E3d).** The one real site plus a seeded
   random 40 (seed 0) of the deeper, non-shallow historical well locations in `wells.parquet`
   inside the domain, on valid cells, reporting daily. 40 is about the density of the corridor's
   2025-26 network (127 sites over an area about 3.7 times the zone's). Only 10 withheld points
   qualify against this network, the minimum the pass rule allows, so its comparison is reported
   but does not decide the claim.
3. **Withheld points** now exclude cells within 0.5 km of any of the 41 wells, so both networks
   are scored on the same 1,503 points.
4. **Stations.** 44 of the 45 stations inside the domain have a soil state; UW.RCM sits on an
   invalid cell and is dropped.

## Changes after the first run

1. **Bug fix in the reference velocity model, 2026-12-07 14:58 PST; every stage rerun.** The
   reference model joined the `column_properties` column to the deep gradient at 30 m with a
   drop in Vp and density: in fractured bedrock Vp fell from 3275 to 1712 m/s and ρ from 2615 to
   2000 kg/m³, in sediment Vp from 1963 to 1600 m/s. That is a spurious low-Vp layer, and it put a
   kink in the Vs kernels at 30 m (the 1-2 Hz kernel density in bedrock fell fourfold across the
   join, and its "peak" sat at 6 m). I found it while checking kernel peak depths in the Stage 1
   response table, not from OSSE output. Below 30 m, Vp now never drops below the column's value
   at 30 m, and ρ ramps from the column's value. When I stopped the runs, the first launch had
   finished E1 and E2 and E3 were part-way. No score had been computed and no experiment output
   had been opened. What I had looked at before the fix were nature-run diagnostics: the
   effective true gains of each filter operator. Those described the old kernels and are
   recomputed. All outputs from before the fix are set aside in `old_kernels_run1/` next to the
   run directory, and setup, nature and all experiments were rerun with the fixed kernels.
   X, Y, Z, the pass rule and the experiment list are unchanged.

2. **Exploratory analyses added after the claim failed, 2026-12-07 15:30 PST.** The scored claim
   (E3 against E2) failed with E3 worse than E2 at the qualifying points. I then added two
   analyses to find out why. Neither is part of the claim, neither changes the verdict, and both
   are labelled "exploratory" wherever they are reported.
   (a) A score of the water-table *change* since each run's own September 2025 mean (per member,
   against nature's change), with the same CRPS, points, days and bootstrap as the claim. dv/v is
   relative, so this asks whether it informs changes where it degrades the level.
   (b) Run **E3o**: E3 with the offset prior widened from sd 1e-3 to 5e-3. The operator in the
   filter measures dv/v from its own reference state (wt0), while the observations are referenced
   to nature's September mean; the offset has to absorb that difference, and a 1e-3 prior covers
   only about 0.3 m of water-table level in sediment. 5e-3 is the prior water-table spread (1 m)
   times the 4-8 Hz sediment response (0.3-0.5 % per m), set from the prior and not from any
   score. This is the decisive test of the mechanism: if the narrow offset prior made the filter
   treat dv/v as an absolute level, E3o should lose the level degradation and keep the change
   information.
   (c) Added 15:50 PST: a bootstrap over the six nearest-station clusters of the qualifying points
   instead of over points, for both the level and the change scores. 50 of the 60 qualifying
   points lie near two stations, so the claim's point bootstrap treats correlated points as
   independent. The pre-registered verdict uses the point bootstrap and is unchanged.

3. **Exploratory runs added after the pre-PR review, 2026-12-07, committed before either run
   started.** Five reviewers read the branch after the claim had failed. All five named the same
   problem: the synthetic data are referenced to nature's mean stack over September 2025, but the
   filter predicts dv/v relative to the operator's fixed reference state, so the offset has to
   absorb the gap. Two runs follow, each E3 with one change. Both are labelled exploratory and
   neither changes the verdict.
   (a) **E3r**: `DvvConfig(reference="member_window")`. Each member predicts g (H − H_ref) + o,
   where H_ref is that member's own mean stack over 2025-09-01 to 2025-09-30, the data's reference
   window. dv/v cannot be assimilated until the window has closed, so E3r starts on 2025-10-03, the
   first observation day after it, and does without the September dv/v that E3 used. That follows
   from the method; I could not avoid it without a second change. Its effective true offset is
   o_eff plus g_eff times the filter operator's September mean on nature's state.
   (b) **E3c**: the dv/v data hold the clean signal and the correlated noise only, with no thermal
   term and no storm artefact. This asks whether the non-hydrological terms in the data cause the
   failure; one reviewer pointed out that a cooling trend has the sign of recharge.
   (c) Also from the review, all in `score()`: the fair CRPS (exploratory); distance bins measured
   from each run's own well network (the E2d and E3d bins had used the primary network's
   distances); and the diagnostics quoted in `docs/dvv_operator.md`, so each number there comes
   from `scores.json`.
   (d) Corrections to this record. The times in the headings above are clock times I noted while
   working. The commits are the record: fcd606d 14:35:22 (design, X, Y, Z), d44bfb0 14:41:02
   (changes before the first run), 90c05a8 14:55:56 (item 1), 2de1a8c 15:27:41 (item 2 a and b),
   a0bbe8f 15:44:07 (item 2 c), all PST on 2026-12-07. The "−0.32 % per m in sediment at 5 m" under
   "Assimilated band" is the Stage 1 value from before the item 1 fix; the table now gives −0.298.
   The choice of band is unchanged.
