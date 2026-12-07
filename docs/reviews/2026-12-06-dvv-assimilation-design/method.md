# dv/v observation operator and ensemble assimilation: method and prior art

**File status.** I could not write `/tmp/claude-39101/s/088714042374/scratchpad/dvv_design/method.md`. This session has no Write or Bash tool, only Read, Grep, Glob, WebSearch and WebFetch. The whole document is below; the caller should save it to that path. For the same reason I could not run `gh issue view` on #198, #247–#251, #164, #168, #239 or #290. What I say about those issues comes from review notes stored in the repo, not from the issues themselves.

**Confidence labels.**
- **[read]**: I read the full text, or the passage with the equation in it.
- **[abstract]**: I saw only the abstract, metadata or a secondary summary.
- **[memory]**: standard result I did not re-check this session. Verify before citing.
- **[checked-repo]**: I read it in this repo.

---

## 0. What the repo has now [checked-repo]

**`data/processed/dvv_summary.json` is synthetic.**
- It is written by `old/notebooks/make_dvv_figures.py:237`. Its header says panels 2–4 run "on a controlled synthetic".
- `_synthetic()` calls `dvv.synthetic_depth_time_truth`.
- The 74 stations come from live station metadata. The dv/v values and the "wtd_sigma_reduction 0.53 / theta_sigma_reduction 0.91" are not measured. Do not show them at AGU as results.

**Depth sensitivity is a placeholder.**
- `dvv.peak_depth_km(f, vs=1500 m/s)` gives the four peak depths (2.55 km, 545 m, 135 m, 45 m for 0.22–2.8 Hz).
- `dvv.py:67` hard-codes `KERNEL_FRACTION_TOP1M = 0.08`.
- `dvv_sensitivity.py` is a lateral (x, y) Pacheco–Snieder coda kernel (D = 8 km²/s). It has no depth kernel.
- The 2026-10-08 audit (`docs/reviews/2026-10-08-physics-backlog-audit/`) and the PI note on #198 already call for disba Rayleigh kernels on a layered Vs0(z) in place of the top-1 m fraction.

**`dvv_coupling.py` uses two separate, uncoupled laws.**
- Saturated band: dv/v = K_SAT·ΔWTD, with K_SAT = 5e-4 per m. That is 0.05 % per m of head.
- Vadose band: Hertz–Mindlin, with a constant 10 kPa overburden, no depth axis, and G_REF = 75 MPa.
- The docstring calls all parameters "calibration-pending".

**`soil_state_enkf.py` has no dv/v yet.**
- It is a serial EnSRF (Whitaker & Hamill) with Gaspari–Cohn localization.
- The state is a 1 m root-zone bucket plus water-table depth.
- Operators are linear.
- Observations are rescaled to the open-loop model's mean and standard deviation (`rescale_to_model`).
- There is no parameter estimation.

**`~/FORECASTING_DV`.** I did not open it. The description I was given (2–4 Hz, 90-day stacks, 674 mostly-California stations, 1998–2021) fits the Clements & Denolle (2023) California dataset. That match is my assumption, not checked.

---

## 1. The observation operator

### 1.1 What to assimilate: dv/v anomalies, not Vs(t)

Writing Vs(t) = Vs0(1 + dv/v) only relabels the data. It adds no information. Assimilating an absolute Vs(t) would bring in the error in Vs0, which is tens of percent (assumed; typical Vs30-model scatter). The signal is 0.01–1 % (see §3). That error would swamp the signal.

Recommendation:
- Assimilate dimensionless dv/v per (station or pair, band).
- Use Vs0(z) only inside the operator: it sets the kernels and the reference stiffness.
- Treat Vs0 error as operator uncertainty, perturbed per member.
- Vs(t) = Vs0(1 + δln Vs(z,t)) can be a derived output, for example a Vs30(t) map, as `dvv_to_vs30_change` already does.

### 1.2 Forward chain for one station column (the #198 operator)

State and parameters, per member, at the station footprint:
- root-zone θ (the bucket)
- water-table depth d(t)
- optionally, confined head or excess pore pressure Δp(z,t) from MODFLOW once it exists
- static parameters: Vs0(z), φ, van Genuchten (α, n_vg, θ_r), and the stress exponent n_s

**(a) Saturation profile.**
- 0 to 1 m: from the bucket θ.
- 1 m to d: the bucket ends at 1 m, so this layer has no state. Close it with hydrostatic equilibrium suction:

  s(z) = ρ_w g (d − z), then S_e(z) = [1 + (α s)^{n_vg}]^{−m}, with m = 1 − 1/n_vg.

  This is a diagnostic closure, not a solved Richards profile. It is also how 2–8 Hz dv/v gets water-table information from the thick vadose zone, which matters because the PI's correction says that zone is sensed.
- Below d: S_e = 1.

**(b) Effective stress.** Use Lu–Godt–Wu suction stress, χ = S_e (Lu, Godt & Wu 2010, WRR, doi:10.1029/2009WR008646 [memory]):

σ′(z) = ∫₀ᶻ ρ_b(z′) g dz′ − u_w(z) + S_e(z) s(z)

where:
- u_w = ρ_w g (z − d) + Δp(z) below the water table, and u_w = 0 in the term above it
- ρ_b = (1 − φ)ρ_s + θ ρ_w

The repo's audit says the twin's vadose law uses this same family but with a constant 10 kPa overburden. Replace that constant with the cumulative column weight, as rainier3d does.

**(c) Stiffness.** Shear modulus follows G ∝ σ′^{n_s}, so ln Vs = (n_s/2) ln σ′ − ½ ln ρ_b + const. Then:

δln Vs(z,t) = (n_s/2) δσ′/σ′ − ½ δρ_b/ρ_b

- n_s = 1/3 is Hertz–Mindlin.
- n_s ≈ 1/2 is the Hardin-type empirical value for sands (Vs ∝ σ′^{0.25}) [memory].
- Weathered or cemented rock has a much smaller n_s.

The audit's figure: with n_s = 1/3, δln Vs = (1/6) δσ′/σ′, and a 1 m head rise gives δσ′ ≈ −8 to −10 kPa below the water table. Sign check: wetting and a rising water table both lower σ′ and raise ρ_b, so dv/v < 0. That matches observed post-rain drops.

**(d) Confined or poroelastic term.** For a confined unit, use the review's form (Denolle et al. 2025, CR Géoscience, doi:10.5802/crgeos.310 [read]):

dv/v = −β ε_kk = −β S_sk Δh

with β ≈ 10³–10⁴ and S_sk ≈ 10⁻⁵. That gives a local 1–10 % per m of head. This is a local value. The observed value is diluted by the kernel.

In the unconfined lowland, mechanism (b) applies, and the two should not be double-counted. The current K_SAT = 5e-4 per m (0.05 % per m) is an observed, kernel-averaged scale. It is not a local coefficient.

**(e) Depth kernel per band b.** Normalize the kernel so that ∫ K_b dz = 1; then a uniform δln Vs maps to dv/v = δln Vs:

dv/v_b^model(t) = ∫ K_b(z; Vs0) δln Vs(z,t) dz

- K_b = (Vs/c) ∂c/∂Vs: fundamental-mode Rayleigh phase-velocity kernel at f_b, computed with disba on the frozen Vs0(z) (as planned in #198).
- For coda, the sensitivity is a lapse-time-dependent mix of the surface-wave 1-D kernel and body-wave bulk sensitivity: K = a(t_lapse) K_surf + (1 − a) K_body. This is from Obermann et al. 2013, GJI, doi:10.1093/gji/ggt043, and 2016, doi:10.1093/gji/ggw264 [abstract]. a is uncertain; treat it as a perturbed parameter.
- Lateral footprint: weight cells with the `dvv_sensitivity.py` pair kernel, the same way the filter treats a SMAP footprint.

**(f) Stack smoothing.** A dv/v sample from an N-day moving stack measures the stack-weighted average of the state, not the state on one day:

d_{s,b}(t) = Σ_{t′} w_N(t − t′) dv/v_b^model(t′)

Implement this inside the operator, which needs the state history or a running-mean state. If you leave it out, the operator is wrong for any stack longer than the time scale of the response.

The `~/FORECASTING_DV` 90-day stacks cannot resolve a December storm. The storm case needs 1–2-day stacks at 2–8 Hz.

**(g) Full observation equation.**

d_{s,b}(t) = H_b(x(t), p) + o_{s,b} + c_{s,b}ᵀ q(t) + ε_{s,b}(t)

- o_{s,b}: per station-band reference offset
- q(t): confounder predictors (§2)
- ε: correlated error (§2)

In an EnKF, H is applied to each member, so it does not need to be linear and needs no tangent-linear model. The existing filter's operators are all linear; this one would be its first nonlinear operator.

### 1.3 Parameters and how uncertain they are

| Parameter | Source | Uncertainty |
|---|---|---|
| Vs0(z) | PNW soil velocity model / Vs30 (in bib) | tens of % [assumed]; sets the kernels |
| n_s (stress exponent) | Hertz–Mindlin 1/3 vs Hardin 1/2; rock lower | factor ≥ 1.5; rock law unspecified (audit item) |
| van Genuchten α, n_vg | SOLUS texture heuristics (`coupling_envelope`) | α within a factor 2–3 [assumed] |
| φ, ρ_s | SOLUS | modest; the audit notes SOLUS φ median 0.63 > φ_c |
| β·S_sk (confined) | review range | order of magnitude (10³–10⁴) |
| a(t_lapse), coda mix | Obermann | poorly constrained |
| o_{s,b} reference offset | none | unknown by construction |
| thermal gain and lag | fit | site-specific |

Rule for parameters: give each member its own draw of the uncertain ones. Estimate, by state augmentation, only the few that dv/v informs directly:
- the per station-band offset o_{s,b}
- one per-station amplitude gain g_s on H, which absorbs n_s, Vs0 and β errors

Augmented-state and dual EnKF estimation is standard in hydrology, e.g. Moradkhani et al. 2005, Adv. Water Resour., doi:10.1016/j.advwatres.2004.09.002 [memory]. Bias-aware filtering follows Dee & da Silva 1998, QJRMS, doi:10.1002/qj.49712454512 [memory]. The current filter does no parameter estimation, so this is new code.

### 1.4 The unknown reference: options

1. **Augment the state with o_{s,b}, plus gain g_s.**
   - Recommended.
   - Keeps the amplitude information that makes dv/v worth adding.
   - Needs a spin-up before the storm. The filter window starting 2025-09-01 gives about 3 months, so this is feasible.
2. **Rescale anomalies with `rescale_to_model`,** as is already done for SMAP and wells.
   - Simplest, and consistent with the existing filter.
   - Matches dv/v variance to the open-loop model, so dv/v can then only correct timing and phase, not amplitude. It cannot tell the filter how big the storm response was.
   - Acceptable as a first baseline only.
3. **Assimilate increments Δd = d(t) − d(t − Δ).**
   - Removes o exactly.
   - Doubles the white-noise variance.
   - Makes errors lag-1 correlated: consecutive increments share a sample.
   - Needs an increment operator H(x_t) − H(x_{t−Δ}), so the state history must be kept.
   - Good for the storm itself: pre-storm vs. post-storm drop.
4. **Difference between stations or bands**, e.g. high band minus low band.
   - Removes common-mode source, thermal and reference errors.
   - Also removes common hydrologic signal.
   - Worth one test as a confounder check, not as the main observation.

---

## 2. Confounders and error model

**What to remove or model before assimilation, in rough order of size for 2–8 Hz in this corridor (ordering is my judgment):**

1. **Changes in the noise source during the storm itself.**
   - Rivers in flood, wind and rain raise 2–8 Hz noise, as the CC.PR03 seismic-power record in `~/seis-hydro-2-sed` shows. The atmospheric-river storm coincides with Christmas-week traffic changes.
   - Stretching on a changing spectrum gives spurious dv/v (Zhan, Tsai & Clayton 2013, GJI, doi:10.1093/gji/ggt170 [abstract]).
   - Required:
     - Track the spectral centroid and bandwidth of each correlation function per day as a covariate in q(t).
     - Reject days where the coda correlation coefficient falls below a threshold.
     - Prefer single-station cross-component or autocorrelation functions, whose coda depends less on source position.
   - This confounder can fake exactly the result we want, so it must be tested explicitly.
2. **Thermoelastic strain.**
   - Annual and lagged. Models: Tsai 2011, JGR, doi:10.1029/2010JB008156 [abstract]; Richter et al. 2014 [memory].
   - Lecocq et al. 2017 (Sci. Rep., doi:10.1038/s41598-017-14468-9 [read], 1.2–10 s periods) is the template:
     - 1-D heat diffusion with κ = 10⁻⁶ m²/s.
     - A combined thermal + hydrological model fit with r = 0.83, against 0.76 thermal-only and 0.42 hydrological-only.
     - The thermal and hydrological terms had r ≈ 0.1 with each other, so they are separable.
   - Daily thermal skin depth is about 0.17 m and annual about 3 m, from √(κP/π) [computed]. Thermoelastic strain reaches deeper than temperature itself.
   - For a September–June window, regress or model the thermal term with an offset and lag. Put its coefficient in the state, or fit it on pre-storm data.
3. **Snow load, freeze–thaw and snowmelt** on the Rainier flanks.
   - Snow load raises σ′, so dv/v goes up. Frozen ground stiffens strongly.
   - Seasonal dv/v of 0.5–1 % at Mount St. Helens is attributed to snow loading and groundwater (Hotovec-Ellis et al. 2014, JGR [abstract]). Donaldson et al. 2019 (Sci. Adv.) is an Iceland example [abstract].
   - The filter already runs `snow_step`. Add a snow-load term (SWE·g) to σ′ in the operator, or exclude stations above the snow line for the AGU case.
   - I found no published dv/v study at Rainier itself. That is a search result, not proof that none exists.
4. **Earthquake damage and healing.**
   - Logarithmic recovery whose time scale is a substrate property (Illien et al. 2025, Nat. Commun., doi:10.1038/s41467-025-57151-8 [abstract]; Illien et al. 2022, JGR, doi:10.1029/2021JB023402 [in bib]).
   - Okubo, Delbridge & Denolle 2024, JGR, doi:10.1029/2023JB028084 [abstract]: 20 years at Parkfield, logarithmic healing plus a long-term term chosen by AIC/BIC.
   - For 2025 in the corridor: check the PNSN catalog for local M ≥ 4 events (not checked). If there are none, carry a slow drift term (offset random walk) instead of a damage state.
5. **Clock errors and instrument changes.**
   - Takano & Nishida 2024, GJI, doi:10.1093/gji/ggae322 [abstract] estimate clock offsets and dv/v jointly with a Kalman filter.
   - Check station metadata epochs, and use the symmetric (causal + acausal) coda.
6. **Atmospheric pressure, tides and rain loading.**
   - Small at daily stacks [assumed]. Leave in R unless the residuals show them.

**Error model**
- **Within one configuration:** the Weaver et al. (2011) bound, GJI, doi:10.1111/j.1365-246X.2011.05015.x [read, Eq. 20]:

  rms ε = √(1 − X²)/(2X) · √[ 6√(π/2) T / (ω_c² (t₂³ − t₁³)) ]

  - X: stretching correlation coefficient
  - ω_c: centre angular frequency
  - T: inverse bandwidth
  - t₁, t₂: coda window

  It is already wrapped through codameter (`weaver_stretching_error`). It is a lower bound: it ignores source changes.
- **Shared reference:** a single reference stack adds a common error to all epochs. That makes R dense in time (`single_reference_dvv`).
- **Processing choices:** coda window, reference epoch and band edges, combined with the law of total variance (`processing_ensemble_dvv`).
- **Temporal correlation from moving stacks:** correlation length ≈ stack length. The repo's `temporal_error_covariance` uses 3 days. Issue #239.

The serial EnSRF assumes white, independent errors. Options, in order of preference:
1. Assimilate one sample per stack length (thinning).
2. Put the correlated error component in the state as an AR(1) per station-band. It can share machinery with the offset o.
3. Inflate R by the effective-sample factor.

Do not assimilate overlapping daily samples from a 5-day stack as if they were independent. That over-weights dv/v by about 5 times.

**Error covariance across bands (#164, #168).** Bands at one station share the noise source and the reference epoch. Use a per-station 4×4 cross-band covariance from the processing ensemble, assimilate it as a vector, or decorrelate it before the serial update.

---

## 3. Precedents

**Summary.** I found no published study that assimilated ambient-noise dv/v sequentially (EnKF or particle filter) into a hydrologic or groundwater model. Two searches, standard and extended, plus the 2025 review's reference list turned up none.

The published work does one of three things:
- treats dv/v as a proxy, by regression against wells or soil moisture;
- fits a forward hydrologic model to dv/v once (calibration or superposition);
- estimates dv/v itself with a Kalman filter.

Coupled hydrogeophysical EnKF does exist for other geophysical data. Caveat: conference abstracts (AGU, EGU, SSA 2025–26) are not well indexed. Absence from my searches is not proof of absence, and the Auditor should treat it that way.

**dv/v as a groundwater or soil-moisture proxy**

| Study | What it did | Sequential DA? |
|---|---|---|
| Clements & Denolle 2018, GRL, doi:10.1029/2018GL077706 [abstract] | San Gabriel Valley; dv/v responds linearly to drawdown and recharge; reproduced the 2012–16 drought storage loss (about 0.5 km³ per the press summary) | No |
| Clements & Denolle 2023, JGR, doi:10.1029/2022JB025553 [in bib; content not checked] | California earthquakes, droughts and floods; likely the source of `~/FORECASTING_DV` (assumed) | No |
| Lecocq et al. 2017, Sci. Rep. [read] | GR4J water balance + thermal diffusion forward models, scaled to dv/v by matching standard deviations, 30 years | No; forward fit |
| Kim & Lekic 2019, GRL, doi:10.1029/2019GL084719 [abstract] | Single-station autocorrelation and receiver functions; 15 m GWL rise → 1.2 % Vp increase | No |
| Illien et al. 2021, AGU Adv., doi:10.1029/2021AV000398 [abstract] | dv/v + two-layer hydrologic model; vadose storage capacity gates recharge in the Himalaya | No; model fit. Closest in spirit to "dv/v constrains a model state" |
| Mao et al. 2022, Nat. Commun., doi:10.1038/s41467-022-32194-3 [abstract] | About 50 stations, LA basins; dv/v maps of storage change agree with heads and InSAR | No |
| Zhang et al. 2023, GRL, doi:10.1029/2023GL103419 [abstract] | Oklahoma; dv/v vs groundwater depth and GRACE; thermoelastic seasonal term. The review quotes dv/v = −1.68×10⁻³ ΔGWL − 9.61×10⁻³ (not checked against the paper) | No |
| Shen et al. 2024, Nat. Commun., doi:10.1038/s41467-024-50690-6 [abstract] | DAS on telecom fiber, Ridgecrest; vadose soil-moisture dynamics consistent with a 0-D hydrologic model; ET loss about 0.25 m/yr; authors note mismatches that need in-situ validation | No |
| Lu et al. 2025, GRL, doi:10.1029/2025GL117302 [abstract] | 791 stations, South-Central Europe, 2016–2020; dv/v correlates with deep soil moisture; maps the 2016–17 drought | No |
| Feng, Denolle, Lin & van Dam 2026, JGR, doi:10.1029/2024JB030689 [search snippet only; page 403] | Utah 2006–2023, 2–4 Hz; linear superposition of thermoelastic + remotely sensed soil moisture + groundwater term; soil moisture alone does not explain storage when shallow moisture decouples from the water table | No |
| Feng et al. 2026, GRL, doi:10.1029/2025GL121378 [snippet only] | Mountain watershed; groundwater gives longer, larger dv/v responses than soil moisture | No |
| Kramer et al. 2026, WRR, doi:10.1029/2025WR041016 [snippet only] | Controlled pumping, nodal array; Vs tracks the water table | No |

**Kalman filtering of dv/v itself.** Takano & Nishida 2024 [abstract] use a state-space model with maximum likelihood for dv/v and clock offsets. The search summary mentioned a calibrated groundwater model as the background, but I did not confirm that. There is also MCMC dv/v estimation (Taylor & Hillers) [abstract]. These are measurement methods, not hydrologic DA.

**Coupled hydrogeophysical DA (analogues that set the design rules)**
- Hinnell et al. 2010, WRR, doi:10.1029/2008WR007060 [abstract]: coupled inversion beats separate petrophysical inversion only if the hydrologic model is structurally right.
- Camporese et al. 2015, WRR, doi:10.1002/2014WR016017 [abstract]: in an EnKF with ERT, coupled assimilation wins when prior statistics are right. It suffers filter inbreeding when they are not. Uncoupled assimilation is more robust to a biased prior.
- Shuttleworth et al. 2013, HESS, doi:10.5194/hess-17-3205-2013 [abstract]: COSMIC, a depth-weighted cosmic-ray-neutron forward operator built for DA and assimilated into Noah. This is the closest operator analogue: a fast depth-integrating kernel over a soil-water profile, used inside the filter.

**What would be new in ours** (to be judged by the Auditor):
1. Sequential ensemble assimilation of dv/v into a soil-water and water-table model, through a physical depth-resolved operator: suction stress → σ′ → Vs → Rayleigh/coda kernel. Not regression, and not a one-time fit.
2. Joint assimilation with wells and soil-moisture sensors, with dv/v's value measured where there are no wells.
3. Resolution at the scale of one storm: daily, through a December atmospheric river, using the stack-aware operator.
4. Explicit bias-aware handling of the unknown reference: offset and gain in the state.

Item 1 is the strongest claim. Items 3 and 4 are design contributions, not discoveries.

---

## 4. What a convincing AGU result looks like

**A. OSSE**, following OSSE hygiene (#249).
- **Nature run:** a model or parameter set the filter does not use. Examples: a different stress exponent n_s, a different Vs0(z), and Richards or MODFLOW physics instead of the bucket. An identical-twin setup inflates the gain; Hinnell and Camporese both show coupled methods fail under structural error.
- **Synthetic dv/v:** from the full depth operator, with:
  - Weaver errors computed from real correlation coefficients X at corridor stations;
  - correlated stack errors;
  - an injected thermal term and an injected source-change artefact during the storm.
- **Experiments:**
  1. open loop
  2. wells only
  3. wells + dv/v
  4. dv/v only
  5. wells + dv/v with the rescaled-anomaly option (1.4, option 2) vs the augmented offset (option 1)
- **Metrics:**
  - water-table RMSE and CRPS at withheld wells, plotted against distance to the nearest assimilated well and to the nearest station;
  - spread–skill ratio;
  - θ error at withheld probes.
- **Claim to test:** wells + dv/v beats wells only at withheld wells more than X km from any well and less than Y km from a station. Fix X, Y and the success threshold before running.
- **Also show the failure case:** the gain when the operator is mis-specified (wrong n_s or wrong Vs0). This is what makes the result credible.

**B. Real-data case, December 2025 atmospheric river.**
- **Data:** 1–2-day stacks, 2–8 Hz, UW and CC stations in the corridor box. UW requires EarthScope S3 credentials; CC is open FDSN.
- **Spin-up:** the offset and gain spin up from 2025-09-01.
- **Show:**
  - observed vs. prior vs. posterior dv/v innovations through the storm;
  - the water-table and θ increments at cells with no wells;
  - validation against withheld wells and probes.
- **Test the source-change confounder side by side:** plot dv/v next to spectral centroid and river-noise power (CC.PR03 workflow). If the dv/v drop tracks noise power and not the timing of the hydrologic response, report that.
- **Falsifiable predictions:**
  - the sign and the delay of the drop at each band (high band first, low band later or not at all);
  - recovery over days (moisture), not months (damage).

**C. Optional context panel:** `~/FORECASTING_DV` (California, 2–4 Hz, 90-day stacks) used to set the prior on the gain g_s. Fit dv/v against nearby USGS well heads to get a distribution of the observed per-metre sensitivity. Do not present it as corridor data.

---

## 5. Open gaps

- **Operator choices to settle in #198:**
  - Coda vs surface-wave kernel mix (a): no corridor-specific constraint.
  - Rock stress exponent for the Rainier flanks: none set.
  - The equilibrium-suction closure between 1 m and the water table is an assumption. A Richards column, as in the plan, would replace it.
- **Local vs. observed head sensitivity.** The review's local value is 1–10 % per m. The repo's K_SAT is 0.05 % per m. Garambois 2019 is about 1 % per m above 5 Hz (from the review). These are different quantities and need one clear definition before any number goes on a slide.
- **Corridor dv/v quality is unknown.** Station density, and the coda correlation coefficient X at 2–8 Hz, have not been measured. Whether the storm's source changes can be separated is untested.
- **Literature I could not read in full:** Feng 2026 (both papers), Lu 2025 and Kramer 2026 (Wiley returned 403), Zhang 2023, Clements & Denolle 2018/2023, and Mao 2022. Claims about them are at abstract level.
- **Searches that may have missed things:**
  - A Mao–Ellsworth 2025 paper and a "Lu et al. 2025 inversion with depth kernels". The Lu paper I found is the GRL deep-soil-moisture one.
  - Recent AGU/EGU abstracts on dv/v DA. Ask the PI whether the group or collaborators have an unpublished EnKF dv/v result.
- **GitHub issues:** not read directly, because there was no shell. The content of #198 is from the amendment files in `docs/reviews/2026-11-07-fable-soil-state-review/issues/amendments/`.

## Files consulted
- `/home/mdenolle/gwl-space-time-smooth/src/models/dvv_coupling.py`
- `/home/mdenolle/gwl-space-time-smooth/src/models/dvv.py`
- `/home/mdenolle/gwl-space-time-smooth/src/models/dvv_sensitivity.py`
- `/home/mdenolle/gwl-space-time-smooth/src/models/soil_state_enkf.py`
- `/home/mdenolle/gwl-space-time-smooth/data/processed/dvv_summary.json` (synthetic, written by `/home/mdenolle/gwl-space-time-smooth/old/notebooks/make_dvv_figures.py`)
- `/home/mdenolle/gwl-space-time-smooth/docs/references.bib`
- `/home/mdenolle/gwl-space-time-smooth/docs/soil_state_handoff.md`
- `/home/mdenolle/gwl-space-time-smooth/docs/reviews/2026-10-08-physics-backlog-audit/`

## Sources
- [Denolle et al. 2025, CR Géoscience](https://comptes-rendus.academie-sciences.fr/geoscience/articles/10.5802/crgeos.310/)
- [Lecocq et al. 2017, PMC full text](https://pmc.ncbi.nlm.nih.gov/articles/PMC5660231)
- [Weaver et al. 2011, arXiv](https://ar5iv.labs.arxiv.org/html/1103.1785)
- [Feng et al. 2026, JGR](https://agupubs.onlinelibrary.wiley.com/doi/10.1029/2024JB030689)
- [Feng et al. 2026, GRL](https://agupubs.onlinelibrary.wiley.com/doi/10.1029/2025GL121378)
- [Lu et al. 2025, GRL](https://agupubs.onlinelibrary.wiley.com/doi/full/10.1029/2025GL117302)
- [Kramer et al. 2026, WRR](https://agupubs.onlinelibrary.wiley.com/doi/10.1029/2025WR041016)
- [Mao et al. 2022, HAL](https://hal.univ-grenoble-alpes.fr/hal-03960192v1)
- [Shen et al. 2024](https://par.nsf.gov/biblio/10601305-fiber-optic-seismic-sensing-vadose-zone-soil-moisture-dynamics)
- [Illien et al. 2021, DOAJ](https://doaj.org/article/d1858e40c2644ecba20429037a0c77b7)
- [Illien et al. 2025, PMC](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC11842714/)
- [Kim & Lekic 2019](https://www.geol.umd.edu/facilities/seismology/wp-content/uploads/2013/02/Kim_et_al-2019-Geophysical_Research_Letters.pdf)
- [Zhang et al. 2023, DOAJ](https://doaj.org/article/de00aa4d0ba74c7a9ceb8a1a99fb99c9)
- [Takano & Nishida 2024](https://tomoyatakano.github.io/kalman)
- [Okubo et al. 2024, ESSOAr](https://essopenarchive.org/doi/full/10.22541/essoar.169841500.01678143/v1)
- [Tsai 2011, USGS](https://pubs.usgs.gov/publication/70034021)
- [Zhan et al. 2013, Caltech](https://authors.library.caltech.edu/41411)
- [Obermann et al. 2013](https://www.isterre.fr/IMG/pdf/Geophys-_J-_Int--2013-Obermann-gji_ggt043.pdf)
- [Hinnell et al. 2010, OSTI](https://www.osti.gov/biblio/982065)
- [Camporese et al. 2015](https://research.unipd.it/retrieve/e14fb26f-1373-3de1-e053-1705fe0ac030/2014WR016017.pdf)
- [Shuttleworth et al. 2013, HESS](https://hess.copernicus.org/articles/17/3205/2013/)
- [Hotovec-Ellis et al. 2014](https://earthweb.ess.washington.edu/gomberg/Papers/Hotoved-EllisetalJGR14.pdf)
- [Clements & Denolle 2018 summary](https://news.harvard.edu/gazette/story/2018/10/study-uses-seismic-noise-to-track-water-levels-in-underground-aquifers)

AI assistance: this briefing was compiled by an AI research agent (Claude); the confidence labels above mark what it read versus inferred.
