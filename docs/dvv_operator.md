# The dv/v observation operator and its filter hook

Status: nominal and provisional. Written 2026-12-07 by Claude (Claude Code, task C of the
overnight run), with AI assistance throughout; nothing here has been checked against real station
dv/v. Every value marked [provisional, chosen by the agent] is for the PI to confirm.

This page is for two readers: a seismologist who wants to know which kernel turns a velocity
profile change into a band dv/v, and a hydrologist who wants to know how much a metre of water
table moves that dv/v and whether the filter can use it. It covers Stage 1 (the operator,
`src/models/hydroseismic_operator.py`), Stage 2 (the hook in `src/models/soil_state_enkf.py`) and
the synthetic OSSE of issue #249 (`scripts/osse_dvv.py`). The design is in
`docs/reviews/2026-12-06-dvv-assimilation-design/README.md`; the OSSE claim and thresholds were
written down before any run, in `osse_preregistration.md` in the same folder.

## 1. From the filter state to a band dv/v

The filter carries, per cell and member, the root-zone water store S (θ = S / 1 m), the water-table
head h (depth to water = wt0 − h) and the snowpack SWE. For one station the operator averages these
over a 3 × 3-cell footprint and then:

1. **Saturation profile.** S_e = θ-based in the root zone (0-1 m), hydrostatic equilibrium suction
   from 1 m down to the water table (van Genuchten, the SOLUS soil parameters), S_e = 1 below it.
2. **Effective stress.** Lu, Godt and Wu (2010) suction stress with χ = S_e, plus the snow load:
   σ′(z) = ∫ρ_b g dz − u_w(z) + S_e(z) s(z) + ρ_w g SWE.
3. **Stiffness.** ln Vs = (n_s/2) ln σ′ − ½ ln ρ_b + const, so the change from the reference state
   is δln Vs(z) = (n_s/2) ln(σ′/σ′_ref) − ½ ln(ρ_b/ρ_b,ref). n_s is the exponent of G ∝ σ′^n_s;
   by default it is the material value of `near_surface_mechanics.MATERIALS` (0.5 for
   unconsolidated sediment and the soil, 0.10 fractured bedrock, 0.15 young volcanic, 0.05 CRBG).
4. **Hydrology cut-off.** δln Vs = 0 below z_hydro_max = 30 m [provisional, chosen by the agent].
5. **Band kernel.** dv/v_b = Σ_i K_b,i δln Vs_i, with K_b frozen on the station's reference profile.

The filter then forms the observation the station actually reports: a 3-day moving stack of the
daily operator output, times a per-station gain g, plus a per-station, per-band offset o (Section 5).

Signs, checked in `tests/test_hydroseismic_operator.py`: a water-table rise lowers σ′ and gives
dv/v < 0; a snow load raises σ′ and gives dv/v > 0; a wetter root zone gives dv/v < 0 in the
sediment test column (but see Section 4: that sign is not robust).

## 2. Kernels

**Phase velocity, not group velocity.** If every velocity in a layered model is scaled by
(1 + ε), the wavefield is the same function of scaled time, and coda stretching returns ε. At a
fixed frequency the same scaling changes the Rayleigh phase velocity by δc/c = ε c/U, where U is
the group velocity; an arrival at lapse time t = x/U then moves by δt/t = −(U/c) δc/c = −ε. So
stretching a surface-wave coda at fixed frequency measures (U/c) δc/c, a phase-velocity quantity.
The kernel here is K_i(f) = (Vs_i/c) ∂c/∂Vs_i for each layer, from disba's fundamental-mode
Rayleigh dispersion by central differences (perturbation 3 %; disba's root tolerance is 1e-6
relative, and a one-sided difference was off by 9 % on the thin top layers, the central one by
0.15 %). Each frequency's kernel is divided by its own sum, and the band kernel is the mean over 3
log-spaced frequencies inside the band. A uniform δln Vs = ε therefore gives dv/v_b = ε in every
band.

`codameter.uq_depth.band_sensitivity_matrix` (versions 0.1.0 to 0.4.0) does something different:
it takes disba's group-velocity kernel ∂U/∂Vs, multiplies by Vs/c and normalises by the sum of
absolute values. Group-velocity kernels change sign with depth, which is what issue #247 found
(row sums 0.951, −0.152, 0.445, 0.663). This operator does not call that function. The upstream
fix belongs in codameter; reporting it there is a decision for the PI.

**What the normalisation drops.** Only Vs is perturbed. With Vp and ρ fixed, a uniform ε gives a
stretching dv/v of `vs_share` × ε, where vs_share = (U/c) Σ K_i. Over the 12 class columns behind the
table in Section 4 (4 classes × 3 water-table depths) it is 0.91 to 0.98. The per-station gain g
absorbs it, along with errors in n_s and in the profile.

**Check against direct disba runs.** For a 0.5 % δln Vs in the top 5 m, in 5-30 m, and for the
δln Vs of a 1 m water-table rise, K_b · δln Vs agrees with a central difference of ln c from disba
on the perturbed profile to within 0.5 % (relative) in all three bands (the test's tolerance).

**Grid.** 0.25 m layers to 5 m, 0.5 m to 10 m, 1 m to 30 m, then 2, 5, 10, 25, 50 and 100 m
layers to 2 km over a half-space (Vs 3400, Vp 5800 m/s, ρ 2700 kg/m³). Bands 1-2, 2-4 and 4-8 Hz.

## 3. Reference profile

The top 30 m come from `near_surface_mechanics.column_properties` at the station cell's reference
state (θ at field capacity, the wt0 water table), anchored so that its Vs30 equals the cell's
static Vs30 (Wald and Allen 2007 slope proxy). Below 30 m Vs follows a linear gradient through
(30 m, the column's Vs at 30 m), (550 m, max(2 Vs30, 800 m/s)) and (2550 m, 2200 m/s), the node
values of `dvv.pnw_velocity_profile` [provisional, chosen by the agent]. Vp is max(1.9 Vs,
1600 m/s) but never less than the column's Vp at 30 m; ρ ramps from the column's value at 30 m to
max(that value, 2500 kg/m³) at 2550 m.

The first version reset Vp and ρ at 30 m instead of carrying them down. Under rock that dropped Vp
from 3275 to 1712 m/s and ρ from 2615 to 2000 kg/m³, a spurious low-Vp layer that kinked the Vs
kernels (the 1-2 Hz kernel density in fractured bedrock fell fourfold across the join, and its
per-metre "peak" sat at 6 m). Commit 914f5fa fixed it before any OSSE result was scored; the
numbers on this page are from the fixed model.

The reference profile only sets the kernel shape. dv/v never uses the absolute velocity.

## 4. How much a metre of water table moves dv/v

One nominal column per lithology class: the audit probe's soil (1.5 m thick, θ_sat 0.45, θ_wp
0.10, sand 40 %, clay 20 %) over the class substrate, anchored to the class-mean static Vs30 of the
DA test zone (487, 747 and 744 m/s; CRBG does not occur in the zone and uses a nominal 900 m/s).
Reference water table 5 m, θ = 0.25, material n_s, cut-off 30 m. Default layer grid. Produced by
`scripts/dvv_operator_table.py`; the full table (water table 2, 5 and 10 m; n_s material, 1/3 and
1/2; cut-off 30 and 100 m) is in `dvv_operator_table.csv` in the run directory.

| lithology | band | % per m rise | % per +0.1 θ | % per 100 mm SWE | kernel peak (m) | kernel share above 1 / 5 / 30 m |
|---|---|---|---|---|---|---|
| unconsolidated | 1-2 Hz | −0.058 | −0.0006 | +0.008 | 145 | 0.001 / 0.006 / 0.047 |
| unconsolidated | 2-4 Hz | −0.117 | −0.0067 | +0.016 | 68 | 0.002 / 0.016 / 0.096 |
| unconsolidated | 4-8 Hz | −0.298 | −0.0159 | +0.041 | 33 | 0.006 / 0.028 / 0.324 |
| fractured bedrock | 1-2 Hz | −0.007 | +0.0001 | +0.001 | 245 | 0.000 / 0.004 / 0.031 |
| fractured bedrock | 2-4 Hz | −0.015 | +0.0001 | +0.002 | 105 | 0.000 / 0.010 / 0.063 |
| fractured bedrock | 4-8 Hz | −0.034 | −0.0008 | +0.004 | 49 | 0.001 / 0.022 / 0.164 |
| young volcanic | 1-2 Hz | −0.012 | +0.0002 | +0.001 | 235 | 0.000 / 0.004 / 0.033 |
| young volcanic | 2-4 Hz | −0.025 | −0.0007 | +0.003 | 98 | 0.000 / 0.010 / 0.065 |
| young volcanic | 4-8 Hz | −0.054 | −0.0034 | +0.007 | 47 | 0.001 / 0.021 / 0.172 |
| CRBG | 1-2 Hz | −0.004 | +0.0001 | +0.000 | 312 | 0.000 / 0.003 / 0.031 |
| CRBG | 2-4 Hz | −0.008 | −0.0002 | +0.001 | 135 | 0.000 / 0.008 / 0.055 |
| CRBG | 4-8 Hz | −0.015 | −0.0004 | +0.002 | 62 | 0.000 / 0.016 / 0.114 |

"Kernel peak" is the depth of the largest kernel value per metre. "Share above" is the summed
kernel weight above that depth; the shares sum to 1 over the whole profile.

**What the table says.**

- In sediment the water table is visible at 4-8 Hz: −0.30 % per metre at a 5 m water table, against
  a daily dv/v error of 0.01-0.05 % that the design quotes from the literature [assumed; no Weaver σ
  has been measured for these stations]. At 1-2 Hz it is −0.06 % per metre.
- In rock with the material stress exponents the response is 5 to 10 times smaller (−0.034 % per
  metre at 4-8 Hz in fractured bedrock), because n_s is 0.10 rather than 0.5. If rock near the
  surface is as stress-sensitive as the OSSE assumes (n_s 1/3 or 1/2 in every layer), the
  fractured-bedrock response at 4-8 Hz becomes −0.10 or −0.15 % per metre. Which is right is open.
- The response falls with water-table depth: in sediment at 4-8 Hz, −0.49, −0.30 and −0.20 % per
  metre at 2, 5 and 10 m.
- The cut-off matters about as much as the exponent. With z_hydro_max = 100 m instead of 30 m the
  sediment 4-8 Hz response goes from −0.30 to −0.52 % per metre and the 1-2 Hz one from −0.058 to
  −0.092. A water-table rise lowers σ′ by about 9.8 kPa per metre at every depth of a connected
  hydrostatic aquifer, and the relative change decays only as 1/z, so the deep part of the kernel
  sees it. Whether the aquifer is connected and hydrostatic below 30 m is a hydrogeological
  question this model does not answer.

**Soil moisture is not observable with these bands.** A +0.1 change in root-zone θ moves dv/v by at
most 0.016 % in the table above, and by at most 0.075 % anywhere in the full table (sediment,
10 m water table, n_s = 1/2, 4-8 Hz). Its sign depends on the model. Wetting the top metre lowers
its suction stress, which slows the ground there; the added weight of the water raises σ′ at every
depth below, which speeds it up. Which wins depends on n_s in the substrate and on the cut-off. In
sediment at a 5 m water table with material n_s, the net at 4-8 Hz is −0.016 % with a 30 m cut-off
and +0.011 % with a 100 m cut-off; in fractured bedrock with n_s = 1/2 it is positive in every
band. A response whose sign turns on an unconstrained modelling choice is not a usable constraint
on θ, so the filter lets dv/v update the water table only (`DvvConfig.update_vars = ("h",)`),
not S.

**Against the audit probe.** The design audit (`code_audit.md`, Section 3.2) ran the repo's chain
with codameter's kernels, built on the generic `pnw_velocity_profile(400)` (a 50 m layer of
400 m/s over 0.8, 2.2 and 3.4 km/s), for the same sediment soil, and found −0.100 and −0.082 % per
metre at 1.41 and 2.83 Hz. This operator on a 400 m/s sediment column (the test fixture, coarser
grid) gives −0.068, −0.141 and −0.409 % per metre at 1-2, 2-4 and 4-8 Hz; on the 487 m/s class
column above, −0.058, −0.117 and −0.298. Same order of magnitude, different shape across bands. Three
differences account for it, though I have not separated them one by one:

1. Kernel type. The audit's group-velocity kernels have negative lobes and a sum that is not 1
   (0.445 at 1.41 Hz, 0.663 at 2.83 Hz before the absolute-value normalisation). Phase kernels are
   positive.
2. Normalisation. Dividing by the sum of absolute values of a kernel with negative lobes does not
   give a unit response to a uniform change; dividing a positive kernel by its sum does.
3. Vs0. The audit used a uniform 400 m/s layer; here the top 30 m follow `column_properties`, whose
   Vs rises with depth from 200-300 m/s in the soil (about 290 m/s in the
   487 m/s sediment column, 595 m/s at 28.5 m). A gradient puts more of the 2-4 and 4-8 Hz
   kernels in the top 30 m, where the water table acts.

The test pins the operator's numbers (to 5 %) so that a later change in the physics shows up.

## 5. The filter hook (Stage 2)

`Obs(kind="dvv", var="dvv", ..., station=s, band=b)` is a new observation type in
`SoilStateEnKF`. After `attach_dvv(operator, footprints, DvvConfig(...))` the driver calls, each
day, `dvv_step()` after the forecast (the random walk of the offsets) and `push_dvv_history()`
after the analysis (the operator evaluated for every member and station, kept for the stack).
`predict(ob)` returns, per member, g_s × the 3-day mean of the operator output (the two stored
days and today's state) + o_s,b.

- **Gain and offset are augmented state**: g_s = exp(N(0, 0.5)) per station, o_s,b ~ N(0, 1e-3)
  per station and band, with a daily random walk of 2e-5 on o [all provisional, chosen by the
  agent]. They are updated with the same serial EnSRF gain as the state, without localisation.
  g has a floor of 0.05.
- **Localisation**: Gaspari-Cohn with half-width 3 km around the station for dv/v (5 km for wells).
  RTPS 0.5 relaxes the state and the parameters.
- **What dv/v updates**: h only (Section 4).
- **What did not change**: `forecast()` is untouched (task D changes its time step). With no dv/v
  observation the analysis is identical to main's: `tests/test_soil_state_enkf_dvv.py` runs a frozen
  copy of main's predict/assimilate/RTPS/clip side by side with the new code for 10 days on a
  12 × 10 domain, with and without a dv/v operator attached, and asserts bit-for-bit equality.
- **Tests of the estimator**: in a linear-Gaussian case with n = 4000 members the EnSRF update
  matches the Kalman update to rtol 1e-9 and the analytic posterior to 0.03 sd; with a known g = 1.6
  and o = (2e-3, −1e-3, 5e-4) the filter recovers g = 1.592 and o within 4e-5; the normalised
  innovation variance over 449 dv/v observations is 0.88 (test bounds 0.75-1.35).

## 6. Synthetic OSSE (issue #249)

Everything in this section is synthetic. The design, the claim and its thresholds were committed
before any run (`osse_preregistration.md`); changes made after the first run are listed at the end
of that file with their reasons, and the exploratory analyses below were added after the claim
had failed.

**Set-up in one paragraph.** DA test zone (Rainier to Tacoma), 90 m grid, 749,268 valid cells,
2025-09-01 to 2026-01-31, scored on 2025-11-15 to 2026-01-31 (78 days, including the 8-12 December
storm), 16 members. The nature run is the same water-budget model with bucket parameters at
+2.5 σ of the ensemble's perturbations everywhere (specific yield × 0.47, drainage time × 3.49,
field capacity + 0.075), a water table 1.5 m deeper at the start, and its own forcing draw. Its dv/v
operator uses n_s = 1/2 in every layer and a reference profile built from 1.3 × the static Vs30;
the filter's base operator uses n_s = 1/3 and the static Vs30. Synthetic dv/v at 44 corridor
stations (3 × 3-cell footprints): a 3-day stack referenced to nature's September mean, AR(1)
errors (sd 0.02 %, 3-day e-folding, half shared across bands), a thermal term (0.005 % per °C on a
15-day moving average of air temperature) and a source artefact (−0.05 % at 4-8 Hz from 8 to 13
December, doubled at five river-side stations). Every third day the filter assimilates the
4-8 Hz band with R = (0.02 %)², white. Synthetic wells report daily with 0.25 m noise. Only one
of the corridor's real 2025-26 well sites lies in the zone, so the primary network is that one
well; a secondary network adds 40 historical deep-well locations. 1,503 shallow-well locations
are withheld and scored against nature; 60 of them qualify for the claim (more than X = 10 km
from the well, less than Y = 3 km from a station).

**What the synthetic dv/v looks like.** The clean 4-8 Hz signal over the scoring days has a
median standard deviation of 0.045 % across the 44 stations (0.071 % at the 12 sediment stations,
0.030 % at the 24 fractured-bedrock stations, 0.059 % at the 8 young-volcanic ones); 36 stations
exceed 0.02 %. The thermal term has a median sd of 0.026 %, comparable to the signal.

**Effective true gain.** Because the nature operator differs from the filter's, there is no exact
true g; the effective value is the least-squares fit of nature's clean 4-8 Hz stack on the
filter's operator applied to nature's state. For the base operator it is 1.01 (0.94-1.13 across
stations): the larger n_s of nature and its stiffer, deeper-reaching kernels nearly cancel. The
pre-registered mis-specified operator (E5: n_s = 1/6 and 0.6 × Vs30) also nearly cancels, at 0.86
(0.71-1.16). The single-factor variants carry the amplitude error: 1.89 (1.47-2.26) for n_s = 1/6
alone (E5a) and 0.46 (0.37-0.58) for 0.6 × Vs30 alone (E5b). I did not foresee the cancellation
when I wrote the pre-registration.

### The pre-registered claim fails

"Wells + dv/v beats wells only at withheld points more than 10 km from any assimilated well and
less than 3 km from a station, by more than 10 % in the mean CRPS of water-table depth."

| run | CRPS, 60 qualifying points (m) | RMSE (m) | ensemble spread (m) | spread / RMSE | CRPS, all 1,503 points (m) |
|---|---|---|---|---|---|
| E1 open loop | 0.619 | 0.946 | 0.829 | 0.88 | 0.665 |
| E2 wells only | 0.620 | 0.947 | 0.827 | 0.87 | 0.631 |
| E3 wells + dv/v | 0.872 | 1.147 | 0.567 | 0.49 | 0.656 |
| E4 dv/v only | 0.872 | 1.147 | 0.567 | 0.49 | 0.692 |
| E5 wells + dv/v, mis-specified | 0.873 | 1.155 | 0.553 | 0.48 | 0.655 |
| E5a n_s = 1/6 only | 0.712 | 0.987 | 0.593 | 0.60 | 0.647 |
| E5b 0.6 × Vs30 only | 0.973 | 1.257 | 0.550 | 0.44 | 0.654 |

E3 against E2 at the qualifying points: relative CRPS reduction −40.7 %, 95 % bootstrap interval
over points [−58.1 %, −24.1 %]; 45 % of the points are better in E3. **Verdict: FAIL.** The
CRPS went up, not down by 10 % or more, and the interval lies entirely on the side of a worse
CRPS. dv/v made the water table worse where it was supposed to help.

Other comparisons, same rule:

- E2 equals E1 at the qualifying points (−0.1 %), as it must: the one well is more than 10 km
  away and its taper is zero there. Over all withheld points the well helps by 5.1 %
  ([4.1 %, 6.2 %]), near itself.
- Over all 1,503 withheld points dv/v also hurts: E3 against E2 −4.0 % ([−5.1 %, −2.8 %]).
- The damage is near stations. Far from the well (more than 10 km), E3's CRPS is 0.871, 0.908 and
  0.847 m at 0-1, 1-2 and 2-3 km from a station against 0.573, 0.536 and 0.690 m for E2; 0.686
  against 0.644 m at 3-5 km; equal beyond 5 km.
- E5 (mis-specified) scores like E3 (−0.1 %, [−3.2 %, +2.3 %]). E5a (n_s = 1/6 only), whose
  operator is half as sensitive as nature's, is less bad than E3: −14.8 % against E2
  ([−32.5 %, −0.2 %]).
- E5b (0.6 × Vs30 only), whose operator is about twice as sensitive as nature's, is the worst:
  −57.0 % against E2 ([−71.3 %, −43.2 %]); its station-cluster interval, [−96.6 %, −3.6 %], also
  lies wholly on the worse side.
- <<E2d/E3d pending>>

**dv/v innovations (scoring days, before each analysis).** In the open loop the 4-8 Hz innovation
mean is −0.070 % and the normalised innovation variance (NIV) 0.31: the forecast spread, which
includes the offset prior, is wider than the misfit. In E3 the assimilated band's mean falls to
−0.009 % and its NIV rises to 1.39, so the filter fits the 4-8 Hz data closely and is
overconfident about it. The held-back bands keep a bias in E3 (−0.026 % at 1-2 Hz, −0.031 % at
2-4 Hz; NIV 0.22 and 0.38). E3 assimilated 2,242 dv/v samples and rejected 2 at the 5 σ gross-error
check.

**Estimated gain and offset, last day, the 36 stations whose signal exceeds 0.02 %.**

| run | median g_eff | median g_est / g_eff (IQR) | within 30 % of g_eff | same, for the prior |
|---|---|---|---|---|
| E3 | 1.01 | 0.97 (0.82-1.24) | 64 % | 89 % |
| E5 | 0.87 | 1.04 (0.93-1.23) | 67 % | 47 % |
| E5a | 1.90 | 0.89 (0.64-0.98) | 67 % | 19 % |
| E5b | 0.47 | 1.10 (0.88-1.43) | 53 % | 0 % |

The secondary criterion (|g_est / g_eff − 1| < 0.3 at half or more of these stations) passes in
all four. Where the prior gain is far off (E5a, E5b) the filter moves it most of the way; where the
prior is already right (E3) the estimate spreads away from it. The offsets are not recovered: the
effective true offset (fit together with g_eff) has a median of −0.17 % (−0.70 to −0.10 %), the
estimates a median of −0.05 % (−0.34 to +0.16 %), and the two are uncorrelated across stations
(r = −0.03 in E3).

### Why it fails (exploratory, added after the result)

dv/v is relative: each station's series is referenced to nature's own September mean, so it says
how much the water table moved, not where it is. Two facts of this nature run then matter. Nature
started 1.5 m deeper than the filter, so at the qualifying points the open loop is too shallow, by
1.26 m in September. And nature, with half the specific yield, rises more over the winter than the
filter does (at the qualifying points, −1.15 m from the September mean to the scoring days in
nature, −0.68 m in E2). The two errors have opposite signs, so E2's level error shrinks over the
winter (−0.51 m in January) without any information about the level: the errors compensate.

dv/v corrects the change, and where it does, it removes the compensation. By nearest station:

| station (lithology) | qualifying points | CRPS E2 → E3 (m) | water-table change, Sep → Jan: nature / E2 / E3 (m) | level bias in January, E2 / E3 (m) |
|---|---|---|---|---|
| PCFR (sediment) | 28 | 0.65 → 1.21 | −1.12 / −0.62 / −1.01 | −0.75 / −1.28 |
| STOR (fractured bedrock) | 22 | 0.61 → 0.45 | −1.68 / −1.03 / −0.87 | −0.59 / −0.36 |
| KAVK (sediment) | 3 | 0.69 → 1.76 | −2.10 / −1.24 / −2.39 | −0.53 / −2.03 |
| LON (fractured bedrock) | 3 | 0.43 → 0.28 | −4.88 / −2.68 / −3.82 | +1.01 / +0.27 |
| ELBE (fractured bedrock) | 3 | 0.47 → 0.48 | | +1.08 / +0.73 |
| GTWY (sediment) | 1 | 0.99 → 0.88 | | −1.06 / −0.93 |

(Bias is filter minus nature; negative is too shallow.) At PCFR, E3 gets the change nearly right
and keeps the September level error, with a smaller spread, so its CRPS is worse. At STOR the
station's own footprint did not move (nature: 7.53 m in September, 7.60 m in January) while its
qualifying points rose 1.68 m; dv/v there holds the points back, which happens to reduce their
level error. So the level score rewards dv/v where the footprint does not represent the points
and penalises it where it does. I would not read either cluster as dv/v working or failing.

A second, separate weakness: the filter's operator gives dv/v relative to a fixed reference state
(θ at field capacity, the wt0 water table), and the offset alone has to reconcile that with the
observations' reference. The effective offset has a median of −0.17 %, against a prior sd of
0.1 % (about 0.3 m of water table in sediment). A prior that narrow lets the filter read the
September observations partly as an absolute level. The overconfidence in E3 (spread / RMSE 0.49
at the qualifying points, 4-8 Hz NIV 1.39) is consistent with that.

Two exploratory checks, neither part of the claim:

- **Score the change instead of the level.** CRPS of the water-table change since each run's own
  September mean, against nature's change, at the same points and days. E3 against E2: +10.5 %
  (0.385 against 0.430 m), point-bootstrap interval [−5.0 %, +23.8 %]. E5 +17.4 % and E5a +20.8 %,
  with point intervals above zero ([2.0 %, 29.6 %], [5.4 %, 34.1 %]); E5b +1.9 %
  ([−15.9 %, +17.2 %]). The mean change at the qualifying points is −1.15 m in nature, −0.68 m in
  E2 and −0.90 m in E3.
- **Resample stations, not points.** 50 of the 60 qualifying points lie near two stations (PCFR,
  28; STOR, 22), so the point bootstrap treats correlated points as independent. Resampling the
  six nearest-station clusters instead, every interval above includes zero: level E3 against E2
  [−90 %, +24 %]; change E3 against E2 [−9 %, +41 %], E5 [−4 %, +52 %], E5a [−10 %, +64 %],
  E5b [−14 %, +25 %]. The one exception is E5b's level, above.

So with this geometry the OSSE cannot distinguish a 10 % effect either way once the clustering is
accounted for. The account above is consistent with the numbers; it is not proof.

**Test of the offset-prior part: run E3o**, E3 with the offset prior widened from 0.1 % to 0.5 %
(the prior water-table spread of 1 m times the 4-8 Hz sediment response). If the narrow prior made
the filter treat dv/v partly as an absolute level, E3o should be less overconfident and keep the
change information. It cannot remove the compensating-error effect, which belongs to the nature
run, not to the filter. <<E3o pending>>

**What I would change in the design**, for the PI to decide: score the change as well as the
level, since relative dv/v can only inform the change; build the nature run so that level and
change errors are not tied together by construction (or test each separately); reference the
filter's prediction the way the measurement is referenced, by subtracting each member's own mean
operator output over the reference window, so the offset only carries non-hydrological drift, or
set the offset prior from the prior spread of the reference state; and use more qualifying
stations, or a station-cluster bootstrap in the pass rule.

### Figures

All in `figures/` of the OSSE run directory, each labelled "synthetic OSSE": `osse_map.png` (the
geometry), `osse_dvv_series.png` (4-8 Hz dv/v, nature, observations and the E2 and E3 forecasts at
the three stations with the largest signal), `osse_wt_series.png` (water table at the three
qualifying points nearest a station), `osse_crps_distance.png` and `osse_gain_offset.png`.

## 7. Limitations and open choices

- **Synthetic only.** Nothing here uses real station dv/v (Stage 4).
- **Nominal mechanics.** The material table, the suction-stress model and the stress exponents are
  nominal. n_s in rock is the least constrained number in the chain and changes the rock response
  by a factor 3 to 10.
- **The OSSE's n_s applies to every layer**, rock included. That makes rock stations in both the
  nature run and the filter far more stress-sensitive than the material defaults.
- **The 30 m hydrology cut-off** is a choice; 100 m nearly doubles the 4-8 Hz sediment response.
- **The deep profile** below 30 m is a generic gradient, not a site model. It shapes the 1-2 Hz
  kernels most.
- **wt0** in the OSSE is the TOPMODEL fallback, because the inputs manifest does not stage the
  well-based baseline. Nature and filter share it, so the OSSE comparison is internally consistent,
  but absolute depths are not those of the real zone.
- **The dv/v error model** (0.02 % sd, AR(1) with a 3-day e-folding time, half common across bands)
  is assumed, not measured.
- **One band assimilated.** The OSSE assimilates 4-8 Hz only; the bands at one station share errors
  and the filter has no cross-band error covariance.

## 8. How to run

```bash
pixi run pytest tests/test_hydroseismic_operator.py tests/test_soil_state_enkf_dvv.py \
    tests/test_codameter_contract.py -q -p no:cacheprovider
pixi run python scripts/dvv_operator_table.py --out DIR/table
pixi run python scripts/osse_dvv.py setup  --out DIR/osse
pixi run python scripts/osse_dvv.py nature --out DIR/osse
pixi run python scripts/osse_dvv.py run    --out DIR/osse --exp E3     # E1 ... E5b, E2d, E3d
pixi run python scripts/osse_dvv.py score  --out DIR/osse
pixi run python scripts/osse_dvv_figures.py --out DIR/osse
```

Kernels are cached per reference model under `DIR/osse/kernels` (a hash of the model), so a second
setup is fast. Each experiment takes 4-8 minutes on 4 threads for the 153-day window.

## References

- Lu, N., Godt, J. W. and Wu, D. T. (2010). A closed-form equation for effective stress in
  unsaturated soil. *Water Resources Research* 46, W05515.
- Wald, D. J. and Allen, T. I. (2007). Topographic slope as a proxy for seismic site conditions and
  amplification. *Bulletin of the Seismological Society of America* 97, 1379-1395.
- Whitaker, J. S. and Hamill, T. M. (2002). Ensemble data assimilation without perturbed
  observations. *Monthly Weather Review* 130, 1913-1924.
- Clements, T. and Denolle, M. A. (2018). Tracking groundwater levels using the ambient seismic
  field. *Geophysical Research Letters* 45, doi:10.1029/2018GL077706.
- disba: Luu, K. (2021). disba: Numba-accelerated computation of surface wave dispersion.
  doi:10.5281/zenodo.3987395.
