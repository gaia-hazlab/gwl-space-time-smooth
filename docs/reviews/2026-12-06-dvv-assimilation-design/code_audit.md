# Code audit: what exists and what is missing to assimilate dv/v in the soil-state EnKF

Repo: /home/mdenolle/gwl-space-time-smooth, branch use-cases-x300 (HEAD eb5d202). Audit date 2026-12-06.
Written by a Claude Code subagent (AI-assisted). No tracked file was edited. The probes cited below
(`chain.py`, `kern.py`) are short scripts run locally against eb5d202 and not committed. Each one
builds the kernels with `band_sensitivity_matrix` on `dvv.pnw_velocity_profile(400.0)`.

Tags: **[checked]** = I ran code or read the line; **[assumed]** = inferred, not run.

## 0. Summary

- The repo has a full dv/v *measurement* chain (correlation, stretching, codameter error model,
  depth inversion) and two *forward* operators (a 2-band scalar coupling and a 0-30 m Vs(z) column).
  None of it is connected to the filter. `SoilStateEnKF` knows two observation variables, `theta`
  and `wt_depth`, both as unweighted cell means. [checked]
- Every dv/v number in the repo is synthetic. `data/processed/dvv_summary.json` comes from
  `old/notebooks/make_dvv_figures.py` on a synthetic NCF series; only the station count (74) is
  real metadata. No waveforms, NCFs or dv/v series are cached anywhere in the repo. [checked]
- codameter 0.1.0 and seisfetch are installed in the pixi env. All 38 tests in `test_dvv.py`,
  `test_dvv_sensitivity.py` and `test_soil_state_enkf.py` pass with no skips (68 s). [checked]
- Physics gap measured with a probe: on the repo's `pnw_velocity_profile(400)` the 0.1-4 Hz band
  kernels have only 3 nodes in the top 30 m (5, 15, 25 m), and the 2.83 Hz band puts 10% of |G| there.
  A 1 m water-table rise in a sediment column (nominal MATERIALS) gives a band dv/v of -0.01% to -0.10%;
  a root-zone theta rise of 0.10 gives **+**0.001% to +0.010%, the wrong sign for "wetter = slower",
  because the kernel never samples the top 1 m and sees only the added overburden at 5 m and below.
  With these bands, dv/v constrains the water table weakly and soil moisture essentially not at all
  (this is issue #251's point). [checked, nominal parameters]
- 77 UW + CC stations with BHZ/HHZ/EHZ/HNZ/ENZ channels were open in Sep 2025-Jan 2026 inside the
  corridor box (44 UW, 33 CC, incl. CC.PR01-PR05). [checked, public fdsnws-station request]

## 1. dv/v modules

### 1.1 `src/models/dvv.py` (517 lines)

| Lines | Function | What it does | Status | Tested |
|---|---|---|---|---|
| 42 | `DEFAULT_BANDS` | (0.1-0.5, 0.5-1, 1-2, 2-4) Hz; centres 0.224, 0.707, 1.414, 2.828 Hz | constant | - |
| 45 | `peak_depth_km` | L = Vs/(3f) | real | `test_peak_depth_relation` |
| 52-69 | `K_SAT`, `S_MATERIAL_THETA=-1.0`, `KERNEL_FRACTION_TOP1M=0.08`, `S_THETA_BAND=-0.08` | scalar petrophysical gains, labelled "calibration-pending" | nominal, no source | indirectly |
| 72, 81 | `dvv_to_wtd_change`, `dvv_to_theta_change` | linear inverse dv/v -> Δwtd (÷K_SAT), Δθ (÷S_THETA) | real, scalar | `test_dvv_to_state_conversions_and_signs` |
| 99 | `preprocess` | detrend, taper, bandpass, running-abs-mean or one-bit, whitening | real | not directly |
| 128 | `cross_correlate` | FFT cross-correlation, ±maxlag | real | `test_cross_correlate_shapes_and_symmetry` |
| 145 | `stretching_dvv` | grid stretching + parabolic refinement, returns (dv/v, cc) | real | `test_stretching_recovers_known_dvv` (synthetic) |
| 185, 196 | `BandedDvv`, `measure_banded_dvv` | per-band stretching of an NCF series vs one reference | real | via synthetic tests |
| 235 | `processing_ensemble_dvv` | sweeps 4 coda windows x reference epochs; Weaver σ from cc; codameter `processing_ensemble`; Cd = `temporal_error_covariance(corr_length_days=3.0, common_mode)` + methodological cov (line 277) | real, **needs codameter** | `test_processing_ensemble_covariance_exceeds_weaver_floor` |
| 284 | `pnw_velocity_profile` | 4-layer generic PNW model, top layer = Vs30 (50 m soft layer over 0.8, 2.2, 3.4 km/s) | generic, not site | used in tests |
| 305 | `separate_depth` | codameter `band_sensitivity_matrix` + `invert_depth_profile`, splits posterior at water table; diagonal band cov per epoch | real, **needs codameter** | `test_depth_separation_orders_and_splits_at_water_table` |
| 350 | `invert_states_from_bands` | same, with prebuilt kernels; returns shallow/deep/top-30 m mean and RMS σ | real, **needs codameter** | `test_invert_states_from_bands_carries_measurement_error` |
| 394-498 | `synthetic_depth_time_truth`, `forward_banded_dvv` (G @ m), `synthesize_banded_ncfs`, `synthetic_station_dvv` | synthetic truth and OSSE helpers | synthetic | `test_synthetic_depth_time_low_slow_high_fast` |
| 499, 509 | `top_layer_mean_dvv`, `dvv_to_vs30_change` | top-30 m mean, unit sensitivity to Vs30 | real, trivial | `test_top_layer_mean_and_vs30_conversion` |

Notes:
- No stub functions in `dvv.py`. Section 4 of the docstring ("forcing attribution, `run_workflow`",
  dvv.py:22-23) has **no code**: nothing in the repo calls codameter's temperature/precip decomposition. [checked]
- `forward_banded_dvv` (dvv.py:430) assumes area-normalised kernels; they are not (section 3.2).
- `tests/test_dvv.py:87 test_register_inter_is_safe` tests a font helper, not dv/v.
- Docstrings point to `notebooks/make_dvv_figures.py` (dvv.py, fetch_seismic.py:25); the script now
  lives in `old/notebooks/`.

Depends on codameter: `processing_ensemble_dvv`, `pnw_velocity_profile`, `separate_depth`,
`invert_states_from_bands`, and the test kernels. Imports checked: `codameter.uq_measurement`
(`processing_ensemble`, `temporal_error_covariance`, `weaver_stretching_error`),
`codameter.uq_depth` (`band_sensitivity_matrix`, `invert_depth_profile`),
`codameter.kernels.velocity_models.make_fine_model`, `codameter.kernels.disba_wrapper`. Location:
`.pixi/envs/default/lib/python3.11/site-packages/codameter/`, version 0.1.0. Kernel build for 4 bands
on `pnw_velocity_profile(400)`: 14.6 s. `DepthKernels` exposes `G, depths_km, frequencies_hz,
peak_depths_km, phase_velocity_kms` (so phase-velocity kernels, see #247). [checked]

### 1.2 `src/models/dvv_coupling.py` (146 lines)

- `K_SAT = 5e-4` dv/v per metre of head (line 50); `SIGMA0 = 10 kPa` constant overburden (line 48);
  `G_REF = 75 MPa`, `N_EXP = 1/3`. All nominal, "calibration-pending".
- `coupling_envelope` (64): van Genuchten α, n from sand/clay by heuristic.
- `_vs_vadose` (80): Hertz-Mindlin + vG suction, one layer, constant overburden.
- `saturated_dvv` (98), `forward_dvv` (109): states -> two numbers per cell, `dvv_low = K_SAT·Δwtd`,
  `dvv_high` = vadose Vs change vs `theta_ref`. No depth, no kernel, no band.
- `invert_dvv` (126): analytic head + lookup θ. #198 says it must not feed the filter.
- Docstring line 30: "STATUS: demonstrative".
- Used by `forecast.py:48,184-190` (with `hysteresis.vadose_dvv_hysteretic`) and by
  `near_surface_mechanics.py:58` for constants. Tested indirectly via `test_dvv_to_state_conversions_and_signs`
  and the forecast tests [assumed for forecast tests; not opened].

### 1.3 `src/models/dvv_sensitivity.py` (210 lines)

- `pair_kernel` (95): 2-D diffusion Pacheco-Snieder kernel per station pair, midpoint quadrature
  (n_quad=24), normalised to sum 1 **over the grid** (lines 135-137), so edge pairs are upweighted.
- `single_station_kernel` (140), `network_sensitivity` (159), `sensitivity_to_sigma` (198).
- Defaults D = 8 km²/s, t_lapse = 10 s (lines 81-82), "near-surface", not fitted.
- 19 tests. `test_default_n_quad_is_NOT_converged_and_diverges_on_station_cells`
  (test_dvv_sensitivity.py:403) pins two known defects: n_quad=24 gives ~15-40% peak error, and
  cells on a station diverge logarithmically.
- Used only by `scripts/bench_prior_operator.py` and `observability.py`; not by the filter.

### 1.4 `src/models/near_surface_mechanics.py` (266 lines) -- the closest thing to a Vs(z) operator

Not on the task's list, but it is the depth-resolved forward model. `column_properties`
(lines 179-227) maps (root-zone θ, water-table depth) per cell to Vs, Vp, ρ, p' on 0-30 m layers
(0.5 m to 5 m, 1 m below), with suction stress, Hertz-Mindlin/Hardin, Gassmann + Brie, and lithology
classes; `anchor` (230) scales G to a static Vs30. It stops at 30 m and all MATERIALS are "NOMINAL
and PROVISIONAL" (docstring). Nothing joins it to the codameter kernels. [checked]

### 1.5 `src/models/soil_mechanics.py`

`estimate_mechanics` (56-67) raises `NotImplementedError`. Scaffold only (issue #250). [checked]

### 1.6 `src/data/fetch_seismic.py` (200 lines)

- `fetch_inventory` (53): open fdsnws-station via seisfetch, parquet cache, client-side bbox
  `PUGET_CASCADES_BBOX`. Channels `BHZ,HHZ,EHZ,HNZ` (line 44); ENZ is not in the list.
- `fetch_waveforms` (109): one miniSEED per station-day; backend `UW -> s3_auth` (EarthScope S3,
  credentials), `CC -> fdsn` (open) (line 46).
- No tests. `data/cache/seismic/`, `data/processed/seismic_stations.parquet` and
  `seismic_provenance.json` do **not exist**: it has not been run on this checkout. [checked]
- I did not test the S3 credential path (rule: no secrets). The open FDSN path works for metadata
  (section 0). Whether UW waveforms come from open FDSN as a fallback is [assumed] (IRIS/EarthScope
  fdsnws-dataselect normally serves UW openly).
- Missing downstream: no script turns cached day files into daily NCFs, stacks, or banded dv/v
  per pair. `dvv.preprocess`/`cross_correlate` work on 1-D arrays only; there is no miniSEED
  reader, response removal, gap handling, or sub-daily windowing.

### 1.7 `data/processed/dvv_summary.json` -- synthetic

Produced by `old/notebooks/make_dvv_figures.py:208-240` (`main`), commit history a995bd1 -> abcf8ff
(July 2026); the file is tracked, dated Jul 19. [checked]
- `n_stations: 74` = count of the live UW+CC inventory over `PUGET_CASCADES_BBOX` (larger than the
  corridor). Real metadata.
- `bands_hz`, `peak_depths_km` [2.55, 0.545, 0.135, 0.045] = codameter kernel peaks on the generic
  `pnw_velocity_profile(400)`. I reproduced these four values exactly. 2.55 km is the **bottom of
  the kernel depth grid**, not a physical peak.
- `water_table_km: 0.03` = the synthetic default.
- `soil_moisture_dvv`, `wtd_relative_dvv` and their σ: depth-separated posterior from a
  **synthetic** NCF series (`_synthetic`, line 49, `synthetic_depth_time_truth`).
- `assimilation.wtd_sigma_reduction 0.53`, `theta_sigma_reduction 0.91`: from
  `make_assimilation_figure` (142-205), which invents per-station dv/v as a lon/lat gradient plus noise
  (lines 162-166) and runs `anchor.assimilate_points` (a static OI), not the EnKF.
So: real station coordinates, synthetic dv/v, synthetic assimilation. The handoff's "sensitivity
peaks from 45 m to 2.5 km" (soil_state_handoff.md:292) refers to this generic profile.

## 2. The EnKF, `src/models/soil_state_enkf.py` (378 lines)

**State** (per member, on the (ny, nx) grid): `S` root-zone storage (θ = S/z, line 291), `h`
water-table rise relative to the baseline `wt0` (wt_depth = wt0 - h, line 295), `swe` (forecast only,
never updated). Parameters `Sfc, drain_step, specific_yield, gw_recess` are perturbed per member
(217-244) but not in the state. [checked]

**Time stepping**: `forecast(precip, tmean, pet, dt_days=1.0)` (256) perturbs forcing (AR(1), tau 3 d,
25 km correlation), runs `snow_step` then `water_budget_step` per member in threads. The driver
`scripts/run_soil_state_enkf.py:88-110` calls forecast then assimilate once per day. The step is
daily; `dt_days` is passed to `snow_step` but `water_budget_step` takes its dt from `budget_constants`
(run script line 77-79, dt_days=1.0).

**Observation interface**: `Obs` dataclass (127-137): `kind` ('insitu','smap','well'), `var`
('theta' or 'wt_depth'), `value`, `sigma`, `cells` (flat indices), `x, y` (EPSG:5070), `site`.
`predict` (297-300) returns, per member, `nanmean` over `cells` of θ or wt_depth. Note: any `var`
other than "theta" silently falls back to wt_depth (line 299).

**Analysis**: `assimilate` (317-357): serial square-root EnKF (Whitaker & Hamill 2002), one scalar
observation at a time, R = σ² (diagonal, white), gross-error check at 5σ (332), Gaspari-Cohn
localisation in a square window of radius 2c around the point (x, y) (`_window`, 303-315),
`loc_c_m` per kind (insitu 15 km, smap 10 km, well 5 km, line 181), `update_vars` per kind (insitu
and smap update S only; wells S and h, line 183). RTPS α = 0.5 after the day (359-369) and clipping to
[Swp, Ssat] and wt_depth ≥ 0 (371-378). Both `_rtps` and `_clip` hard-code ("S", "h").

**Observations used now**: in situ θ, SMAP θ (footprint mean), wells (depth-to-water). All are
rescaled to the open-loop model's mean and std per site (`rescale_to_model`, 153-171; driver
`rescale_all`, 173), so the filter corrects anomalies only. σ in obs units: insitu 0.03, smap 0.04,
well 0.25 m (run script line 54), times the rescaling factor.

**Tests** (`tests/test_soil_state_enkf.py`, 9 tests): stepping equivalence, Gaspari-Cohn shape,
rescaling, filter beats open loop on unobserved cells, single obs equals Kalman, parameter spread,
physical bounds. No dv/v test.

**How a dv/v observation would plug in** (what the code requires, not a design):
1. `Obs` needs a weight vector (kernel weights over `cells`) and a band id; `predict` needs a
   dispatch on `var` (e.g. 'dvv') that calls a nonlinear operator member by member. The EnSRF only
   needs H(x) per member, so a nonlinear operator fits without linearising.
2. `cfg.loc_c_m` and `cfg.update_vars` need a 'dvv' kind entry (else `KeyError`, lines 336, 342).
3. `_window` localises around a point. A pair kernel is elongated; options are the pair midpoint
   with c ≥ half the separation, or localising by the kernel weight itself. Not implemented.
4. dv/v is relative: the operator must return the member's Vs change against its own state over
   the stretching-reference window. The filter keeps no history, so the reference state (or Vs_ref
   per member) has to be stored, or the obs rescaled to the model as for wells (`rescale_to_model`).
   #198 asks for "anomalies against the model state over the stretching reference window".
5. Bias states (AR(1) thermal/snow-load terms, #198 addendum, #248) need state augmentation;
   `_rtps`/`_clip` and `update_vars` would have to accept extra state names.
6. Correlated errors (#164, #239) do not fit a serial scalar update: R is σ² per obs. Options are
   R inflation, thinning to the 3-day Cd correlation length, or pre-whitening per batch.
7. Wells and the vadose store differ in time scale; the filter is daily, the storm signal is
   hourly-to-daily. Daily dv/v (or 6-12 h) is the natural cadence; 90-day stacks (the old CA dataset)
   cannot resolve a storm.

## 3. Forward-operator chain and its gaps

### 3.1 What exists, end to end

```
filter state (S, h) per cell
  -> θ_root = S/z, wt_depth = wt0 - h                          soil_state_enkf.py:290-295
  -> Vs(z) on 0-30 m per cell (nominal rock physics, anchored)  near_surface_mechanics.column_properties
  -> [missing join] ΔVs/Vs(z) on the kernel depth grid
  -> band dv/v = G_b @ m(z)                                     dvv.forward_banded_dvv (codameter kernels)
  -> [missing] lateral average over the pair kernel             dvv_sensitivity.pair_kernel
```
A second, older shortcut (`dvv_coupling.forward_dvv`, `forecast.py:177-195`) gives two numbers per
cell (`dvv_low = K_SAT·Δwtd`, `dvv_high` = one-layer vadose) with no kernel. #198 asks for one
operator to replace both.

### 3.2 Gaps, with what I measured

**Per-band depth kernels from Vs0(z).** Built only on the generic `pnw_velocity_profile(400)`
(dvv.py:284). Probe on that profile [checked]:

| fc (Hz) | ΣG | neg. share of \|G\| | \|G\| share in top 30 m | peak depth |
|---|---|---|---|---|
| 0.224 | 0.951 | 0.02 | 0.008 | 2.55 km (grid edge) |
| 0.707 | -0.152 | 0.58 | 0.021 | 545 m |
| 1.414 | 0.445 | 0.28 | 0.050 | 135 m |
| 2.828 | 0.663 | 0.17 | 0.101 | 45 m |

Depth grid: 256 nodes, 5 m to 2.55 km, dz = 10 m; three nodes in the top 30 m (5, 15, 25 m), none
in the root zone. The ΣG values match #247 for three bands; for 0.224 Hz I get 0.951, the issue
reports 0.46 (grid or version difference, not resolved). A uniform +1% ΔVs/Vs predicts -0.15% at
0.71 Hz. Nothing in the repo uses a site Vs0(z) (SVM, rainier3d, a local inversion); #198 notes
rainier3d does not resolve the top 300 m.

**State -> band magnitude** (probe `chain.py`, sediment lithology 0 and rock 1, soil 1.5 m,
θ_sat 0.45, θ_wp 0.10, sand 40, clay 20, ΔVs/Vs set to zero below 30 m) [checked, nominal]:

| perturbation | ΔVs30/Vs30 | band dv/v 0.22 / 0.71 / 1.41 / 2.83 Hz |
|---|---|---|
| lith 0, WT 5 -> 4 m | -1.19% | -0.011 / -0.034 / -0.100 / -0.082 % |
| lith 0, θ 0.25 -> 0.35 | -0.35% | +0.001 / +0.004 / +0.010 / +0.010 % |
| lith 1, WT 5 -> 4 m | -0.30% | -0.002 / -0.007 / -0.021 / -0.015 % |
| lith 1, θ 0.25 -> 0.35 | -1.09% | +0.000 / +0.001 / +0.002 / +0.002 % |

The water-table response at 1.4-2.8 Hz (~0.08-0.10%/m in sediment) is the same order as K_SAT
(0.05%/m). The θ response has the opposite sign to Vs30 because the kernels skip the top 1 m and see
only the heavier overburden below. Whether ±0.01% is detectable depends on the Weaver σ of real
data; for daily stacks at these bands it is often 0.01-0.05% [assumed, literature range, not measured
here]. This is the quantitative case for #251: soil moisture needs >4 Hz bands (or nodes/DAS), and
the 0-30 m column must be extended below 30 m (or the kernel restricted to it) before G @ m is
meaningful.

**Per-station-pair spatial support.** `pair_kernel` exists but is not wired; the filter has no
weighted-footprint observation. Edge renormalisation (dvv_sensitivity.py:135-137, #168) and the
unconverged quadrature (test at test_dvv_sensitivity.py:403) are open. For a first AGU demo,
single-station autocorrelation (one cell neighbourhood) avoids most of this [assumed design choice].

**Relative-only dv/v.** Handled today only by (a) `rescale_to_model` for other streams, and (b) the
stretching reference being one epoch (`ref_indices=(0,)`, dvv.py:236). There is no reference-window
bookkeeping in the filter and no per-member reference Vs. Absolute water-table information must come
from wells (the user approved a well-based wt0).

**Temperature and loading confounders.** Not implemented anywhere (#248). The forcing the filter
already reads (tmean, SWE from `snow_step`) would drive a thermoelastic and a snow-load term; neither
exists. Atmospheric pressure is not in the forcing.

**Error model.** Weaver bound + processing ensemble + 3-day temporal Cd exist in
`processing_ensemble_dvv` (codameter). The filter cannot use a full Cd (serial scalar, white R).
The observability solvers hard-code `np.diag(nv)` (observability.py:1115, 1160, 1214, 1256), which is
#164(a). No cross-pair/shared-station covariance (#164b). Operator (petrophysical) uncertainty is not
in R and K_SAT/S_THETA are not ensemble parameters (#198 addendum, ex-#165).

## 4. GitHub issues (read with `gh issue view`, 2026-12-06; all OPEN)

| # | Title (short) | Asks | Done in code |
|---|---|---|---|
| 198 | P0: one depth-resolved hydromechanical operator | 198a: `HydroSeismicObservationOperator` owning all constants: σ'(z), Vs0(z) with provenance, ΔVs(z,t), frozen band kernels, harmonic Vs30; units/sign table, head-perturbation test, uniform-ε test, FD Jacobian check, remove duplicate constants. 198b: hysteretic mode. 198c: DA through the operator, truth ≠ prior. Addendum: only the forward operator enters the filter; anomalies vs the reference window; AR(1) bias state; k_sat and HM exponent in the parameter ensemble. Blocked by #187, #247. | Not started. `near_surface_mechanics.column_properties` covers σ'(z) and Vs(z) to 30 m; no class named `HydroSeismicObservationOperator` exists. Constants still duplicated (`notebooks/make_twin_gif.py:77` per the issue). |
| 247 | Kernel sanity: non-normalised, negative lobes | Find what `band_sensitivity_matrix` returns, FD check of uniform +1% Vs, then decide normalisation; G(z) figure. | Not done. My probe reproduces -0.152 at 0.71 Hz, 0.445, 0.663; 0.951 at 0.22 Hz vs 0.46 in the issue. Kernels are phase-velocity based (`phase_velocity_kms` attribute). |
| 248 | Non-hydrologic confounders | Skempton loading from SWE, thermoelastic diffusion term, optional barometric; synthetic bias test. Blocked by #198. | Nothing. |
| 249 | OSSE hygiene | Nature run ≠ prior through the #198 operator; nonzero innovation mean; constants from the operator module; caption "synthetic OSSE". Blocked by #198. | Nothing. `notebooks/make_twin_gif.py` still exists. |
| 250 | `estimate_mechanics` over #198 | Vs(z,t), Vs30(t) with spread; 3×3 test. Blocked by #198. | Still `NotImplementedError` (soil_mechanics.py:64). |
| 251 | Vadose dv/v observability | Resolution study for current bands plus 4-8, 8-16, 16-32 Hz and DAS on a layered Vs0(z); recommend sensors; needs a PI decision. Blocked by #247. | Not done. Probe above supports its premise (no node above 5 m; θ signal ≤0.01%). |
| 164 | Diagonal R double-counts coda errors | (a) full/block R in the four observability solvers with Cholesky; (b) cross-pair R from a joint processing ensemble + shared-station term. | Not done; `np.diag(nv)` still at observability.py:1115/1160/1214/1256. |
| 168 | Coda footprint bias into R; kernel | Padded-domain kernel with f_out into R; one kernel per coda window; kernel ensemble over D, l*, α; Obermann combined 2-D/3-D kernel. | Not done; in-grid renormalisation still at dvv_sensitivity.py:135-137. |
| 239 | Temporally correlated obs error in the cycling filter | Choose AR(1) bias state, thinning, or R inflation per stream; synthetic AR(1) error test with NIS and coverage. Blocked by #188. | Not done; filter R is white. |
| 290 | Soil-moisture operators (probe, SMAP, NISAR) | Depth, footprint and aggregation operators with representativeness variance. Blocked by #52. | Partly: SMAP footprint mean exists in the EnKF (`Obs.cells`, run script line 101) with anomaly rescaling; no probe-depth or NISAR operator. Not dv/v. |

## 5. Shortest path the code allows (for the design step, not a decision)

Ordered by what blocks what; each item names the file it would touch.
1. Data: run `fetch_seismic` for the corridor stations, Sep 2025-Jan 2026 (open FDSN for CC, and
   for UW if dataselect serves it); add NCF building (miniSEED read, response or not, daily or 6 h
   stacks). No such code exists.
2. Kernels (#247): local Vs0(z) per station, with the top 30 m from `near_surface_mechanics`
   joined to a deeper profile; FD check; decide on ΣG.
3. Operator (#198a, reduced): per-member (θ, wt_depth) -> Vs(z) -> ΔVs/Vs against the member's
   reference-window state -> G_b @ m. Start with autocorrelation (single cell neighbourhood) to skip
   #168.
4. Filter: `Obs` with weights and band, `predict` dispatch for 'dvv', 'dvv' entries in
   `loc_c_m`/`update_vars` (h only at first, given the θ sign problem), R inflated for the 3-day
   correlation (#239).
5. OSSE (#249) before real data; then the December 2025 storm with wells held out.
