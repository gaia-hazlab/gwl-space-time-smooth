# Slope hydromechanics: variably saturated flow and the factor of safety

Methods note for geophysicists, hydrologists and atmospheric scientists. Written with AI
assistance (Claude Code), 2026-12-04. Code: `src/models/richards1d.py`,
`src/models/slope_stability.py`; tests: `tests/test_richards1d.py`, `tests/test_slope_stability.py`.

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
The soil curves are van Genuchten–Mualem (the default) or Gardner's exponential model (used for
the exact tests). Parameters may differ by cell, so layered soils and regolith over weathered
rock are allowed.

The storage term is differenced directly, θ(ψⁿ⁺¹) − θ(ψⁿ), not through dθ/dψ. That is the
mixed form of Celia et al. (1990), and it conserves water across sharp wetting fronts, where the
head form loses mass.

## The numerical method

- Cell-centred finite volumes in depth, as in ParFlow. Face conductivity is the arithmetic mean
  by default; geometric and upstream weighting (ParFlow's choice) are options.
- Implicit (backward Euler) time steps. Each step is solved with Newton iterations and an
  analytic tridiagonal Jacobian. Near saturation the van Genuchten–Mualem dK/dψ is unbounded
  when n < 2, and Newton can fail there; the step is then repeated with Picard iterations, which
  drop the dK/dψ terms. A Newton update that would carry a cell across saturation from more than
  0.1 mm below it is halved.
- A step converges when every cell's water residual over the step is below 10⁻¹⁰ m; the state
  is then accepted as it stands, before any further update. It also converges when an undamped
  head update is below 10⁻⁷ m and the residual below 10⁻⁷ m.
- Every column has its own adaptive step: a failed step is retried at half length, a
  successful one grows by 1.5 up to `dt_max`. Steps never cross a change in the forcing, so
  hourly or shorter rain is honoured exactly.
- Two engines run the same algorithm: NumPy, the readable reference, and numba, compiled and
  parallel over columns. They agree to 10⁻⁹ m in the tests.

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

## Assumptions to keep in view

- Flow is vertical. Water converging into hollows, and slope-parallel seepage, are not in the
  1-D columns; they need the hillslope version. That matters because hollows are where debris
  flows start.
- ψ is a vertical pressure head and is used on the failure plane without the cos²β correction.
- Coupling is one way: pore pressure sets strength, deformation does not change flow. That is
  standard for the timing of initiation, not for runout.
- Soil, regolith depth and strength parameters on the Rainier flanks are poorly known. The
  ensemble has to carry them as uncertain; the equations do not remove that uncertainty.

## References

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
