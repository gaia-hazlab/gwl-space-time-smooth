# Plan: assimilating seismic dv/v into the soil-state twin, for AGU

Draft, 2026-12-06. Written with AI assistance (Claude Code, workflow subagent) from three scoping
reports in this folder: `code_audit.md`, `data_feasibility.md` and `method.md`.
Nothing here has been run beyond what those reports measured. Tags: **[checked]** was measured or
read in this repo or on the network; **[assumed]** is an estimate or a literature value not tested
here; **[decide]** needs the PI.

Checked after the plan was written (2026-12-06): the cache file names in
`~/seis-hydro-2-sed/notebooks/data/fdsn_cache/` carry a sanitised wildcard (`STAR.BHQ` for location
`*`, channel `BH?`). The CC.PR03 file for 11 December holds BHE, BHN and BHZ at 50 Hz, so
single-station cross-component correlations up to 8 Hz are possible from the cache. Only that one
file was opened. The draft reviewer agent is `twin-seismologist.draft.md`; it is not installed in
`.claude/agents/`.

## 1. What the demo would show, and what is new

The demo is a sequential ensemble filter that takes ambient-noise dv/v, together with wells, and
updates the water table (and, if the bands allow, soil moisture) in the Rainier to Tacoma corridor
through the December 2025 atmospheric-river storm. The dv/v enters through a physical forward
operator: state, then effective stress, then Vs(z), then a band depth kernel. It does not enter
through a regression of dv/v on head.

The prior-art search found no published study that assimilated ambient-noise dv/v sequentially
into a hydrologic or groundwater model. The published work regresses dv/v on wells or soil
moisture (Clements & Denolle 2018; Kim & Lekic 2019; Mao et al. 2022; Zhang et al. 2023; Lu et al.
2025), fits a hydrologic model to dv/v once (Lecocq et al. 2017; Illien et al. 2021; Feng et al.
2026), or filters dv/v itself (Takano & Nishida 2024). The search was two web passes plus the
reference list of Denolle et al. 2025; AGU and EGU abstracts are poorly indexed, so this is
absence of evidence only. Several of these papers were read at abstract level.

What we could claim, strongest first:

1. Sequential ensemble assimilation of dv/v into a soil-water and water-table model through a
   depth-resolved physical operator. This is the one claim that may be new.
2. Joint assimilation with wells, with the value of dv/v measured at withheld wells.
3. Storm-scale timing: daily dv/v through one atmospheric river.
4. Handling of the unknown dv/v reference with an offset and a gain in the state.

Items 3 and 4 are design choices, not findings. The "very old experiment" is probably Clements &
Denolle (2018, GRL, doi:10.1029/2018GL077706, `clements2018tracking` in `docs/references.bib`),
where dv/v in the San Gabriel Valley tracked drawdown and recharge. The new step relative to that
paper is going from a proxy fitted to wells to an observation operator inside a filter.

**What the demo cannot claim with the current bands.** The audit ran the repo's own chain on
nominal parameters [checked, nominal]. In sediment, a 1 m water-table rise gives band dv/v of
−0.011, −0.034, −0.100 and −0.082 % at 0.22, 0.71, 1.41 and 2.83 Hz. A root-zone θ rise of 0.10
gives +0.001 to +0.010 %, with the wrong sign, because the kernels have no node above 5 m and see
only the added overburden. With 0.1–4 Hz, dv/v constrains the water table weakly and soil moisture
almost not at all (issue #251). Daily dv/v errors of 0.01–0.05 % are a literature range
[assumed]; if that holds, a 1 m water-table change is about 2 to 10 times the noise at
1.4–2.8 Hz, and θ is below it. Soil moisture is in the demo only if a 4–8 Hz band (or higher)
measures well in Stages 1 and 4a. I recommend framing the AGU result as water table and pore pressure
first.

**Vs(t) = Vs0 (1 + dv/v).** We assimilate dv/v, not Vs(t). Writing Vs(t) relabels the data and
adds the error in Vs0, which is tens of percent [assumed], against a signal of 0.01–1 %. Vs0(z)
goes inside the operator, where it sets the kernels and the reference stiffness. Vs(z, t) and
Vs30(t) are outputs of the posterior state, which is what the shaking hazard needs.

## 2. The observation operator

One operator, per #198a, replacing both `dvv_coupling.forward_dvv` and the scalar gains in
`dvv.py`. It runs on each ensemble member separately, so it can be nonlinear; the serial EnSRF
only needs H(x) per member.

**Inputs per member, at the station footprint:** root-zone storage S (θ = S/z over the top 1 m),
water-table depth d = wt0 − h, SWE from `snow_step`, and air temperature from the forcing. Static
per member: Vs0(z), porosity φ, van Genuchten α, n_vg and θ_r, the stress exponent n_s.

**(a) Saturation.** 0–1 m from the bucket θ. From 1 m down to d, hydrostatic equilibrium suction
s(z) = ρ_w g (d − z), then S_e(z) = [1 + (α s)^n_vg]^(−m), m = 1 − 1/n_vg. Below d, S_e = 1. This
closure is an assumption; a Richards column, when it exists, replaces it. It is also how a
2–8 Hz kernel gets water-table information from a thick vadose zone.

**(b) Effective stress** (Lu, Godt & Wu 2010 suction stress, χ = S_e):

σ′(z) = ∫₀ᶻ ρ_b g dz′ − u_w(z) + S_e(z) s(z) + ρ_w g SWE,

with ρ_b = (1 − φ) ρ_s + θ ρ_w, and u_w = ρ_w g (z − d) + Δp(z) below d. Δp is zero until MODFLOW
supplies confined head. The last term is the snow load (#248). The constant 10 kPa overburden in
`dvv_coupling.py` goes away.

**(c) Stiffness.** δln Vs(z, t) = (n_s / 2) δσ′/σ′ − ½ δρ_b/ρ_b. n_s = 1/3 (Hertz–Mindlin) or
about 1/2 (Hardin-type, sands) [assumed]; smaller in rock, value not set. Signs: wetting and a
rising water table lower σ′ and raise ρ_b, so dv/v < 0.

**(d) Band kernel.** dv/v_b(t) = ∫ K_b(z; Vs0) δln Vs(z, t) dz, with K_b normalised so that a
uniform δln Vs = ε gives dv/v_b = ε. K_b comes from codameter (`band_sensitivity_matrix`,
phase-velocity kernels via disba) on a per-station Vs0(z): the top 30 m from
`near_surface_mechanics.column_properties`, joined to a deeper profile. Two things must be fixed
first (#247): the kernels are not normalised (ΣG = 0.951, −0.152, 0.445, 0.663 for the four
current bands [checked]; the issue reports 0.46 for the first band, unresolved), and the depth
grid has its first node at 5 m with dz = 10 m, so nothing samples the root zone. The coda mix
K = a K_surf + (1 − a) K_body (Obermann et al. 2013, 2016) is a perturbed parameter; a is poorly
constrained.

**(e) Stack smoothing.** An N-day moving stack measures the stack-weighted mean of the state:
d_b(t) = Σ w_N(t − t′) dv/v_b(t′). The operator keeps the last N days of each member's (S, h)
or a running mean. Without this the operator is wrong for any stack longer than the response
time.

**(f) Full observation equation**, per station s and band b:

d_{s,b}(t) = g_s · H_b(x(t)) + o_{s,b} + c_T,s · T_lag(t) + ε_{s,b}(t).

- o_{s,b}: reference offset, unknown by construction.
- g_s: one amplitude gain per station. It absorbs errors in n_s, Vs0 and β.
- c_T,s · T_lag: thermoelastic term, a lagged air temperature as in Lecocq et al. (2017).
- ε: measurement error, correlated in time (Section 2.2).

**Lateral support.** Start with single-station auto- and cross-component correlations and a
footprint of the station's own cell plus neighbours within one localisation radius. Pair kernels
from `dvv_sensitivity.pair_kernel` come later; their edge normalisation (#168) and the
unconverged quadrature (n_quad = 24 gives 15–40 % peak error, pinned in
`tests/test_dvv_sensitivity.py:403`) are open.

### 2.1 Reference handling

Recommended: put o_{s,b} and g_s in the state (augmentation; Moradkhani et al. 2005 for
parameters, Dee & da Silva 1998 for bias). This keeps the amplitude information, which is the
reason to add dv/v. It needs a spin-up; the filter window starts 2025-09-01, giving about three
months before the storm. Two fallbacks, both cheap to run as comparisons:

- `rescale_to_model`, as for SMAP and wells now. Simplest, but it matches dv/v variance to the
  open loop, so dv/v can correct timing and not amplitude.
- Increments d(t) − d(t − Δ) through H(x_t) − H(x_{t−Δ}). Removes o exactly, doubles the white
  variance and makes consecutive errors correlated. Useful for the pre-storm to post-storm drop.

Absolute water-table level still comes from wells, through the well-based wt0 the PI approved.

### 2.2 Error model

- Per sample: Weaver et al. (2011) bound from the correlation coefficient, plus the processing
  ensemble over coda windows and reference epochs. Both exist in `processing_ensemble_dvv`. The
  Weaver bound ignores source changes and is a floor.
- Time: errors from an N-day stack are correlated over about N days (#239). The filter updates
  one scalar at a time with white R. Assimilate one sample per stack length (thinning). Do not
  assimilate overlapping daily samples as independent; for a 5-day stack that over-weights dv/v
  about 5 times.
- Bands: bands at one station share the source and the reference, so they are correlated (#164).
  First version: one band per station in the update, the others held back as checks. Later: a
  per-station cross-band covariance from the processing ensemble, decorrelated before the update.
- Operator error: spread in n_s, Vs0, a and α across members, so it shows up in the ensemble
  spread of H(x) and not only in R.

### 2.3 Parameters

| Parameter | Source | Uncertainty |
|---|---|---|
| Vs0(z) | `near_surface_mechanics` top 30 m + deeper PNW profile | tens of % [assumed] |
| n_s | Hertz–Mindlin 1/3 to Hardin 1/2; rock lower | factor ≥ 1.5; rock value not set |
| α, n_vg | SOLUS texture via `coupling_envelope` | α within a factor 2–3 [assumed] |
| φ, ρ_s | SOLUS | modest; SOLUS φ median 0.63 exceeds critical porosity (audit) |
| a (coda mix) | Obermann et al. | poorly constrained |
| o_{s,b}, g_s | estimated in the state | unknown at start |
| c_T,s, lag | fitted pre-storm or in the state | site-specific |

Prior on g_s: from the OSSE spread, or from the California dataset (Stage 5).

## 3. Staged work

### Stage 1. Kernels and operator (#247, reduced #198a)

- **Inputs:** codameter 0.1.0 (installed); `near_surface_mechanics.column_properties`; station
  coordinates from `stations_corridor.csv`; SOLUS and lithology layers already used by the twin.
- **Code:** `src/models/hydroseismic_operator.py` (class `HydroSeismicObservationOperator`:
  per-station Vs0(z), frozen normalised kernels, steps (a)–(e)); bands 1–2, 2–4 and 4–8 Hz added
  to `DEFAULT_BANDS` usage; a depth grid with nodes in the top 5 m.
- **Tests:** `tests/test_hydroseismic_operator.py`: uniform ε gives dv/v_b = ε in every band;
  finite-difference check of K_b against a direct disba run with perturbed Vs(z) (#247); signs
  (water table up gives dv/v < 0; snow load gives dv/v > 0); the water-table response in sediment
  lands in the range the audit probe found (about 0.08–0.10 % per m at 1.4–2.8 Hz) or the
  difference is explained.
- **Compute:** kernel build 14.6 s per profile for 4 bands [checked]; about 15 min once for 51
  stations [assumed linear scaling]. Kernels are frozen to disk.
- **Done when:** the tests pass, and a table of band response per metre of water table and per
  0.1 of θ, for each lithology, is written down and reviewed by the seismologist and
  hydrogeologist agents. That table decides whether θ stays in the demo.

### Stage 2. Filter hook

- **Code:** in `src/models/soil_state_enkf.py`: `Obs` gains `weights` and `band`; `predict`
  dispatches `var == "dvv"` to the operator (and the silent fallback to wt_depth at line 299
  becomes an error); `cfg.loc_c_m` and `cfg.update_vars` get a `dvv` entry (update h, plus S only
  if Stage 1 says θ is observable); `_rtps` and `_clip` accept extra state names for o, g and c_T;
  a per-member history buffer for the stack operator.
- **Tests:** `tests/test_soil_state_enkf_dvv.py`: a linear-Gaussian case with an analytic
  posterior (a linearised operator, 1 cell, large ensemble); o and g recovered in a synthetic
  with a known offset and gain; a thinned, correlated-error series gives normalised innovation
  variance near 1.
- **Compute:** minutes.
- **Done when:** the existing 9 filter tests and the new ones pass, and a run with dv/v
  observations switched off reproduces the current `cal2025_nosmap` output bit for bit.

### Stage 3. Twin experiment (OSSE), per #249

- **Nature run:** a model the filter does not use. Minimum: n_s = 1/2 in nature against 1/3 in
  the filter, a different Vs0(z), and bucket parameters drawn outside the ensemble spread.
  Better: a Richards column or MODFLOW head when they exist. An identical twin inflates the gain;
  Hinnell et al. (2010) and Camporese et al. (2015) show coupled methods degrade under structural
  error.
- **Synthetic dv/v:** from the nature run through the full operator, at the 51 corridor velocity
  stations (and the lowland accelerometers), with Weaver errors from correlation coefficients
  measured on the December cache (Stage 4 first step), 3-day correlated stack errors, an injected
  thermal term and an injected source-change artefact during the storm.
- **Experiments:** open loop; wells only; wells + dv/v; dv/v only; wells + dv/v with rescaling
  against wells + dv/v with augmented offset.
- **Metrics:** water-table RMSE and CRPS at withheld wells, plotted against distance to the
  nearest assimilated well and to the nearest station; spread-skill ratio; θ error at withheld
  probes; innovation mean (must be nonzero when nature ≠ prior).
- **Claim to test, fixed before running:** wells + dv/v beats wells only at withheld wells more
  than X km from any assimilated well and less than Y km from a station, by more than Z in CRPS.
  X, Y, Z are set by the PI before the run [decide].
- **Also show:** the gain under a mis-specified operator (wrong n_s, wrong Vs0). If the gain goes
  negative there, that is a result for the poster.
- **Code:** `scripts/osse_dvv.py`, `scripts/osse_dvv_figures.py`. Every figure caption says
  "synthetic OSSE".
- **Compute:** the filter has 16 members on a daily step; I did not measure a full-window run
  time. Five experiments plus two mis-specified variants is seven runs.
- **Done when:** the pre-registered claim is evaluated, pass or fail, and the result is in
  `docs/soil_state_reanalysis.md`.

### Stage 4. Real stations, December 2025

**4a. Measure dv/v.**

- **Inputs:** the December cache in `~/seis-hydro-2-sed/notebooks/data/fdsn_cache/` (9.3 GB: 29 CC
  stations plus UW.BHW, 2025-12-01 to 12-23) [checked]; backfill from open EarthScope FDSN
  dataselect, which served UW and CC without credentials [checked]. The S3 route in
  `fetch_seismic.py` is not needed.
- **Code:** `src/data/ncf_builder.py` (miniSEED reading, gap handling, 30-min windows, daily and
  6 h stacks of single-station cross-component and autocorrelations; none of this exists now);
  `scripts/fetch_corridor_noise.py`, which streams: download a day, correlate, keep the
  correlations, delete the raw data; `scripts/measure_corridor_dvv.py` (stretching per band,
  Weaver σ, correlation coefficient, spectral centroid and bandwidth per day as covariates).
- **Tests:** `tests/test_ncf_builder.py` on a short real file: symmetric autocorrelation, a
  known stretch recovered after the full pipeline.
- **Compute and disk:** S1 scenario (51 velocity stations, 2025-11-01 to 2026-01-31) is about
  88 GB to download (9 GB cached) and about 13 CPU-h; under 30 min of compute on 40 cores and
  1.6 h of download at the measured 15 MB/s. The full filter window (S2, 303 days) is about
  289 GB and 43 CPU-h. `/home` has 36 GB free and is 98 % full [checked], so the raw data must
  stream through `/` (139 GB free) or scratch.
- **Done when:** per-station dv/v series with σ exist for the storm, a quality gate on the
  correlation coefficient is applied and its pass rate is reported, and dv/v is plotted next to
  river seismic power at PR01–PR05 (`CC.PR03_2.0-8.0Hz_timeseries.csv` exists) and next to the
  spectral centroid.

**4b. Assimilate.**

Two panels, because the seismometers and the wells are in different places [checked]:

- **Rainier and Puyallup.** CC stations 52–96 km from the nearest continuous well. No well
  validation is possible here. What it can show: innovations through the storm (observed,
  prior, posterior dv/v), water-table increments where there are no wells, and consistency with
  gauge recession at PR01–PR03 (0.19–1.9 km from gauge 12092000).
- **Lowland, with wells.** The only place where dv/v and a measured 2025–26 water table overlap:
  UW.WILA 1.1 km from a continuous well, UW.MPL 3.9, NP.7030 4.9, UW.NMDY 7.6, UW.KNEL 9.7,
  UW.HICC 9.8, all accelerometers, all probed 3 of 3 days. Unprobed and closer: UW.BNG, KCAM,
  SLA, GTWN, BSFP (0.21–0.72 km), and UW.SP2 (HH, 4.5 km). Validation: withhold the nearby wells.
  Whether strong-motion sensors resolve 2–8 Hz ambient noise well enough for dv/v is untested.

- **Code:** `scripts/run_soil_state_enkf.py` gains a dv/v stream; `scripts/dvv_storm_figures.py`.
- **Done when:** the storm run is scored at withheld wells in the lowland panel, and the source
  change test below has a stated outcome.

**Falsifiable predictions for the real case:** dv/v drops during the storm with the higher band
first, and recovers over days to weeks, not months. If the drop tracks noise power and spectral
centroid rather than the timing of the hydrologic response, we report that instead.

### Stage 5 (optional). California, from `~/FORECASTING_DV`

674 station CSVs, 2–4 Hz, daily samples of 90-day stacks, 1999-07-20 to 2021-02-18, latitude
31.9–44.0° N, no WA, UW or CC stations [checked]. It cannot resolve a storm and cannot serve the
corridor. Two uses:

- A prior on the gain g_s: fit dv/v against nearby well heads to get a distribution of observed
  per-metre sensitivity. The LA basin has 43 CI stations, 40 with at least 2,000 days. NWIS has
  only one daily groundwater site there (Santa Monica, nested, 2020-01-09 to 2022-01-23, about
  2 km from CI.SMF2), overlapping dv/v for 13 months, plus 22 field-visit wells with at least 40
  readings. The 2018 paper may have used non-USGS well records [assumed]; if the group still has
  them, this stage becomes worth doing.
- A separate multi-year panel, "dv/v as a groundwater observation, 20 years", with no claim about
  the corridor.

Code: `scripts/california_dvv_gain_prior.py`. Compute: minutes (94 MB of CSV).

## 4. Risks, and what would kill the result

1. **The storm changes the noise source.** Rivers in flood, rain and wind raise 2–8 Hz noise,
   and stretching on a changing spectrum gives spurious dv/v (Zhan, Tsai & Clayton 2013). This
   can fake exactly the result we want. Kill test: the dv/v drop follows river power and spectral
   centroid in time, or appears equally on rock and sediment stations.
2. **Signal below noise.** Predicted water-table signal of 0.01–0.1 % per m against an assumed
   0.01–0.05 % daily error. If the measured σ at 2–4 and 4–8 Hz exceeds the predicted storm
   response, the OSSE will show no gain, and the real case should not be shown as assimilation.
3. **Operator mis-specification.** n_s, Vs0 and the kernel normalisation (one current band sums
   to −0.152) can each change the predicted dv/v by a factor of order one. Kill test: the gain in
   Stage 3 disappears or reverses under the mis-specified operator.
4. **Validation geometry.** Only accelerometers sit near continuous wells. If they fail the
   quality gate, there is no real-data validation of the water table, and the real case becomes
   a demonstration of innovations, not of skill.
5. **Reference and spin-up.** CRYS, GRWR, SUNT, LONR and PALI have channel epochs starting
   Sept–Oct 2025 and may lack a pre-storm reference. LONE was replaced by LONR.
6. **Snow, freeze and thermal terms** on the Rainier flanks. The snow load is in the operator;
   freeze–thaw is not. Option: exclude stations above the snow line for the AGU case.
7. **Time step.** The filter is daily; the hazard target is hourly. dv/v at 6–12 h is possible
   with larger errors [assumed]; hourly dv/v is not realistic at these bands.
8. **Disk.** `/home` is 98 % full. A non-streaming download fails partway.
9. **Novelty.** The prior-art search was not exhaustive for 2025–26 conference abstracts.
10. **Competing work.** The handoff puts MODFLOW and the Richards slope column in the week of
    7 December and dv/v after them. Moving dv/v forward delays those.

## 5. Decisions for the PI

1. **Which AGU, and what deliverable.** I believe the 2026 Fall Meeting runs 7–11 December 2026,
   which would be this week [assumed, not checked]. If so, only Stage 1 and a first look at the
   December cache could be ready, as a feasibility slide. If the target is 2027, all stages fit.
   Poster, talk or iPoster?
2. **Claim scope.** Accept that the demo is about the water table and pore pressure, with soil
   moisture only if 4–8 Hz passes Stage 1 and Stage 4a?
3. **Stations and bands.** Proposed: the 29 cached CC stations plus the lowland accelerometers
   near wells; bands 1–2, 2–4 and 4–8 Hz; single-station correlations, with the 7 pairs within
   2 km as a check. Add the inter-station pairs later or not at all?
4. **Reference handling.** Augmented offset and gain (recommended), with rescaling as the
   comparison?
5. **OSSE thresholds.** Set X, Y and Z of the Stage 3 claim before the run.
6. **The old dataset.** Use `~/FORECASTING_DV` for a gain prior or a separate California panel,
   or skip it? Does the group still have the well records behind Clements & Denolle (2018)?
7. **Storage.** Where may 90–290 GB of raw data stream through: `/`, scratch, or elsewhere?
8. **Order of work.** Does dv/v go before or after the MODFLOW corridor model and the Richards
   column planned for the week of 7 December?
9. **Prior art.** Do you or collaborators know of an unpublished EnKF or particle-filter dv/v
   result we should cite or compare with?

AI assistance: this plan was drafted by Claude (Claude Code workflow subagent) from AI-written
scoping reports. Numbers tagged [checked] were measured by those agents in this session; the
rest are estimates or literature values.
