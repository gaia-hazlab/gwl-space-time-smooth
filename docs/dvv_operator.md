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
Only Vs changes in this chain; Section 4 shows what leaving out Vp and density costs.

Signs, checked in `tests/test_hydroseismic_operator.py`: a water-table rise lowers σ′ and gives
dv/v < 0; a snow load raises σ′ and gives dv/v > 0; a wetter root zone gives dv/v < 0 in the
sediment test column (but see Section 4: that sign depends on the model).

## 2. Kernels

**Phase velocity, not group velocity.** If every velocity in a layered model is scaled by
(1 + ε), the wavefield is the same function of scaled time, and coda stretching returns ε. At a
fixed frequency the same scaling changes the Rayleigh phase velocity by δc/c = ε c/U, where U is
the group velocity; an arrival at lapse time t = x/U then moves by δt/t = −(U/c) δc/c = −ε. So
stretching a surface-wave coda at fixed frequency measures (U/c) δc/c, a phase-velocity quantity.
The kernel here is K_i(f) = (Vs_i/c) ∂c/∂Vs_i for each layer, from disba's fundamental-mode
Rayleigh dispersion by central differences (perturbation 3 %; disba's root tolerance is 1e-6
relative, and a one-sided difference was off by 9 % on the thin top layers, the central one by
0.3 %). Each frequency's kernel is divided by its own sum, and the band kernel is the mean over 3
log-spaced frequencies inside the band. A uniform δln Vs = ε therefore gives dv/v_b = ε in every
band.

`codameter.uq_depth.band_sensitivity_matrix` (versions 0.1.0 to 0.4.0) does something different:
it takes disba's group-velocity kernel ∂U/∂Vs, multiplies by Vs/c and normalises by the sum of
absolute values. Group-velocity kernels change sign with depth, which is what issue #247 found
(row sums 0.951, −0.152, 0.445, 0.663). This operator does not call that function. The upstream
fix belongs in codameter; reporting it there is a decision for the PI.

**What the normalisation drops.** Only Vs is perturbed. With Vp and ρ fixed, a uniform ε gives a
stretching dv/v of `vs_share` × ε, where vs_share = (U/c) Σ K_i. Over the 12 class columns behind the
table in Section 4 (4 classes × 3 water-table depths) it is 0.91 to 0.98; on some OSSE station
columns it falls to 0.75 at 1-2 Hz. The per-station gain g absorbs it, along with errors in n_s and
in the profile.

**Check against direct disba runs.** For a 0.5 % δln Vs in the top 5 m, in 5-30 m, and for the
δln Vs of a 1 m water-table rise, K_b · δln Vs agrees with a central difference of ln c from disba
on the perturbed profile to within 0.5 % (relative) in all three bands (the test's tolerance), in a
sediment column (Vs30 400 m/s) and in a fractured-bedrock column (747 m/s). The test uses a coarser
layer grid than the default and 2 frequencies per band, to run in seconds; on the production grid
it has not been run. Both sides use disba with Vp and ρ fixed, so the check confirms the
linearisation, not the physics.

**Which waves.** The operator's kernels are for the fundamental Rayleigh mode. `phase_kernel` also
takes `wave="love"` (added 2026-12-09); Section 4b compares the two. Overtones and body waves are
not in either. Obermann et al. (2013) found in numerical tests that coda sensitivity mixes
surface- and body-wave kernels, with the body-wave share growing with lapse time. If the 4-8 Hz coda
at these stations is mostly scattered body waves or higher modes, its depth sensitivity differs from
the one used here. Nothing here tests that.

**Grid.** 0.25 m layers to 5 m, 0.5 m to 10 m, 1 m to 30 m, then 2, 5, 10, 25, 50 and 100 m
layers to 2 km over a half-space (Vs 3400, Vp 5800 m/s, ρ 2700 kg/m³, or the value of the layer
above where that is higher, as for CRBG density). Bands 1-2, 2-4 and 4-8 Hz.

## 3. Reference profile

The top 30 m come from `near_surface_mechanics.column_properties` at the station cell's reference
state (θ at field capacity, the wt0 water table), anchored so that its Vs30 equals the cell's
static Vs30 (Wald and Allen 2007 slope proxy). Below 30 m Vs follows a linear gradient through
(30 m, the column's Vs at 30 m), (550 m, max(2 Vs30, 800 m/s)) and (2550 m, 2200 m/s), the node
values of `dvv.pnw_velocity_profile` [provisional, chosen by the agent], and never decreases with
depth (at stiff sites 2 Vs30 exceeds the 2200 m/s node). Vp is max(1.9 Vs,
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
  −0.092. In a connected hydrostatic aquifer a 1 m rise lowers σ′ by the same amount at every
  depth below the water table: 7.9 kPa in this sediment column and 9.4 kPa in fractured bedrock
  (9.8 kPa of pore pressure, less the weight of the water the rise adds to the unsaturated zone).
  The relative change decays only as 1/z, so the deep part of the kernel sees it. Whether the
  aquifer is connected and hydrostatic below 30 m is a hydrogeological question this model does
  not answer.
- Most of the response comes from below the water table. In the sediment column at 4-8 Hz, 82 % of
  the response to a rise from 5 to 4 m comes from 5-30 m, where only the pore pressure changes,
  7 % from the metre that saturates and 11 % from 1-4 m (71 %, 12 % and 17 % in fractured
  bedrock). So the operator reads pore pressure in the saturated column down to 30 m. That equals
  the water-table change only if the column is hydraulically connected. Under a confining layer,
  or below a perched table, the 5-30 m part would follow the head of the lower unit instead.

**Soil moisture is not observable with these bands on this profile.** A +0.1 change in root-zone θ
moves dv/v by at most 0.016 % in the table above, and by at most 0.075 % anywhere in the full table (sediment,
10 m water table, n_s = 1/2, 4-8 Hz). Its sign depends on the model. Wetting the top metre lowers
its suction stress, which slows the ground there; the added weight of the water raises σ′ at every
depth below, which speeds it up. Which wins depends on n_s in the substrate and on the cut-off. In
sediment at a 5 m water table with material n_s, the net at 4-8 Hz is −0.016 % with a 30 m cut-off
and +0.011 % with a 100 m cut-off; in fractured bedrock with n_s = 1/2 it is positive in every
band. A response whose sign turns on an unconstrained modelling choice is not a usable constraint
on θ, so for the 1-8 Hz bands the filter lets dv/v update the water table only
(`DvvConfig.update_vars = ("h",)`), not S. This holds for one kernel shape: Rayleigh waves on the
stiff class profile, nothing above 8 Hz. Section 4b repeats the calculation on softer profiles, for
Love waves and up to 16 Hz. Above 8 Hz it no longer holds.

**Vp and density, which the operator leaves out.** The kernels perturb Vs only. But
`near_surface_mechanics.column_properties` also moves Vp (Gassmann with Brie fluid mixing, so Vp
jumps where a layer saturates) and density with the water table. `scripts/dvv_operator_vp_check.py`
computes, with disba on the full profiles of the four class columns, the stretching dv/v of a 1 m
rise two ways: with only Vs changing (what the kernels represent) and with Vs, Vp and ρ all
changing. Ratio of the second to the first, 4-8 Hz (`vp_check.csv` in the run directory has all
bands):

| column | water table 2 m | 5 m | 10 m |
|---|---|---|---|
| unconsolidated | 1.03 | 0.71 | −0.06 |
| fractured bedrock | 1.00 | −1.78 | −5.03 |
| young volcanic | 1.00 | −0.90 | −2.48 |
| CRBG | 0.86 | −4.98 | −9.71 |

At a 2 m water table the omission costs little in every class. In sediment at 5 m it removes 29 %
of the 4-8 Hz response. In all three rock classes at 5 and 10 m, and in sediment at 10 m, it
reverses the sign: in sediment at 10 m the response is −0.18 % per m from Vs alone and +0.012 %
with Vp and ρ; in fractured bedrock at 5 m, −0.033 and +0.059 %. The Vp and density changes of the
layer that saturates outweigh the effective-stress change there; I did not separate the Vp term
from the density term. (The Vs-only numbers here come from `column_properties`' own Vs and differ
from the table above by a few per cent, −0.289 against −0.298 % per m in sediment at 5 m.) I have
not checked whether the size of the Vp jump in `column_properties` is right. Both nature and filter
in the OSSE use the Vs-only operator, so the OSSE is self-consistent; real dv/v would carry the
full effect. Extending the operator to Vp and ρ is for the PI to decide.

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

## 4b. Sensitivity by frequency and depth

Added 2026-12-09 by Claude (Claude Code, AI-assisted), after the PI questioned the small top-metre
share in Section 4: soils near the surface are slow, and a slow layer holds surface waves near the
surface. `scripts/dvv_operator_sensitivity.py` repeats the kernel and the Section 4 response on five
profiles, for fundamental-mode Rayleigh and Love waves, at the three frequencies of each band from
1-2 to 8-16 Hz. It uses this operator's kernel (`phase_kernel`), layer grid and mechanics; only the
profile, the wave type and the bands change. Outputs are in `sensitivity/` in the run directory.

The profiles: the sediment reference of Section 4 (Vs30 487 m/s, 294 m/s at 0.5 m), and four soft
ones. Two have 100 and 150 m/s at the surface with a (1 + z)^0.3 gradient (Vs30 209 and 313 m/s).
One has Vs = 150 z^(1/6), 150 m/s at 1 m (Vs30 221 m/s). The last has 2 m of 120 m/s soil over
400 m/s (Vs30 383 m/s). Above the 5 m water table Vp = max(2 Vs, 300 m/s), below it
max(1500 m/s, 2 Vs); density 1700 and 2000 kg/m³.

**Where the sensitivity sits.** Median depth of the phase kernel and its share in the top metre, per
frequency. "Soft" is the range over the four soft profiles.

| f (Hz) | median depth (m), reference, Rayleigh | median depth (m), soft, Rayleigh / Love | top 1 m (%), reference, Rayleigh | top 1 m (%), soft, Rayleigh / Love |
|---|---|---|---|---|
| 1.1 | 236 | 101–234 / 48–121 | 0.1 | 0.0–0.1 / 0.0–0.3 |
| 1.4 | 179 | 72–171 / 36–84 | 0.1 | 0.0–0.2 / 0.0–0.4 |
| 1.8 | 137 | 62–213 / 26–60 | 0.1 | 0.0–0.2 / 0.0–0.6 |
| 2.2 | 106 | 47–128 / 19–44 | 0.2 | 0.0–0.3 / 0.1–0.9 |
| 2.8 | 83 | 36–86 / 14–33 | 0.2 | 0.0–0.5 / 0.1–1.5 |
| 3.6 | 65 | 28–62 / 11–26 | 0.3 | 0.1–0.8 / 0.2–2.5 |
| 4.5 | 51 | 21–45 / 8–20 | 0.4 | 0.1–1.2 / 0.3–3.9 |
| 5.7 | 40 | 15–34 / 6–15 | 0.6 | 0.2–2.0 / 0.6–6.1 |
| 7.1 | 31 | 11–26 / 4–11 | 0.8 | 0.5–3.1 / 1.2–9.5 |
| 9.0 | 24 | 8–19 / 3–8 | 1.1 | 1.1–4.3 / 2.7–14.2 |
| 11.3 | 18 | 6–15 / 2–4 | 1.7 | 2.6–5.4 / 8.0–20.3 |
| 14.3 | 13 | 4–10 / 2–3 | 2.4 | 3.7–12.1 / 15.5–27.8 |

The depth a band sees is set by its frequency and by how slow the top few metres are. At the same
frequency the two softest profiles put the Rayleigh median depth at 0.3-0.6 times the reference
value, and Love waves put it at a median 0.4 times the Rayleigh value (0.2 to 1.2 over all cases). A thin soft layer
traps energy only above about Vs / 4H, 15 Hz for 2 m of 120 m/s soil: that profile's Rayleigh
top-metre share is 0.5 % at 7.1 Hz and 12.1 % at 14.3 Hz. Its Rayleigh median depth is not
monotonic between 1.1 and 2.2 Hz (101, 72, 213 and 128 m); I did not check whether the fundamental
mode osculates with the first overtone there.

**What the operator then reports.** The Section 4 sediment column (water table 5 m, θ 0.25), with
each profile's band kernels in place of the reference ones. The mechanics, and so δln Vs(z), are the
same for every profile. θ: % per +0.1 in root-zone θ, the range over n_s (material, 1/2) and
cut-off (30, 100 m). Water table: % per metre of rise, material n_s and 30 m cut-off.

| band | reference, Rayleigh | reference, Love | soft, Rayleigh | soft, Love |
|---|---|---|---|---|
| 1-2 Hz, θ | −0.003 to +0.004 | +0.003 to +0.022 | −0.008 to +0.024 | +0.004 to +0.042 |
| 2-4 Hz, θ | −0.014 to +0.012 | +0.004 to +0.035 | −0.025 to +0.023 | −0.051 to +0.072 |
| 4-8 Hz, θ | −0.034 to +0.011 | −0.024 to +0.022 | −0.141 to +0.047 | −0.519 to +0.090 |
| 8-16 Hz, θ | −0.104 to −0.043 | −0.240 to −0.128 | −0.506 to −0.090 | −2.139 to −0.642 |
| 1-2 Hz, water table | −0.06 | −0.16 | −0.13 to −0.05 | −0.45 to −0.15 |
| 2-4 Hz, water table | −0.12 | −0.38 | −0.31 to −0.07 | −1.09 to −0.51 |
| 4-8 Hz, water table | −0.30 | −0.89 | −0.96 to −0.35 | −1.69 to −1.08 |
| 8-16 Hz, water table | −0.86 | −1.53 | −1.89 to −0.97 | −1.77 to −1.56 |

The reference Rayleigh rows at 1-8 Hz reproduce the Section 4 table.

**What changes in the conclusion.**

- Below 4 Hz nothing changes. The top metre holds at most 2.5 % of the kernel on any profile, and
  the θ response stays between −0.05 and +0.07 % per +0.1, with a sign set by n_s and the cut-off.
- At 4-8 Hz it depends on the profile. On the two softest (100 m/s at the surface, and z^(1/6)) the θ
  response is −0.05 to −0.52 % per +0.1 and negative under every n_s and cut-off. On the other three
  its sign still turns.
- At 8-16 Hz the θ response is negative in all 40 cases (5 profiles, 2 wave types, 2 n_s, 2
  cut-offs): −0.04 to −2.1 % per +0.1, and −0.04 to −0.24 % on the reference profile itself. The
  kernel now sits in the root zone, so the weaker, wetter top metre outweighs the load added below.
  Against the 0.01-0.05 % daily error the design assumes, that is observable.
- The water-table response also grows with frequency and softness, to −0.9 to −1.9 % per metre at
  8-16 Hz.

So "soil moisture is not observable" is a statement about 1-4 Hz, and about this OSSE's kernels
(stiff profile, Rayleigh, 1-8 Hz). It is not a property of dv/v. On these numbers an 8-16 Hz band
would constrain root-zone θ with a sign the modelling choices do not flip, and a 4-8 Hz band would on
the softest soils. The filter has neither, and `update_vars` stays `("h",)` for the bands it has.

**What this does not test.** Whether an 8-16 Hz coda is coherent at these stations and distances
(the Rainier dv/v in hand is 2-4 Hz). Overtones and body waves, which deepen the sensitivity
(Obermann et al. 2013); which wave type dominates depends on the components correlated. The size of
δln Vs near the surface, which comes from the Lu-Godt-Wu suction stress with n_s 0.5 in the soil
and has not been checked against data. Vp and density, still left out; in the root zone wetting
changes both. The OSSE of Section 6 was not rerun with these kernels.

## 5. The filter hook (Stage 2)

`Obs(kind="dvv", var="dvv", ..., station=s, band=b)` is a new observation type in
`SoilStateEnKF`. After `attach_dvv(operator, footprints, DvvConfig(...))` the driver calls, each
day, `dvv_step()` after the forecast (the random walk of the offsets) and `push_dvv_history()`
after the analysis (the operator evaluated for every member and station, kept for the stack).
`predict(ob)` returns, per member, g_s × the 3-day mean of the operator output (the two stored
days and today's state) + o_s,b. It raises an error if no operator is attached or the station or
band index is out of range.

- **Gain and offset are augmented state**: g_s = exp(N(0, 0.5)) per station, o_s,b ~ N(0, 1e-3)
  per station and band, with a daily random walk of 2e-5 on o [all provisional, chosen by the
  agent]. They are updated with the same serial EnSRF gain as the state, without localisation.
  g has a floor of 0.05, applied to each member after every analysis, so the analysed g is not
  exactly lognormal.
- **Reference** (`DvvConfig.reference`, added after the review). With the default
  `"reference_state"` the prediction is relative to the operator's fixed reference column (θ at
  field capacity, the wt0 water table), so the offset o must also absorb the difference between
  that column and the state during the data's reference period. With `"member_window"` the driver
  opens and closes a reference window (`dvv_reference_start()` / `dvv_reference_end()`); each member
  stores its own mean stack over the window, and the prediction becomes g_s (H − H_ref) + o_s,b,
  which is how the data are referenced. dv/v cannot be assimilated until the window closes, and the
  stored reference is not updated by later analyses.
- **Localisation**: Gaspari-Cohn with half-width 3 km around the station for dv/v (5 km for wells).
  RTPS 0.5 relaxes the state and the parameters, g and o included. For a static parameter that keeps
  the spread wider than its posterior: in the gain-recovery test a reviewer found a final sd of g
  of 0.0053 with RTPS against 0.0019 without, with the mean unaffected.
- **Errors.** R is white. The filter does not know that the dv/v errors are correlated over 3 days
  and across bands, or that the data carry a thermal term. The 5σ gross-error check is not a
  defence against the storm artefact: in E3 it rejected 2 of the 88 samples in the artefact window
  (both at PR02, a river-side station with the doubled artefact) and passed the other 86.
- **What dv/v updates**: h only (Section 4).
- **What did not change**: `forecast()` is untouched (task D changes its time step). With no dv/v
  observation the analysis is identical to main's: `tests/test_soil_state_enkf_dvv.py` runs a frozen
  copy of main's predict/assimilate/RTPS/clip side by side with the new code for 10 days on a
  12 × 10 domain, with and without a dv/v operator attached, and asserts bit-for-bit equality. A
  reviewer also ran main's own code at 29ab772 on the same case and got identical arrays.
- **Tests of the estimator**: in a linear-Gaussian case with n = 4000 members the EnSRF update
  matches the Kalman update to rtol 1e-9 (for a scalar observation that is an algebraic identity,
  so it checks the code, not the estimator) and the analytic posterior to 0.03 sd; with a known g = 1.6
  and o = (2e-3, −1e-3, 5e-4) the filter recovers g = 1.592 and o within 4e-5; the normalised
  innovation variance over 449 dv/v observations is 0.88 (test bounds 0.75-1.35). Added after
  the review: with stack_days = 3, two stations, a two-cell footprint, wells and dv/v assimilated
  daily and RTPS on, the prediction equals g × the trailing mean of the operator on each member's
  footprint water table + o, to 1e-12. In a linear twin where every member carries the same 0.5 m
  level error and the true gain is 1.3, `"member_window"` leaves the level nearly alone (mean
  increment 0.013 m per analysis) and finds g = 1.296; `"reference_state"` moves it by 0.47 m per
  analysis and ends at g = 0.71.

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
exceed 0.02 %. The thermal term is smaller: a median sd of 0.0067 % over the scoring days and
0.026 % over the whole run, against 0.060 % for the clean signal over the whole run. (An earlier
draft set the whole-run thermal figure against the scoring-day signal and called them comparable.
They are not.) All numbers in this section are in `scores.json`, most under `diagnostics`.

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
CRPS. Over the qualifying points as a whole, dv/v made the water-table estimate worse where it was
supposed to help. By nearest station it was worse near PCFR and KAVK (sediment) and better near
STOR and LON (fractured bedrock); the table under "Why it fails" has the breakdown.

E4 (dv/v only) scores the same as E3 at the qualifying points (0.8722 against 0.8723 m): the one
well plays no part there, so the claim reduces to dv/v against the open loop. The root-zone θ RMSE
at the qualifying points is 0.107 in every real-network run, since dv/v updates h only (0.116 in
E2d).

Other comparisons, same rule:

- E2 and E1 differ by −0.1 % at the qualifying points, where the well's taper is zero. The
  difference comes from RTPS, which rewrites every cell after any analysis and so changes cells
  the well cannot reach at round-off level (Section 7); I did not trace how that grows to 0.1 %.
  Over all withheld points the well helps by 5.1 % ([4.1 %, 6.2 %]), near itself.
- Over all 1,503 withheld points dv/v also hurts: E3 against E2 −4.0 % ([−5.1 %, −2.8 %]).
- The damage is near stations. Far from the well (more than 10 km), E3's CRPS is 0.871, 0.908 and
  0.847 m at 0-1, 1-2 and 2-3 km from a station against 0.573, 0.536 and 0.690 m for E2; 0.686
  against 0.644 m at 3-5 km; equal beyond 5 km.
- E5 (mis-specified) scores like E3 (−0.1 %, [−3.2 %, +2.3 %]). E5a (n_s = 1/6 only), whose
  operator is half as sensitive as nature's, is less bad than E3: −14.8 % against E2
  ([−32.5 %, −0.2 %]).
- E5b (0.6 × Vs30 only), whose operator is about twice as sensitive as nature's, is the worst:
  −57.0 % against E2 ([−71.3 %, −43.2 %]). Its station-cluster interval, [−96.6 %, −3.6 %], also
  lies wholly on the worse side, but with six clusters, two of which hold 50 of the 60 points,
  that interval is itself unreliable.
- The secondary network (the real well plus 40 synthetic deep-well locations; E2d, E3d) leaves only
  10 qualifying points, the minimum the pass rule allows, so by the pre-registration this pair does
  not decide the claim. E3d against E2d there: −46.7 % ([−103.4 %, +7.0 %]). Over all 1,503 points
  the 41 wells cut the CRPS by 51.4 % against the open loop (E2d against E1, [49.6 %, 53.2 %]), and
  adding dv/v costs 4.8 % ([−6.6 %, −3.1 %]). At the 10 points E3d equals E3 exactly: they lie more
  than 10 km from every well, where the wells' taper is zero.

**dv/v innovations (scoring days, before each analysis).** In the open loop the 4-8 Hz innovation
mean is −0.070 % and the normalised innovation variance (NIV) 0.31: the forecast spread, which
includes the offset prior, is wider than the misfit. In E3 the assimilated band's mean falls to
−0.009 % and its NIV rises to 1.39, so the filter fits the 4-8 Hz data closely and is
overconfident about it. The held-back bands keep a bias in E3 (−0.026 % at 1-2 Hz, −0.031 % at
2-4 Hz; NIV 0.22 and 0.38). E3 assimilated 2,242 dv/v samples and rejected 2 at the 5 σ gross-error
check.

**Estimated gain and offset, last day, the 36 stations whose signal exceeds 0.02 %.** "Same,
for the prior" uses each station's prior ensemble mean of g, as drawn on day 0.

| run | median g_eff | median g_est / g_eff (IQR) | within 30 % of g_eff | same, for the prior |
|---|---|---|---|---|
| E3 | 1.01 | 0.97 (0.82-1.24) | 64 % | 89 % |
| E5 | 0.87 | 1.04 (0.93-1.23) | 67 % | 47 % |
| E5a | 1.90 | 0.89 (0.64-0.98) | 67 % | 19 % |
| E5b | 0.47 | 1.10 (0.88-1.43) | 53 % | 0 % |
| E3o (exploratory) | 1.01 | 1.08 (0.91-1.27) | 72 % | 89 % |
| E3r (exploratory) | 1.01 | 0.90 (0.80-1.12) | 64 % | 89 % |
| E3c (exploratory) | 1.01 | 1.07 (0.90-1.27) | 61 % | 89 % |

The secondary criterion (|g_est / g_eff − 1| < 0.3 at half or more of these stations) passes in
the four pre-registered runs, but it says little: in E3 the prior already passes it, by a wider
margin (89 % against 64 %). Where the prior gain is far off (E5a, E5b) the filter moves it most of
the way; where the prior is already right (E3) the estimate spreads away from it. The offsets are
not recovered: the effective true offset (fit together with g_eff) has a median of −0.17 % (−0.70
to −0.10 %), the estimates a median of −0.05 % (−0.34 to +0.16 %), and the two are uncorrelated
across stations (r = −0.03 in E3). In E3r the effective offset is near zero by construction
(median +0.002 %, −0.006 to +0.011 %), and the estimates scatter around it (median +0.006 %,
−0.10 to +0.13 %).

### Why it fails (exploratory, added after the result)

Everything below was added after the claim failed. Three runs, each E3 with one change and each
logged in the pre-registration before it ran, test the explanations the reviewers and I proposed.
None of them changes the verdict.

**The reference.** dv/v is relative: each station's synthetic series is referenced to nature's
mean stack over September, so it says how much the water table has moved since then, not where it
is. The filter's operator, as pre-registered, gives dv/v relative to a fixed reference state
instead (θ at field capacity, the wt0 water table), and only the offset o can reconcile the two.
The effective offset has a median of −0.17 % (−0.70 to −0.10 % across the 36 strong stations),
against a prior sd of 0.1 % (about 0.5 m of water table in sediment and 1 m in fractured bedrock
under the filter's n_s = 1/3, whose 4-8 Hz responses are −0.21 and −0.10 % per m). The September
data are near zero by construction, and the filter reads them partly as a level: at the qualifying
points E3's ensemble spread is already 0.711 m in September, against 0.883 m in E2, with the same
bias (−1.288 against −1.256 m).

**Three tests**, each E3 with one change:

| run | the one change | CRPS, 60 qualifying points (m) | against E2 | September spread (m) | change CRPS against E2 |
|---|---|---|---|---|---|
| E2 | (wells only, for reference) | 0.620 | | 0.883 | |
| E3 | | 0.872 | −40.7 % [−58.1, −24.1] | 0.711 | +10.5 % [−5.0, +23.8] |
| E3o | offset prior sd 0.1 → 0.5 % | 0.637 | −2.8 % [−10.4, +4.2] | 0.701 | +16.0 % [7.6, 23.6] |
| E3r | prediction referenced to each member's September mean | 0.619 | +0.1 % [−3.6, +3.5] | 0.883 | +13.2 % [2.1, 22.8] |
| E3c | data without the thermal term and the storm artefact | 0.924 | −49.1 % [−65.5, −35.2] | 0.706 | +5.3 % [−5.2, +14.3] |

Intervals are point-bootstrap 95 % intervals, in per cent. "Change CRPS" scores the water-table
change since each run's own September mean against nature's change. What the three runs say, read
as consistent with a mechanism rather than proof of one:

- **The reference mismatch accounts for nearly all of the level damage.** Widening the offset
  prior (E3o) or referencing the prediction the way the data are referenced (E3r) brings the level
  CRPS back to E2's, and E3r does it without narrowing the September spread at all. Neither gains
  the 10 % the claim asks for. A relative observation does not carry the level, so I would not
  expect it to.
- **The non-hydrological terms in the data are not the cause.** Without the thermal term and the
  artefact (E3c) the level is slightly worse than in E3 (−5.9 %, [−11.5 %, −0.9 %]) and the
  September bias grows from −1.288 to −1.391 m. The thermal term is positive in September and may
  have partly offset the reference pull in E3; I did not test that.
- **dv/v carries change information once the level is handled.** The change CRPS beats E2 by
  16.0 % in E3o and 13.2 % in E3r, with point intervals above zero. Resampling the six
  nearest-station clusters instead, E3o's interval stays above zero ([1.5 %, 36.3 %]) and E3r's
  does not ([−6.5 %, +46.1 %]).
- **E3r is not a finished filter.** Its 4-8 Hz innovations are much larger than its forecast
  spread allows (NIV 2.72 over the scoring days, mean −0.041 %); they are correlated from one
  observation day to the next (lag-1 autocorrelation, median over stations, 0.47); its offset
  follows the thermal term more closely than E3's (median r 0.54 against 0.41); and 27 samples
  failed the 5σ check (2 in E3). In `osse_dvv_series.png` its forecast falls behind the data at
  GTWY and KAUT from late November. With the level spread gone from the prediction, the dv/v spread
  holds only the spread of changes since September, which is narrower than this nature run's change
  error, and R is white with no thermal term. Both need work before E3r's design is used.

**Compensating errors.** Two facts of this nature run make the level score hard to read. Nature
started 1.5 m deeper than the filter, so at the qualifying points the open loop is too shallow, by
1.26 m in September. And nature, with half the specific yield, rises more over the winter than the
filter does (at the qualifying points, −1.15 m from the September mean to the scoring days in
nature, −0.68 m in E2). The two errors have opposite signs, so E2's level error shrinks over the
winter (−0.51 m in January) without any information about the level. A run that corrects the
change removes that compensation. By nearest station (bias is filter minus nature; negative is too
shallow):

| station (lithology) | qualifying points | CRPS E2 / E3 / E3r (m) | change Sep → Jan: nature / E2 / E3 / E3r (m) | January bias E2 / E3 / E3r (m) |
|---|---|---|---|---|
| PCFR (sediment) | 28 | 0.65 / 1.21 / 0.58 | −1.12 / −0.62 / −1.01 / −0.38 | −0.75 / −1.28 / −0.50 |
| STOR (fractured bedrock) | 22 | 0.61 / 0.45 / 0.67 | −1.68 / −1.03 / −0.87 / −1.15 | −0.59 / −0.36 / −0.71 |
| KAVK (sediment) | 3 | 0.69 / 1.76 / 0.84 | −2.10 / −1.24 / −2.39 / −1.58 | −0.53 / −2.03 / −0.88 |
| LON (fractured bedrock) | 3 | 0.43 / 0.28 / 0.42 | −4.88 / −2.68 / −3.82 / −3.75 | +1.01 / +0.27 / −0.05 |
| ELBE (fractured bedrock) | 3 | 0.47 / 0.48 / 0.50 | −5.19 / −2.87 / −3.15 / −3.83 | +1.08 / +0.73 / +0.13 |
| GTWY (sediment) | 1 | 0.99 / 0.88 / 0.73 | −0.98 / −0.66 / −0.82 / −0.12 | −1.06 / −0.93 / −0.53 |

At PCFR, E3 gets the change nearly right and keeps the September level error with a smaller
spread, so its CRPS is worse. E3r scores better than E2 there (0.58 against 0.65 m) while its
change is further from nature's (−0.38 against −1.12 m): the same compensation, the other way. At
STOR the station's own footprint did not move (nature: 7.53 m in September, 7.60 m in January)
while its qualifying points rose 1.68 m, so dv/v there holds the points back. Per-station level
scores reward or penalise dv/v depending on how this nature run's level and change errors line up
and on whether the footprint represents the points. I would not read any single cluster as dv/v
working or failing.

**Two further checks**, neither part of the claim:

- **Score the change instead of the level** (table above, last column). E5 +17.4 % and E5a +20.8 %
  against E2, with point intervals above zero ([2.0 %, 29.6 %], [5.4 %, 34.1 %]); E5b +1.9 %
  ([−15.9 %, +17.2 %]). The mean change at the qualifying points is −1.15 m in nature, −0.68 m in
  E2 and −0.90 m in E3.
- **Resample stations, not points.** 50 of the 60 qualifying points lie near two stations (PCFR,
  28; STOR, 22), so the point bootstrap treats correlated points as independent. Resampling the
  six nearest-station clusters instead: level E3 against E2 [−90 %, +24 %]; change E3 [−9 %,
  +41 %], E5 [−4 %, +52 %], E5a [−10 %, +64 %], E5b [−14 %, +25 %]. The exceptions are E5b's level
  (above), E3c's level ([−98 %, −1 %]) and E3o's change. With six clusters, two of which hold 50
  points, these intervals are themselves unreliable.

So with this geometry the OSSE cannot distinguish a 10 % effect either way once the clustering is
accounted for. The account above is consistent with the numbers; it is not proof.

The plain CRPS estimator penalises a wide ensemble slightly more than the fair one, and E3's
ensemble is narrower than E2's. With the fair CRPS, E3 against E2 is −44.3 % ([−62.7 %, −26.8 %])
instead of −40.7 %; E5 −44.6 %, E5a −17.0 %, E5b −61.5 %, E3o −4.7 %, E3r −0.3 %, E3c −53.1 %
(`exploratory_fair_crps`).

**What I would change in the design**, for the PI to decide: pre-register the change rather than
the level, since relative dv/v cannot inform the level, and keep the level as a check that dv/v
does no harm; reference the prediction as the data are referenced (`reference="member_window"`,
E3r), or set the offset prior from the prior spread of the reference state (E3o); give R the
errors' serial correlation and a thermal term, and widen the forecast spread of changes (E3r's NIV
of 2.72 says it is too narrow); build the nature run so that level and change errors are not tied
together by construction; and use more qualifying stations, or a station-cluster bootstrap in the
pass rule.

### Figures

All in `figures/` of the OSSE run directory, each labelled "synthetic OSSE": `osse_map.png` (the
geometry), `osse_dvv_series.png` (4-8 Hz dv/v, nature, observations and the E2, E3 and E3r
forecasts at the three stations with the largest signal), `osse_wt_series.png` (water table at the
three qualifying points nearest a station, E1, E2, E3 and E3r), `osse_crps_distance.png` and
`osse_gain_offset.png` (each run's gain and offset against its own effective values). E3r is
exploratory and labelled so.

## 7. Limitations and open choices

Physics of the operator:

- **Synthetic only.** Nothing here uses real station dv/v (Stage 4).
- **Vs only.** Leaving out the Vp and density changes reverses the sign of the response in rock at
  water tables of 5-10 m and in sediment at 10 m (Section 4). This is the largest known error in
  the operator.
- **Nominal mechanics.** The material table, the suction-stress model and the stress exponents are
  nominal. n_s in rock is the least constrained number in the chain and changes the rock response
  by a factor 3 to 10.
- **Pore pressure, not the water table.** Most of the 4-8 Hz response comes from 5-30 m (Section
  4), so the operator assumes a connected, hydrostatic column to 30 m.
- **The 30 m hydrology cut-off** is a choice; 100 m nearly doubles the 4-8 Hz sediment response.
- **The deep profile** below 30 m is a generic gradient, not a site model. It shapes the 1-2 Hz
  kernels most.
- **Fundamental-mode Rayleigh kernels only**, and a measurement taken to be stretching of a
  surface-wave coda at fixed frequency, band-averaged. Single-station and inter-station dv/v, the
  lapse window and the method (stretching or MWCS) all change what is measured; the operator does
  not model any of that.
- **Footprint.** Each station sees a 3 × 3-cell (270 m) footprint. The real lateral sensitivity of
  4-8 Hz coda is not known here; 270 m is a choice.
- **Water table in the root zone.** When the water table rises into the top metre the saturation
  profile switches from the θ-based root zone to S_e = 1, so the response has a step there.
- **Snow.** A snow load raises dv/v. dv/v updates only h, so errors in the filter's SWE would be
  read as water-table changes.

The filter:

- **White R**, one band assimilated, no cross-band error covariance, no thermal model; the
  gross-error check does not catch the storm artefact (Section 5).
- **Untested**: interval coverage of g and h in a joint (h, g, o) twin with RTPS on; how often the
  gain floor binds (member g is not stored); one invalid cell in a footprint makes the whole
  station "no state" for that day.
- **RTPS rewrites every cell** after any analysis, so cells far from every observation change at
  round-off level (6.7e-16 m after the first day in one check; identical with RTPS off). This is
  main's behaviour, kept so that dv/v off reproduces main bit for bit. It is why E2 and E1 are not
  identical at points the well cannot reach (Section 6).
- **wt0** in the OSSE is the TOPMODEL fallback, because the inputs manifest does not stage the
  well-based baseline. Nature and filter share it, so the OSSE comparison is internally consistent,
  but absolute depths are not those of the real zone.

The OSSE:

- **One nature run, one forcing draw, one observation-noise draw.** Every interval in Section 6
  is over points or stations of that one realisation.
- **Nature is a structural twin.** It runs the filter's own water-budget model with shifted
  parameters and the same Vs-only operator family. A real aquifer differs in structure, not only
  in parameters, so the OSSE is an optimistic test of the filter's model.
- **Y = 3 km equals the dv/v localisation radius.** The qualifying points are the ones the update
  can reach by construction. Whether they benefit depends on the ensemble's own covariance between
  a station footprint and a point up to 3 km away, which in a twin is the model's covariance, not
  the aquifer's.
- **The dv/v error model** (0.02 % sd, AR(1) with a 3-day e-folding time, half common across bands)
  is assumed, not measured.
- **Station metadata.** All 44 synthetic stations report from 1 September with independent errors.
  In the station list (`stations.json` in the run directory, from EarthScope fdsnws) UW.LON and
  UW.LO2 sit at the same coordinates, so the OSSE gives one footprint two independent looks;
  PB.B941 is a Plate Boundary Observatory borehole site; CC.LONR starts on 2025-10-02 and CC.CRYS,
  GRWR, PALI and SUNT on 8-11 September, so real data at those five would have little or no
  September reference window; 15 stations sit above 1500 m. None of this enters the OSSE.
- **Scores use the analysis ensemble** of each day, after that day's assimilation, not the
  forecast. The withheld points are never assimilated, so the comparison between runs is fair,
  but it is an analysis score.
- **CRPS** is the plain ensemble estimator, as pre-registered. Its finite-ensemble bias favours
  narrower ensembles slightly; the fair version is reported alongside (Section 6).

## 8. How to run

```bash
pixi run pytest tests/test_hydroseismic_operator.py tests/test_soil_state_enkf_dvv.py \
    tests/test_codameter_contract.py -q -p no:cacheprovider
pixi run python scripts/dvv_operator_table.py --out DIR/table
pixi run python scripts/dvv_operator_vp_check.py --out DIR/vp_check
pixi run python scripts/osse_dvv.py setup  --out DIR/osse
pixi run python scripts/osse_dvv.py nature --out DIR/osse
pixi run python scripts/osse_dvv.py run    --out DIR/osse --exp E3     # E1 ... E5b, E2d, E3d, E3o, E3r, E3c
pixi run python scripts/osse_dvv.py score  --out DIR/osse
pixi run python scripts/osse_dvv_figures.py --out DIR/osse
```

Kernels are cached per reference model under `DIR/osse/kernels` (a hash of the model), so a second
setup is fast. On 4 threads, with two experiments sharing an 8-core machine, the 153-day window
took 5 minutes (E1) to 41 minutes (E2d, 41 wells).

## References

- Lu, N., Godt, J. W. and Wu, D. T. (2010). A closed-form equation for effective stress in
  unsaturated soil. *Water Resources Research* 46, W05515.
- Wald, D. J. and Allen, T. I. (2007). Topographic slope as a proxy for seismic site conditions and
  amplification. *Bulletin of the Seismological Society of America* 97, 1379-1395.
- Whitaker, J. S. and Hamill, T. M. (2002). Ensemble data assimilation without perturbed
  observations. *Monthly Weather Review* 130, 1913-1924.
- Obermann, A., Planès, T., Larose, E. and Campillo, M. (2013). Depth sensitivity of seismic
  coda waves to velocity perturbations in an elastic heterogeneous medium. *Geophysical Journal
  International* 194, 372-382.
- Clements, T. and Denolle, M. A. (2018). Tracking groundwater levels using the ambient seismic
  field. *Geophysical Research Letters* 45, doi:10.1029/2018GL077706.
- disba: Luu, K. (2021). disba: Numba-accelerated computation of surface wave dispersion.
  doi:10.5281/zenodo.3987395.
