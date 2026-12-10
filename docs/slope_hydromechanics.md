# Slope hydromechanics: variably saturated flow and the factor of safety

Methods note for geophysicists, hydrologists and atmospheric scientists. Written with AI
assistance (Claude Code), 2026-12-04. Code: `src/models/richards1d.py`,
`src/models/root_uptake.py`, `src/models/slope_stability.py`; tests: `tests/test_richards1d.py`,
`tests/test_root_uptake.py`, `tests/test_slope_stability.py`.

## Why this exists

Debris flows on the Rainier flanks start where rain raises pore pressure at 0.5–3 m depth within
hours. The daily root-zone bucket in the soil-state twin cannot represent that: it has no
pressure head, no suction and no infiltration front. MODFLOW 6 covers the lowland aquifer but has
no suction either. ParFlow solves the right equation, but we chose not to run it. This note
describes our own implementation of the same physics, in vertical columns first.

## The flow equation

One unknown everywhere, the pressure head ψ (m): positive below the water table, negative
(suction) above it. The water table is where ψ = 0. With depth z positive downward, mass
conservation and Darcy's law give the mixed form of Richards' equation with specific storage, as
ParFlow writes it:

    ∂/∂t [θ(ψ) + S_s S_w(ψ) ψ] = −∂q/∂z − sink,      q = −K(ψ) (∂ψ/∂z − 1)

θ is the volumetric water content, S_w = θ/θ_s, S_s the specific storage and q the downward flux.
The sink is evapotranspiration (next section) plus any prescribed withdrawal.
The soil curves are van Genuchten–Mualem (the default) or Gardner's exponential model (used for
the exact tests). Parameters may differ by cell, so layered soils and regolith over weathered
rock are allowed.

**Air entry.** For fine soils (n near 1.2, most of this domain: 78% of cells in the north-east
box have n < 1.25) the Mualem conductivity rises with unbounded slope at saturation, and Newton's
method stalled under sharp wetting fronts even at a 1 ms step. The storm runs therefore use the
air-entry modification of Ippisch, Vogel & Bastian (2006) with h_e = −0.02 m, the value HYDRUS
uses: the soil is saturated for ψ ≥ h_e, retention is rescaled by S_c = S_e(h_e), and the Mualem
integral is normalised by its value at S_c. With h_e = 0 the model is the unmodified one exactly
(tested). The modification puts a kink at h_e, where capacity and dK/dψ jump; see the Newton
guard below.

The storage term is differenced directly, θ(ψⁿ⁺¹) − θ(ψⁿ), not through dθ/dψ. That is the
mixed form of Celia et al. (1990), and it conserves water across sharp wetting fronts, where the
head form loses mass.

## The numerical method

- Cell-centred finite volumes in depth, as in ParFlow. Face conductivity is the arithmetic mean
  by default; geometric and upstream weighting (ParFlow's choice) are options.
- Implicit (backward Euler) time steps. Each step is solved with Newton iterations and an
  analytic tridiagonal Jacobian. Near saturation the van Genuchten–Mualem dK/dψ is unbounded
  when n < 2, and Newton can fail there; the step is then repeated with Picard iterations, which
  drop the dK/dψ terms. A Newton update that would carry a cell across saturation (ψ = h_e,
  which is 0 without air entry) from more than 0.1 mm away goes halfway to it instead: from
  below always, and from above where h_e < 0. The guard from above was added on 5 December 2026,
  after a draining, ponded column (Green River box, hour 257) cycled across the air-entry kink
  until its step fell below the minimum; with the guard that hour takes 9 steps and no
  rejections. The same pathology had slowed the first north-east runs to a crawl without
  stopping them.
- A step converges when every cell's water residual over the step is below 10⁻¹⁰ m; the state
  is then accepted as it stands, before any further update. It also converges when an undamped
  head update is below 10⁻⁷ m and the residual below 10⁻⁷ m.
- Every column has its own adaptive step: a failed step is retried at half length, a
  successful one grows by 1.5 up to `dt_max`. Steps never cross a change in the forcing, so
  hourly or shorter rain is honoured exactly.
- Two engines run the same algorithm: NumPy, the readable reference, and numba, compiled and
  parallel over columns. They agree to 10⁻⁹ m in the tests.

## Evapotranspiration

Between storms, ET sets how dry the root zone is when the next storm arrives, and so how much
rain the soil can take before the surface saturates. Cristea & Burges (revised VZJ manuscript)
showed this at Tarrawarra with MODHMS: four ET formulations on one soil model gave hourly
Nash–Sutcliffe efficiencies from 0.28 to 0.60, and the formulation best for streamflow was the
worst for soil moisture. We adopted their formulations, written from the equations in the
manuscript, not from MODHMS (`src/models/root_uptake.py`). Potential ET (PET, m/s) is a forcing
on each interval, like rain. Three structures are available:

- **Kristensen & Jensen (1975)** (`kind="kj"`, the manuscript's PhB). Transpiration from cell i
  is Tp_i = f1(LAI) f2(θ_i) RDF_i PET, with f1 = min(1, C2 + C1 LAI) and
  f2 = 1 − [(θ_fc − θ)/(θ_fc − θ_wp)]^(C3/PET) between wilting point and field capacity (0
  below, 1 above). RDF_i is the share of a root-density profile r_f(z) that falls in cell i,
  normalised over the root depth L_r. Soil evaporation, ES_i = α*_i PET (1 − f1) EDF_i, is
  shared between the surface (fraction 0.6) and the cells above an evaporation depth (0.2 m),
  and α* falls linearly from 1 at θ_e1 (field capacity) to 0 at θ_e2 (wilting point). Field
  capacity and wilting point are the water contents at 0.2 and 15 bar on each cell's own
  retention curve.
- **Feddes et al. (1978)** (`kind="feddes"`): the same, with f2 replaced by the
  pressure-head reduction that is 0 when the soil is too wet to hold air (above h1), 1 between h2
  and h3, and 0 at the wilting head h4. This is the sink Camporese et al. (2015) found better than
  a boundary-switching scheme where roots are deep.
- **MODFLOW EVT and ETS1** (`kind="evt"`, the manuscript's Lin–1 and Lin–2): a rate that falls
  with the depth D of the water table, linearly (EVT) or along PXDP/PETM segments (Banta 2000),
  to zero at the extinction depth. As in MODFLOW, the water comes from the uppermost saturated
  cell, wherever the roots are.

Root profiles are the manuscript's, from Lodge & Murphy (2006) pasture roots: exponential,
0.14 e^(−3.68 d), or linear, −0.1245 d + 0.085, with d in metres. The defaults (LAI 1.7,
L_r 1.07 m, C1 0.3, C2 0.2, C3 1.16×10⁻⁶ m/s) are Tarrawarra grassland values. They are a
starting point, not values for the Rainier forests.

Choices the manuscript leaves open, made here:

- r_f(z) is clipped at zero. The linear profile reaches zero at 0.683 m, above its 1.07 m root
  depth; unclipped, it would inject water between those depths.
- The surface share of the evaporation is taken out of the rain at the surface, or out of the
  top cell when it is not raining, limited by the dry-surface head. Our columns store no ponded
  water, so there is no separate surface store to evaporate from.
- The subsurface share decreases linearly to zero at the evaporation depth. The manuscript gives
  the depth but not the shape.
- The sink is computed from the state at the start of each step and held through that step's
  Newton iterations. A cap stops one step from removing more than half the water above θ_r in
  a cell. The water balance closes against the sink actually applied. With PET of 4 mm/day,
  hourly steps change the 10-day ET by less than 10⁻³ of itself compared with 225 s steps, and
  cutting the step fourfold at least halves that difference (tested).

## Vertical grid

`graded_faces` builds a grid that is fine at the surface and coarse below, from (count,
thickness) segments, with cells growing geometrically below the last segment. The manuscript's
layering, 11 × 2 cm, 12 × 5 cm and 5 × 10 cm, reaches the 1.32 m base of its B horizon; with
the bedrock to 15.82 m and growth of 1.25 per cell it gives 45 cells instead of 791 at 2 cm.
Cristea & Burges found that the top 2 cm control the fast runoff response, so the surface cells
should stay at 2 cm or finer.

## Boundaries

- **Surface.** Rain enters as a flux until the surface saturates. From then on the surface head
  is held at the ponding limit (0 m by default) and the rest of the rain becomes runoff, which an
  overland-flow router (LandLab) can take. Evaporation is limited the same way at a dry surface
  head. The boundary type is fixed during each Newton solve and checked afterwards; if it was
  wrong the step is redone with the other type. When rain equals the infiltration capacity the
  two types can disagree by a fraction of a percent forever. A dead band of 0.1% stops that.
  Inside the band, infiltration may exceed rain by up to 0.1% during those steps. The column's
  water balance still closes against the flux actually applied.
- **Surface, fixed head.** Optional; used by the tests.
- **Base.** Free drainage (unit gradient), a fixed head (a water table or a perched layer on
  bedrock), or no flow.

## Verification

| Test | Reference | Result |
|---|---|---|
| Gardner soil, steady infiltration onto a water table, 2 m, 1 cm cells | closed form | max error 3×10⁻⁶ m |
| Gardner soil, transient flow between two fixed heads, 1 m, 0.5 cm cells | exact eigenfunction series | max error 3.7×10⁻⁴ m at 30 min, 0.8×10⁻⁴ m at 2 h |
| Celia et al. (1990), New Mexico soil, 1 day | grid convergence | front (ψ = −5 m) at 0.5716, 0.5681, 0.5668 m for 1, 0.5, 0.25 cm cells; water conserved to 10⁻¹⁵ of the infiltration |
| Two-layer van Genuchten soil, steady flux | ODE integration | max error below 1 cm |
| Rain at twice Ks on a dry loam, then evaporation | accounting | infiltration + runoff = rain to 10⁻⁹; balance error < 10⁻⁶ of the flux |
| Three columns batched vs one at a time; NumPy vs numba | each other | agree to 10⁻³ m and 10⁻⁹ m |
| ET functions: f1, f2, α*, Feddes, EVT and ETS1 at their nodes and limits | the published equations | exact |
| Root weights, both profiles | closed-form mean uptake depth (0.2276 m linear, 0.2504 m exponential) | rtol 10⁻⁶ |
| Column above field capacity | ET = PET exactly (Tp = f1 PET, surface and subsurface evaporation 0.6 and 0.4 of the rest) | rtol 10⁻⁹ |
| 20-day drydown, each ET structure | water balance; closed column loses exactly the ET | balance < 10⁻⁵ of daily PET |
| ET in NumPy vs numba, three structures, rain and PET varying | each other | agree to 10⁻⁹ m |

Not yet done: the integrated-hydrology benchmarks for the hillslope version (Kollet & Maxwell
2006 tilted-V; Maxwell et al. 2014), and Srivastava & Yeh (1991) layered transient solutions.

## Cost

Measured on the shared 48-core login node (other users' jobs running), loam columns 3 m deep
with 2 cm cells (150 cells), 24 hours of random hourly rain (16–17% of it ran off), compiled
engine:

| Columns | Wall time | Accepted steps per column-day | Rejected | Picard steps |
|---|---|---|---|---|
| 1,000 | 21 s (includes compilation) | 104 | 1.5% | 80 |
| 10,000 | 112 s | 105 | 2.0% | about 1,200 |
| 100,000 | 948 s (before the last fix) | 105 | 2.2% | 14,412 |

That is about 8–10 ms of wall time per column-day. Water balance over a day, per column, at
10,000 columns: median 2×10⁻¹⁰ m, 99th percentile 2×10⁻⁹ m, maximum 2.3×10⁻⁷ m (3×10⁻⁶ of the
infiltration).

For scale: 182,768 corridor cells (24%) are steeper than 25°, and 112,674 (15%) steeper than 30°.
One ensemble member over December 2025 on the cells above 25° is about 5.7 million column-days,
roughly 12 hours here. A 16-member ensemble belongs on Hyak. A depth grid that is fine near the
surface and coarse below should cut the cell count, and the cost, about fourfold; this has not
been measured.

## From pressure head to the factor of safety

**Suction stress** (Lu & Likos 2006): σˢ = γ_w ψ S_e above the water table (negative: suction
adds strength) and σˢ = γ_w ψ below it (the pore pressure). S_e comes from the same soil curve as
the flow, so flow and strength use one constitutive model.

**Infinite slope** (Lu & Godt 2008, with the overburden integrated from the water content):

    FS(z) = tan φ′ / tan β + 2 (c′ + c_root) / (W(z) sin 2β) − σˢ(z) (tan β + cot β) tan φ′ / W(z)

β is the slope angle, φ′ the effective friction angle, c′ the effective cohesion, c_root an
apparent root cohesion, and W(z) the weight of soil and water above depth z. The output is FS at
every depth and time, the minimum FS above the soil–bedrock contact, and its depth: the
candidate failure plane and release thickness for AvaFrame.

Checks: with no water and no cohesion FS = tan φ′/tan β at every depth; with slope-parallel
seepage to the surface it equals the classical (1 − γ_w/γ_sat) tan φ′/tan β to 10⁻¹²; suction
raises FS and positive pore pressure lowers it; a six-hour storm on a 38° loam slope lowers the
minimum FS. Lu & Godt's own worked examples have not been reproduced yet.

## First storm run: December 2025, steep corridor cells

`scripts/run_storm_fs.py` runs one column per 90 m corridor cell steeper than 25°, from 00 UTC
1 December to 00 UTC 16 December 2025, hourly.

- **Soil.** Van Genuchten curves fitted, with θ_r = 0, through the twin's Saxton–Rawls water
  contents at −33 and −1500 kPa and its porosity (`src/models/slope_columns.py`). The fit is exact
  in all 752,231 corridor cells (misfit below 2×10⁻¹⁶); n runs from 1.19 to 1.59 (1st–99th
  percentile) and the median α is 11 m⁻¹. Ksat is the twin's Saxton–Rawls value.
- **Column.** 3 m, with 2 cm cells to 0.2 m, 5 cm to 0.6 m, 10 cm to 1.8 m and 20 cm below (36
  cells). Below the SOLUS depth to a lithic contact the cells are weathered bedrock, with one
  assumed set of parameters (θ_s 0.15, α 1 m⁻¹, n 1.5, Ksat by run). Free drainage at the base.
  Cells with less than 10 cm of soil are bare rock and are left out.
- **Forcing.** Stage IV hourly precipitation at the nearest 4.76 km pixel (203 pixels for a
  sample of 914 cells; no missing or flagged values). PRISM daily mean temperature splits rain
  from snow, linearly between −1 and +3 °C; snow is withheld and not melted. PRISM daily PET drives
  a Kristensen & Jensen sink (LAI 3, roots to 1 m).
- **Start.** The assimilation run's analysis for 30 November (`cal2025_nosmap`): pressure head
  is the larger of hydrostatic over its water table and the head that gives its root-zone θ.
- **Strength.** Placeholders: φ′ 35°, c′ 0, root cohesion 4 kPa in the top metre.

On a sample of every 200th steep cell (914 cells), the corridor median precipitation was 373 mm
over the 15 days (5th–95th percentile 235–583 mm), with 74 mm/day on 9 and 10 December; 81% of it
fell as rain. Water balance per column closed to 5×10⁻⁸ m per hour or better. One sample took
about 30 s on 16 threads, so all 182,912 steep cells take about 1.5 hours.

The result depends on the bedrock conductivity, which we do not know:

| Bedrock Ksat (m/s) | Median drainage out of the base (mm) | Cells with positive pressure at the soil base | Cells with FS < 1 at some hour |
|---|---|---|---|
| 10⁻⁷ | 45 | 66% | 48% |
| 10⁻⁶ | 118 | 34% | 22% |
| 10⁻⁵ | 190 | 0% | 4.5% |

Before the storm (12 UTC 7 December) 0.1% of the cells or fewer were below FS = 1 in every case.
The spread in the table is the reason the columns are not enough. In a vertical column, water
reaching a tight contact can only wait for the bedrock to take it. On a real slope it drains
sideways along the contact, so spurs drain and hollows fill. The next step is that lateral flow
(see the handoff), and an inventory of the December 2025 landslides to score against.

## Lateral flow between columns

`src/models/lateral_flow.py` moves perched water along the soil–bedrock contact between
columns, the way DHSVM does it (Wigmosta et al. 1994). Every hour:

- The saturated thickness h above the contact is read from the pressure head in the deepest soil
  cell, extrapolated hydrostatically to the contact.
- The downslope discharge per unit contour width is Dupuit–Darcy flow with the surface gradient
  toward the D8 receiver: q = K h tan β, with K the soil's Ksat (times an anisotropy factor,
  1 by default).
- A column loses q w Δt / A of water per unit area (w = 90 m, A = 8,100 m²) and its receiver
  gains the same. Channel cells (contributing area ≥ 1 km², the twin's threshold) and cells that
  drain off the domain export their outflow as baseflow.
- Only the net exchange of each column is placed. Water passing through the perched layer
  enters and leaves the same saturated cells; a net loss comes from the saturated soil cells and
  a net gain fills the column's empty pore space in proportion to it. Gain beyond the column's
  empty pore space leaves at the surface as return flow. (Two earlier versions placed the gross
  flows: first the inflow at the contact, which made the head spike in saturated cells, then the
  inflow in empty space and the outflow in saturated cells, which overfilled the few unsaturated
  cells where outflow was large. Both stopped the solver at lateral conductivity 30 times the
  matrix value. Net placement replaced them on 5 December 2026.)
- A column whose Richards step still fails with the hour split into 64 exchange intervals has
  its exchange switched off for the rest of the run (its inflow leaves as return flow); the
  failing state is saved and the count is written to `summary.json`. No run since the
  air-entry guard (see the numerical method) has needed it.
- The exchange is explicit. The kinematic wave moves about 0.1–1 m per hour in these soils,
  against 90 m cells, so hourly exchange is far inside the stability limit. One hour's outflow
  is capped at half the water above θ_r in the saturated cells.

Checks (`tests/test_lateral_flow.py`): on a planar 100 m hillslope with uniform recharge below
Ksat, the perched thickness converges to the kinematic steady state h(x) = R x / (K tan β) within
3%, and the slope exports what falls on it; over a random terrain with a tight lower layer, a
storm near Ksat, export and return flow, water is conserved to 10⁻⁶ of the rain.

**First result, and why lateral flow changed little.** On a 15 km box north-west of Mount
Rainier (27,311 columns, 17,605 steeper than 25°; x −1,955,000 to −1,940,000, y 2,930,000 to
2,945,000), with bedrock Ksat 10⁻⁷ m/s, 83% of steep cells fell below FS = 1 at some hour of
the storm with lateral flow and 82% without. Hollows (top quarter of contributing area) and spurs
(bottom quarter) differed little: 81% against 84% with lateral flow. Lateral flow moved 29 mm per
cell on average against 394 mm of rain. The reason is capacity. With the twin's Saxton–Rawls
Ksat (median 81 mm/h on steep cells) and the perched water at its storm peak (median 0.89 m), Darcy
flow along a 90 m cell drains about 12 mm/day (3.7–18 mm/day, 10th–90th percentile); the bedrock
takes another 8.6 mm/day. The wettest 24 hours of the storm brought a median 94 mm. Matrix flow
cannot drain that, with or without the lateral term, so almost every steep column fills. On real
slopes storm water drains faster, through root channels, soil pipes and fractured rock; models
represent that with a lateral conductivity 10–100 times the matrix value, or a leakier bedrock.
The two cannot be told apart from the physics here. The WA DNR reports for the storm are the
test: at the model's 82%, every steep cell would be a candidate, and the reports number in the
tens. Runs with lateral anisotropy 30 and with bedrock Ksat 10⁻⁵ m/s, on a box over the
upper Green River where the reports cluster, are next.

**Scored against the WA DNR reports, upper Green River** (box x −1,947,000 to −1,932,000,
y 2,955,000 to 2,970,000; 27,205 columns, 10,391 steeper than 25°; mean storm rain 497 mm; 14
storm reports, dated 11–22 December, mostly on DNR forest roads). AUC is the probability that a
report cell has a lower storm-minimum FS than a random cell of the box; in brackets the 95%
interval from resampling the reports. "3×3" takes the lowest value within one cell of each report,
for location error.

| Run | Steep cells below FS 1 (spurs / hollows) | Lateral outflow, mm | AUC, cell | AUC, 3×3 |
|---|---|---|---|---|
| vertical only, bedrock 10⁻⁷ m/s | 96% (94 / 99%) | 0 | 0.61 [0.52–0.71] | 0.67 [0.60–0.74] |
| lateral, bedrock 10⁻⁷ m/s | 96% (94 / 98%) | 23 | 0.61 [0.51–0.71] | 0.67 [0.60–0.75] |
| lateral, bedrock 10⁻⁵ m/s | 10% (10 / 7%) | 0 | 0.61 [0.50–0.71] | 0.63 [0.54–0.71] |
| lateral ×30, bedrock 10⁻⁷ m/s | 94% (89 / 98%) | 285 | 0.66 [0.56–0.76] | 0.69 [0.60–0.77] |
| slope alone | | | 0.63 [0.53–0.73] | 0.64 [0.58–0.70] |

Only the run with lateral conductivity 30 times the matrix value moves water across the slope in
quantity (285 mm out of the average column, 74 mm returned at the surface) and makes hollows
wetter than spurs. It also scores highest, but its interval overlaps slope alone, so with 14 road
reports we cannot claim it adds skill. Leaky bedrock drains everything vertically, leaves no perched
water and makes hollows slightly safer than spurs, the opposite of where debris flows start. All
runs put far too many cells below FS = 1 to be a hazard map with these placeholder strengths. The
first two lateral runs used an earlier placement of lateral inflow (see above); they moved little
water, so the change should not matter for them, but they have not been rerun.

**Scored against the WA DNR reports, north-east corridor** (box x −1,955,000 to −1,925,000,
y 2,945,000 to 2,985,000; 145,915 columns, 33,860 steeper than 25°; mean storm rain 410 mm; 31
storm reports dated 8–26 December). These runs use the net placement above and the air-entry
term with the Newton guard at h_e (5 December 2026), bedrock Ksat 10⁻⁷ m/s, and the placeholder
strength for the table. No column had its exchange switched off, and the Richards water balance
closed to 1.7 × 10⁻⁷ m or better.

| Run | Steep cells below FS 1 (spurs / hollows) | Lateral outflow, mm | AUC, cell | AUC − slope AUC |
|---|---|---|---|---|
| vertical only | 92% (91 / 93%) | 0 | 0.660 [0.586–0.734] | −0.004 [−0.044, +0.032] |
| lateral ×10 | 91% | 122 | 0.691 [0.622–0.760] | +0.027 [−0.006, +0.057] |
| lateral ×30 | 84% | 242 | 0.713 [0.641–0.786] | +0.049 [+0.013, +0.082] |
| lateral ×100 | 62% (40 / 86%) | 396 | 0.744 [0.669–0.817] | +0.080 [+0.044, +0.117] |
| lateral ×300 | 59% (36 / 81%) | 521 | 0.752 [0.677–0.824] | +0.087 [+0.047, +0.129] |
| slope alone | | | 0.664 | |

The last column is a paired test (`scripts/paired_auc_storm.py`): each of 5,000 resamples draws
whole clusters of reports (single linkage at 1 km; the 31 reports form 22 clusters) and scores
both fields on the same draw. Resampling single reports instead gives nearly the same intervals.

Here, unlike the Green River box, the storm model ranks the reports better than slope alone once
lateral conductivity is 30 or more times the matrix value. The gain grows from ×30 to ×100 and
then levels off: tripling the conductivity again, to ×300, adds 0.007. The
mechanism is the one lateral flow should produce: at ×100 spurs drain (40% of steep spurs below
FS 1) while hollows stay wet (86%); with vertical flow only, the two are the same (91% and 93%).

What this does not show. It is one storm in one box. The gain levels off between ×100 and ×300,
but the sweep does not pick a value between them, and choosing the best of five flatters it
somewhat. The bootstrap resamples reports with the background cells held fixed. The
reports are roadside and forest-road observations, not a complete inventory. And 37–92% of steep
cells still fall below FS 1, so these are rankings, not a hazard map.

The nine strength sets (φ′ 35°, 38°, 41° × root cohesion 4, 10, 20 kPa, `storm_strength.csv`)
change how many cells fall below FS 1 (at ×100, from 62% down to 40%; at ×300, from 59% down to
37%) but barely change the ranking: within each run the AUC varies by 0.02 or less across the
sets (0.003 for the vertical run, 0.018 at ×100, 0.019 at ×300). No set has any steep cell below
FS 1 before the storm, so "stable before the storm" does not constrain strength here either.

The Green River runs in the previous table used the gross placement and the solver before the
air-entry fix. One of them has been rerun with both changes (lateral ×30, `talk_green_lat30`):
AUC − slope AUC +0.052 [−0.044, +0.138] over 14 reports in 7 clusters, the same direction as the
north-east box but too few reports to separate from zero.

This is a middle ground between vertical columns and a full 3-D Richards solve. It ignores
lateral flow in the unsaturated zone and lateral flow in the bedrock, and it uses the surface
slope as the hydraulic gradient. Those are the usual DHSVM assumptions; the tilted-V benchmark
of a 3-D solver is still to do.

## Check against Cristea & Burges (MODHMS at Tarrawarra)

The user asked for our methods to be checked against this manuscript. It is about ET
formulations in a coupled surface–subsurface model (3-D Richards with 2-D diffusive-wave overland
flow, MODHMS), at a 10.5 ha grassland catchment. It does not model mudflows.

What already matched: the flow equation (variably saturated Richards with van Genuchten
retention), layered soil with a weathered-rock unit below, hourly rain, and runoff by
saturation excess at a ponding surface.

What was missing, and is now in: an ET sink (all four of their formulations, plus Feddes); a
graded grid with 2 cm surface cells.

What is still missing: overland routing (the manuscript uses a diffusive wave; we count runoff
and will route it with LandLab); lateral subsurface flow, which in their 3-D model wets the
hollows (our columns are 1-D); and their multi-criteria scoring (hourly discharge and
soil-moisture RMSE together), which our assimilation already does in spirit with discharge, wells
and SMAP.

A synthetic 120-day drydown of their soil profile, with no rain, 4 mm/day PET and the water
table starting at the soil–bedrock contact (`scripts/et_structure_drydown.py`), runs all four
structures. The head-dependent models (Lin) took 28 mm of ET, mostly from the low-conductivity
rock, and left θ at 0.13–0.17 between 2 and 45 cm. The root-zone models (PhB) took 101–112 mm
and dried the top 30 cm to θ_r. That is the manuscript's qualitative finding, wetter antecedent
soil under the linear models, reproduced in one column; it is not a test against their data.

Points in the manuscript to raise with the authors:

1. Eq. 2 (ETS1) as printed does not return PETM_{n−1} at the top of a segment. Banta (2000)
   has ET = ETmax [PETM_{n−1} − (PETM_{n−1} − PETM_n)(D − PXDP_{n−1} d_e)/((PXDP_n − PXDP_{n−1}) d_e)].
2. The exponent C3/ETmax in f2 is dimensionless only if ETmax is a flux per unit area, but ETmax is
   defined as a volumetric rate (times cell area). D is given units of L⁻¹; the text lists C2 twice
   (the second should be C3); equation numbers (7) and (8) are used twice; the text cites Eq. 4 and
   Eq. 6 for parameters defined in Eqs. 7–9.
3. The linear root profile −0.1245 d + 0.085 is zero at 0.683 m, inside L_r = 1.07 m. Clipped, it
   puts uptake shallower on average than the exponential profile (mean depth 0.228 m against
   0.250 m), which does not fit the discussion's "distributing uptake more uniformly with depth".
   Unclipped, it would extract 147% of the transpiration above 0.683 m and inject 47% below.
   Which one MODHMS does decides how PhB–2 behaved.
4. With α = 1.42 (units not stated) and β = 5.01, if β is the van Genuchten n and α is in m⁻¹,
   field capacity at 0.2 bar is θ = 0.105 and the wilting point at 15 bar is 0.100, in both
   horizons. The stress window of f2 and α* is then 0.005 wide, so both act as on/off switches,
   which would explain why C3 had almost no effect. Rosetta's clay loam (n near 1.3–1.4) gives
   a window of about 0.15.
5. Layers 1–28 reach 1.32 m; ten more layers of 0.2–0.33 m end at most at 4.62 m, not at the
   15.82 m bedrock base the text gives.

These are read from the revised manuscript as supplied; the equations were in the document as
images and were read from those.

## Open checks for the December 2025 storm movie (`talk_green_lat30`)

The storm movie in `docs/assets/talk/` shows run `talk_green_lat30`, made by
`scripts/run_storm_lateral.py --profile-through -1944250 2961703`. It covers the upper Green River
box of the table above (27,205 columns at 90 m), hourly from 00 UTC 1 December to 00 UTC
16 December 2025, with lateral conductivity 30 times the soil Ksat, bedrock Ksat 10⁻⁷ m/s, an
air-entry head of −0.02 m and the placeholder strength (φ′ 35°, c′ 0, root cohesion 4 kPa in the
top metre). It starts from the 30 November analysis of `cal2025_nosmap`. From its `hourly.zarr`,
computed on 2026-12-10:

- No steep cell (25° or more) is below FS 1 at the start. During the storm 92% of the 10,391 steep
  cells, and 54% of all 27,205 cells, fall below FS 1 at some hour.
- The cell of the WA DNR report of 11 December (29.4°) starts at FS 2.41, first drops below 1 at
  12 UTC on 10 December and reaches 0.36 at 13 UTC on 11 December.
- Against the 14 storm reports in the box (7 clusters) the run ranks report cells above slope
  alone by +0.052 AUC, with a 95% interval of −0.044 to +0.138.
- Mean storm rain is 497 mm. The Richards water balance closes to 1.6 × 10⁻⁷ m and the lateral
  exchange to about 10⁻⁸ m³.

The report cell failing in the model therefore says little by itself: nine in ten steep cells fail
with these strengths. The run is a ranking, not a hazard map, and in this box the ranking cannot be
separated from slope alone. Each limit below is paired with the check that would settle it.

| Limit | Why it matters | Check |
|---|---|---|
| Strength is a placeholder: φ′ 35°, c′ 0, root cohesion 4 kPa to 1 m. | It sets how many cells fail. In the north-east box nine strength sets moved the failing share of steep cells from 62% to 40% (×100) but changed the AUC by 0.02 or less. | Choose strength so that the share of steep cells below FS 1 is near the report density; use measured φ′ and root cohesion for Rainier-flank soils and conifer roots where they exist. |
| Bedrock Ksat (10⁻⁷ m/s) and the bedrock retention curve are assumed. | They decide whether water perches on the contact: with 10⁻⁵ m/s only 10% of steep cells fail. | Constrain bedrock conductivity with streamflow or spring recession, or well recession; add a run at 10⁻⁶ m/s. |
| Lateral anisotropy ×30 comes from a sweep of five values in the north-east box. | Picking the best of five flatters the score. | Score the fixed value in boxes it was not tuned on, with more reports. The Green River box, with 14 reports, is too small to decide. |
| Snow is withheld and never melts; the rain share comes from daily PRISM temperature. | Melt during a warm storm adds water the model does not see, and withheld snow removes water at high elevation. | Compare SWE change at the Paradise, Cayuse Pass and Burnt Mountain SNOTEL sites over 8–12 December with the model's rain share; add degree-day melt. |
| Rain is the nearest 4.76 km Stage IV pixel (19 pixels for the box). | Orographic gradients inside a pixel are lost. | Compare with SNOTEL and gauge precipitation in and near the box; scale Stage IV by PRISM normals within each pixel. |
| The starting state comes from `cal2025_nosmap`, which assimilates one probe and one well reading. With these settings its 90% range held 20% of 719 held-out wells (PR #376). | The antecedent water table sets how fast perched water builds and when FS drops. | Start from run (iv) and from individual members, and see how the FS timing and the AUC move. |
| Pressure head is vertical and is used on the failure plane without the cos²β correction. | Under slope-parallel seepage it overstates pore pressure on steep slopes. | Apply the correction in `factor_of_safety` and rerun; along the movie's path the saved heads (`psi_profile`) are enough to recompute FS. |
| Lateral flow runs only in the perched saturated layer, driven by the surface slope (the DHSVM assumptions); none in the unsaturated zone or the bedrock; coupling is one way. | Convergence into hollows, where debris flows start, is approximate. | The tilted-V benchmark against a 3-D Richards solver, still to do. |
| ET uses grassland values (LAI 3, roots to 1 m) and no interception. | Small during a December storm; larger for the autumn antecedent state. | Conifer parameters and interception, in a run that starts earlier in the autumn. |
| The test set is 14 DNR reports in this box, dated 11–22 December, mostly on forest roads. | It is not a complete inventory, report dates are not failure times, and road cuts change slope and drainage. | A post-storm inventory from lidar or optical change detection; flag road-related reports and score with and without them. |
| The movie's discharge and seismic panels are the Puyallup River at Electron (USGS 12092000) and CC.PR03, about 40 km south-west of the slide, in another basin. | They show the storm's timing, not the runoff from this hillslope. | Use a gauge and a seismometer in the upper Green River basin. |

## Assumptions to keep in view

- Flow is vertical. Water converging into hollows, and slope-parallel seepage, are not in the
  1-D columns; they need the hillslope version. That matters because hollows are where debris
  flows start.
- ψ is a vertical pressure head and is used on the failure plane without the cos²β correction.
- Coupling is one way: pore pressure sets strength, deformation does not change flow. That is
  standard for the timing of initiation, not for runout.
- ET parameters are grassland values from the manuscript. The Rainier flanks are conifer
  forest, with deeper roots, interception, and little ET in December. ET matters there for the
  antecedent state built over the dry season and autumn, not during the storm.
- Soil, regolith depth and strength parameters on the Rainier flanks are poorly known. The
  ensemble has to carry them as uncertain; the equations do not remove that uncertainty.

## References

- Banta, E. R. (2000). MODFLOW-2000: documentation of packages for simulating evapotranspiration
  with a segmented function (ETS1) and drains with return flow (DRT1). USGS Open-File Report
  00-466.
- Camporese, M., Daly, E., & Paniconi, C. (2015). Catchment-scale Richards equation-based
  modeling of evapotranspiration via boundary condition switching and root water uptake schemes.
  Water Resources Research, 51(7), 5756–5771.
- Cristea, N. C., & Burges, S. J. (revised manuscript). Root-zone representation controls catchment
  drydown, antecedent moisture, and runoff generation in a coupled hydrological model. Vadose
  Zone Journal, in review.
- Feddes, R. A., Kowalik, P. J., & Zaradny, H. (1978). Simulation of Field Water Use and Crop
  Yield. Wiley.
- Ippisch, O., Vogel, H.-J., & Bastian, P. (2006). Validity limits for the van Genuchten–Mualem
  model and implications for parameter estimation and numerical simulation. Advances in Water
  Resources, 29(12), 1780–1789.
- Kristensen, K. J., & Jensen, S. E. (1975). A model for estimating actual evapotranspiration from
  potential evapotranspiration. Nordic Hydrology, 6, 170–188.
- Lodge, G. M., & Murphy, S. R. (2006). Root depth of native and sown perennial grass-based
  pastures, North-West Slopes, New South Wales. 1. Estimates from cores and effects of grazing
  treatments. Australian Journal of Experimental Agriculture, 46(3), 337–345.
- Celia, M. A., Bouloutas, E. T., & Zarba, R. L. (1990). A general mass-conservative numerical
  solution for the unsaturated flow equation. Water Resources Research, 26(7), 1483–1496.
- Kollet, S. J., & Maxwell, R. M. (2006). Integrated surface–groundwater flow modeling: a
  free-surface overland flow boundary condition in a parallel groundwater flow model. Advances in
  Water Resources, 29(7), 945–958.
- Lu, N., & Likos, W. J. (2006). Suction stress characteristic curve for unsaturated soil.
  Journal of Geotechnical and Geoenvironmental Engineering, 132(2), 131–142.
- Lu, N., & Godt, J. (2008). Infinite slope stability under steady unsaturated seepage
  conditions. Water Resources Research, 44, W11404.
- Maxwell, R. M., et al. (2014). Surface-subsurface model intercomparison: a first set of
  benchmark results to diagnose integrated hydrology and feedbacks. Water Resources Research,
  50, 1531–1549.
- Mualem, Y. (1976). A new model for predicting the hydraulic conductivity of unsaturated porous
  media. Water Resources Research, 12(3), 513–522.
- Srivastava, R., & Yeh, T.-C. J. (1991). Analytical solutions for one-dimensional, transient
  infiltration toward the water table in homogeneous and layered soils. Water Resources Research,
  27(5), 753–762.
- van Genuchten, M. T. (1980). A closed-form equation for predicting the hydraulic conductivity
  of unsaturated soils. Soil Science Society of America Journal, 44(5), 892–898.
