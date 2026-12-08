# A native MODFLOW 6 groundwater model of the Rainier-Tacoma corridor (#295)

Status on 2026-12-07. Built, run and written with AI assistance (Claude Code), in an unattended
overnight session. Choices marked "provisional" were made by the agent and wait for the user.

## Why a native model

The USGS southeast Puget Sound model (Long and others, 2024, SIR 2024-5026, archive
doi:10.5066/P9LU1PMQ) is a MODFLOW-NWT model. Converted cell for cell to MODFLOW 6 it converges,
but its heads differ from the published ones by a 95th percentile of 9.45 ft in the corridor
(`docs/usgs_sepuget_benchmark.md`, Check 5). The difference comes from how the two codes compute
flow between a thick cell and a 0.2 ft cell, and 28% of the model's active cells are 0.1-0.2 ft
placeholders for pinched-out units. On 2026-12-07 the user decided not to chase the NWT heads:
build the corridor model natively in MODFLOW 6, merge the thin cells into their neighbours, and
recalibrate against measured heads.

`src/models/mf6_corridor.py` holds the method, `scripts/build_mf6_corridor.py` builds, runs and
scores the model, and `scripts/calibrate_mf6_corridor.py` fits a few multipliers of it to
measured heads (see "Recalibration" for what that run did and did not do). The tests
(`tests/test_mf6_corridor.py`) run on toy grids and need no archive files.

## Terms

- **Head** (hydraulic head): the elevation to which water rises in a well open at a point, in
  feet above NAVD 88 here. Groundwater flows from high to low head. In an unconfined aquifer the
  head at the water table is the water-table elevation.
- **Layer, cell, column.** The model is a stack of 13 layers of 500 ft (152.4 m) square cells. A
  column is the vertical stack of cells at one map position. Each archive layer is one
  hydrogeologic unit (a body of sediment or rock with similar hydraulic properties), from the
  appendix 1.12 parameter table: L1 MFLU, L2 AL1, L3 MFLV, L4 AL2, L5 A1, L6 A2, L7 A3, L8 B, L9 C,
  L10 D, L11 E, L12 F, L13 G (bedrock, BR, where it is mapped). AL are alluvial units and MFL
  mudflow units; A to G are the regional glacial and interglacial units of Welch and others (2024,
  SIR 2024-5026 chapter A).
- **K**, hydraulic conductivity (ft/d): how easily water moves through the sediment. Horizontal
  and vertical K differ; their ratio is the anisotropy.
- **Transmissivity**: K times saturated thickness, the horizontal flow capacity of a cell.
- **Convertible cell**: a cell whose saturated thickness follows the water table (unconfined);
  a confined cell keeps its full thickness.
- **GHB** (general-head boundary): a flux q = C (h_b - h) into a cell, with a fixed external head
  h_b and a conductance C. **CHD** fixes the head of the cell itself.
- **Recharge**: water reaching the water table from above, ft/d.
- **Newton formulation**: the MODFLOW 6 solver option for models where cells dry and rewet; heads
  in a dry cell fall below its bottom instead of the cell being switched off.

## What the native model changes

**Thin cells are merged.** The archive keeps a pinched-out unit as a 0.2 ft cell, usually with
K = 200 ft/d, so a column often holds a stack of such placeholders between two real units. The
merge works column by column:

- A stack of adjacent placeholders that holds at least one confined cell and is at least 1 ft
  thick in total (five or more 0.2 ft cells) becomes one confined cell. In the archive, units E
  and F (layers 11 and 12) are confined everywhere, so their placeholders carry flow whatever
  the head, as a thin sheet on top of the bedrock. Kept as one confined cell, the sheet keeps
  that transmissivity and stays directly below the unit above it.
- Every other cell thinner than 1 ft joins an adjacent group that holds a cell 1 ft or thicker
  (or a confined stack), the thicker one if both do. The thickest cell of a group is its host,
  and the merged cell keeps the host's cell type, so confined bedrock stays confined when a
  convertible placeholder joins it.
- The merged cell spans the whole group. The other cells keep zero thickness and become MODFLOW
  6 vertical pass-through cells (IDOMAIN = -1): they drop out of the solution, and the cells
  above and below connect directly. Wells, drains, general heads and stream reaches in a
  merged-away cell move to its host.

The merged cell's properties keep the group's regional flow capacity:

- Horizontal K keeps the group's transmissivity in the regional MODFLOW-NWT solution: the sum
  of K times saturated thickness over the group's cells, divided by the merged cell's saturated
  thickness (its full thickness when confined). A confined cell counts with its full thickness,
  as MODFLOW treats it; a convertible cell that is dry in the regional solution counts with
  none. Weighting by full thickness instead would raise the K of a 100 ft bedrock cell under
  dry convertible placeholders from 0.015 to 2 ft/d. A group with no saturated thickness falls
  back to full thickness. Where confined placeholders join the bedrock (a stack thinner than
  1 ft), the bedrock's K rises to carry their transmissivity: from 0.0152 to 0.81 ft/d for two
  placeholders over 100 ft of bedrock, as in the regional model's column.
- Vertical K is the thickness-weighted harmonic mean over full thickness, so the vertical
  resistance of the group (the sum of thickness over vertical K) is unchanged.
- Specific storage and specific yield are thickness-weighted (they matter only in transient
  runs).

The horizontal K keeps transmissivity at the regional heads, and only there. At those heads
the column transmissivity is within 1% of the regional one in 99.84% of the 84,531 corridor
columns, and the corridor total matches to four digits. Away from them it does not. A thick
convertible host that is nearly dry in the regional solution, with saturated placeholders in
its group, takes almost their K (often 200 ft/d): 5,071 convertible hosts thicker than 10 ft
carry a merged K more than 10 times their own, 729 of them dry in the regional solution.
Counted over full thickness, column transmissivity is more than twice the regional value in
83 columns, more than 10 times in 43, and up to 70 times. Where the water table rises in those
columns, in a calibration or a transient run, they gain transmissivity the archive model does
not have. The vertical resistance of every column is kept exactly. These counts come from a
reviewer's script (`review/debugger/probe_real.py` in the overnight output), rerun for this
document.

A run made only of placeholder cells, with no real cell to join and too thin to stand alone,
stays thin. Such cells are removed (IDOMAIN = 0) unless a well, drain, general head or stream
reach sits in them. Recharge on a column removed whole is lost.

The regional NWT rerun reports its no-flow value (HNOFLO, 999 ft) for 53 active cells, 37 of
them in the corridor; the archive gives them a starting head of 1e30. NWT treats them as no-flow
cells, and so does the corridor model (IDOMAIN = 0). Wells and drains in them (18 and 15
records) are dropped, as NWT drops them.

The confined stack, the transmissivity-keeping K, the host's cell type and the removal of
placeholder-only runs are provisional and chosen by the agent. They came out of the failed
runs described under "Convergence" below.

The threshold of 1 ft is provisional and chosen by the agent. It sits in a gap in the archive's
thickness distribution: of 879,476 active cells, 246,085 are exactly 0.2 ft and 219 are 0.1 ft,
about 75 more are thinner than 1 ft, and the 30th percentile of thickness is 5.3 ft.

**The model is cut to the corridor.** The corridor is the box -2,000,000 to -1,925,000 m east and
2,900,000 to 2,985,000 m north in EPSG:5070. A column is kept if its centre lies in the box and
it has an active cell. Every face between a kept cell and an active cell outside becomes a GHB.
Its head h_b is the head of the outside cell in the regional MODFLOW-NWT solution (the archive
rerun, `docs/usgs_sepuget_benchmark.md` Check 4). Its conductance is the regional model's face
conductance at the regional heads: face width times the harmonic mean of the two cells'
transmissivities, over the distance between cell centres.

A GHB on the first kept cell is a fixed head one cell further out. A CHD on the kept cell would
pin its head, so a change of K during calibration could not move it; with the GHB the kept cell
responds. A toy test checks the construction: a parent model cut to its interior with these GHBs
reproduces the parent's interior heads to 1e-6 ft. On the real model, the NWT solution moves a
net 15.66 million ft3/d out of the corridor through the 3,306 cut faces (17.42 million out, 1.76
million in); base5 below moves 15.76 million (17.51 million out, 1.75 million in). A horizontal
K multiplier in the recalibration applies to the whole unit, outside the cut too, so it scales
these conductances; the heads at the cut stay at the NWT values. For convertible cells the
conductance is frozen at the regional saturated thickness, a linearisation. Using the NWT heads
at the cut, rather than heads from a MODFLOW 6 regional run, is provisional and chosen by the
agent: the NWT solution is the published, calibrated one, and the faithful MODFLOW 6 conversion
is known to differ from it at thin cells.

Streams (the SFR package) are cut the same way. Two stream reaches enter the corridor from
outside; each first reach inside gets the NWT streamflow at the crossing as a specified inflow.
Eleven reaches leave the corridor and simply end. The archive's stream loop at segment 471 is
routed to segment 472 as in the converter (Check 6 of the benchmark doc).

Everything else is the archive's steady-state model: recharge on the uppermost active cell of
each column, wells, drains, general heads at the coast, and the stream network with specified
stages. The solver is MODFLOW 6.7.0 with the Newton formulation and the delta-bar-delta setting
of PR #370.

## Convergence

All corridor runs are steady state, with the solver settings of PR #370 (Newton, BICGSTAB with
ILU(0), delta-bar-delta under-relaxation) unless noted, at most 500 outer iterations, and a
closure of 0.01 ft on the largest head change. The first versions of the model did not
converge. In the order they were run:

| Run | What differs | Outer iterations | Largest head change per iteration |
|---|---|---|---|
| 2 | first merge: thickness-weighted K, merged cell convertible if any part was | stopped near 195 | 100-300 ft (live log; no file kept) |
| 3 | K weighted by regional saturated thickness; host's cell type; placeholder-only runs removed | stopped at 191 | 250-650 ft (live log; no file kept) |
| 4 | run 3 with the 53 HNOFLO cells inactive | stopped at 28 | 925-25,233 ft in the second half, 37,868 at most |
| wet1 | run 4, dry recharge cells started 1 ft above their bottom | stopped at 73 | 304-16,375 ft in the second half, 21,687 at most |
| nomerge | the cut alone, no merging (control) | stopped at 489 | limit cycle of 7.6-85.3 ft from iteration 250 on |
| base5 | confined stacks; K that keeps the group's transmissivity | **366, converged** | 0.0088 ft at the end |
| strong | base5 with an ILUT(5) preconditioner and backtracking | stopped at 22 | 1,160-5,642 ft in the second half, 10,250 at most |
| mf6start | base5 started from the regional MODFLOW 6 heads | stopped at 32 | 611-3,843 ft in the second half, 59,741 at most |

Runs 4 to mf6start are kept with their solver logs (`cor.ims.csv`, one line per outer
iteration) under `corridor/` in the overnight output, which is where the numbers come from.
Runs 2 and 3 used the directory that base5 later overwrote; their numbers were read from the
solver log while they ran.

In runs 4 and wet1 the largest changes sat in dry layer 5 cells (unit A1, K = 200 to 10,000
ft/d) above 100 ft of bedrock. In the archive, recharge on such a column drains into the
confined placeholders of units E and F, which carry flow along the top of the bedrock. Merged
into a dry convertible layer 5 cell, those placeholders carry nothing, and the recharge has no
way out until layer 5 wets up. The control without merging cycled between the same few values
every 40 iterations from iteration 250 on, in two 0.2 ft convertible placeholders at the top of
their columns: the cells the merge removes. base5 converged after the confined stacks were
added. That is consistent with the missing sheet being the cause, but the runs do not isolate
it: base5 also changed how K is computed. Its last iterations are spent in a staircase of
perched layer 5 cells (K = 670-3,400 ft/d, 0.3 ft of water on their bottoms) at window rows
130-136, columns 94-96, over unit B with a vertical K of 0.00065 ft/d.

base5 met the 0.01 ft closure at iteration 366, but within its last 20 iterations the largest
head change still reached 5.18 ft. The solution is reached through those perched cells, and
whether it is the only one was tested by restarting it (see "Recalibration").

A run started from the heads of a converged run converges fast: base5 restarted from its own
heads took 2 outer iterations. Started from them, base5 with the layer 5 K raised by 10% took
77 outer iterations in a first test (3 min against 18 min cold, `scratch/warmtest.log`) and 90
in calibration attempt 1, where the seven K steps took 20 to 117. The recalibration uses such
warm starts.

## The corridor model before recalibration (base5)

The corridor holds 84,471 columns and 550,526 active cells (879,423 in the regional model).
Of the regional model's 246,375 cells thinner than 1 ft, 231,051 are merged away; 208,132 of
them lie in the corridor. 60 corridor columns made only of placeholders are removed, with 75
cells; they took 103,544 ft3/d of recharge, 0.08% of the corridor's 131.5 million ft3/d. No
placeholder-only cell holds a boundary record. At the cut, 3,285 faces carry a GHB; 21 faces,
where the regional head outside is below the bottom of the kept cell, carry the regional face
flow as a fixed flux (net 20,868 ft3/d out of the corridor). Two stream reaches enter the
corridor, one with 7.6 million ft3/d of NWT streamflow and one with none.

The run converged in 366 outer iterations (18 min). The water budget closes to 0.00%:
recharge brings 131.5 million ft3/d, the streams take a net 76.7 million, the drains 17.2
million, the archive's general heads a net 15.2 million, the cut a net 15.7 million and the
wells a net 6.6 million.

**Observations.** Two sets of measured heads:

- The 3,719 calibration wells of appendix table 1.7 of SIR 2024-5026 whose cell lies in the
  corridor, each with its average measured head, layer, row and column as published. The model
  head is that of the cell holding the well's archive cell after merging.
- NWIS wells (USGS National Water Information System) with QC-passed depth-to-water readings in
  2005-2015, a well depth and a land-surface altitude: 487 sites in the corridor, of which 403
  lie within 100 ft of a table 1.7 well and are dropped as duplicates. 44 of the rest fall in a
  kept column with an active layer at the well bottom. Their head is land-surface altitude
  minus the mean depth to water; altitudes in NGVD 29 are shifted by a constant +3.5 ft to NAVD
  88 (provisional, chosen by the agent). These wells are not table 1.7 wells, the archive
  model's steady-state targets; whether some were among its transient targets was not checked.
  They are the only wells here that may test the model outside its calibration data, and 44 is
  a small set.

Errors are simulated minus measured head, in feet (a positive mean error means the model is
too high). For reference, the same wells scored on the regional NWT rerun and on the faithful
MODFLOW 6 conversion of the regional model (Check 6 of the benchmark doc):

| Unit (layer) | n | Native ME | Native MAE | Native RMSE | NWT ME | NWT MAE | NWT RMSE | Faithful MF6 RMSE |
|---|---|---|---|---|---|---|---|---|
| All | 3,719 | 4.1 | 27.2 | 45.4 | -2.5 | 25.5 | 39.4 | 39.0 |
| L1 MFLU | 15 | -50.4 | 52.9 | 70.7 | -70.9 | 72.3 | 107.3 | 103.7 |
| L2 AL1 | 142 | 1.3 | 7.0 | 9.2 | 1.8 | 6.9 | 9.4 | 9.8 |
| L3 MFLV | 43 | 3.8 | 10.8 | 14.5 | 3.4 | 10.3 | 14.2 | 14.6 |
| L4 AL2 | 91 | 1.7 | 7.8 | 10.0 | 3.6 | 7.7 | 9.9 | 10.1 |
| L5 A1 | 275 | -0.7 | 16.9 | 32.2 | -7.3 | 16.8 | 30.7 | 29.5 |
| L6 A2 | 949 | -1.1 | 27.3 | 41.0 | -7.2 | 26.7 | 39.4 | 38.3 |
| L7 A3 | 973 | 2.2 | 23.9 | 33.0 | -2.2 | 23.5 | 33.2 | 32.5 |
| L8 B | 363 | 17.3 | 36.3 | 57.2 | 3.8 | 28.6 | 38.6 | 39.6 |
| L9 C | 454 | 5.2 | 27.7 | 40.2 | -1.4 | 25.7 | 36.2 | 36.0 |
| L10 D | 163 | 8.6 | 34.3 | 47.1 | 1.3 | 33.4 | 45.2 | 44.7 |
| L11 E | 71 | 8.9 | 41.7 | 59.6 | 3.1 | 38.5 | 55.9 | 56.4 |
| L12 F | 24 | -0.9 | 37.4 | 50.2 | -4.5 | 37.3 | 49.8 | 49.7 |
| L13 G (bedrock) | 156 | 25.4 | 58.1 | 113.7 | 6.8 | 49.1 | 80.9 | 81.6 |

68 of the 3,719 wells sit in cells that are dry in the native model; their simulated head is
the Newton head below the cell bottom.

At the 44 NWIS wells the native model has a mean error of +32.8 ft, MAE 50.7 ft and RMSE
64.5 ft; the NWT rerun +18.4, 49.4 and 64.1 ft. Both models are too high on average there, and
the errors are about twice those at the table wells. Part of that may be the wells' altitudes
(NWIS land-surface altitudes are often read from a map) and part the difference between a
point head and a 500 ft cell average; with 44 wells, the set cannot separate the two.

Before recalibration the native model fits the table wells worse than the archive model:
RMSE 45.4 ft against 39.4 ft, with the largest losses in unit B (57.2 against 38.6 ft) and in
the bedrock (113.7 against 80.9 ft). The alluvial and mudflow units of layers 2-4 are
unchanged. The faithful conversion scores like the NWT rerun (39.0 ft), so the change of code
alone does not explain the loss. What is left is the merge, the cut, and the perched,
partly dry state the solver ends in. The control without merging did not converge, so the
runs do not separate the three, and which cells carry the loss is not yet known. The cut
carries the regional net flux to within 1%, so the merge and the perched cells are where I
would look first; that is a judgement, not a test.

Reproduce (paths under the overnight output directory):

```
python scripts/build_mf6_corridor.py --extract-dir <out>/archive/model --work-dir <out>/corridor/base \
    --run --regional-mf6-heads <out>/mf6/ss/ses.hds --report <out>/corridor/base.json
```

The report holds every count above, the budget and the scores by unit.

## Recalibration

**What is fitted.** Multipliers on the archive model's values, fitted as natural logarithms:

- horizontal K of seven groups of layers: L1-4 (the alluvial and mudflow units), L5 A1, L6 A2,
  L7 A3, L8 B, L9 C, and L10-13 (D, E, F and the bedrock G);
- vertical K of the confining units A2, B and D (layers 6, 8 and 10), added by the test under
  "Before fitting";
- recharge.

Each group is one hydrogeologic unit, or several thin ones, with at least 214 calibration wells.
A multiplier scales K everywhere in its unit. A horizontal K multiplier therefore also scales
the conductances of the GHBs at the cut, whose heads stay at the NWT values. In the units
whose vertical K is not fitted, a horizontal K multiplier changes the anisotropy as well as
the transmissivity. The bounds are 0.1 to 10 for K and 0.75 to 1.33 for recharge. The groups
and bounds are provisional, chosen by the agent before any fit.

**Which wells.** The 3,719 table 1.7 wells in the corridor are split before fitting. The grid is
cut into blocks of 32 x 32 cells (16,000 ft, about 4.9 km). Blocks with (block row + 2 x block
column) mod 4 = 0 hold the 911 validation wells; the other blocks hold the 2,808 calibration
wells. No random numbers are involved, and no well location is shared across the split. The
split is not a clean holdout, for two reasons:

- The USGS calibrated the archive model's K and recharge fields on all 3,719 wells, validation
  wells included, so validation tests only the eleven multipliers.
- The blocks are not far apart: 290 of the 911 validation wells lie within 2,500 ft of a
  calibration well.

The fit sees calibration residuals only. Validation RMSE is used once per iteration, for the
stopping rule.

**How.** A Levenberg-Marquardt loop of the kind PEST uses, on the unweighted calibration
residuals (simulated minus measured head):

- Each iteration computes a forward-difference Jacobian, steps of 0.1 in ln K (K x 1.105) and
  -0.05 in ln recharge (x 0.951). Recharge steps down because raising it wets dry perched cells,
  and in attempt 1 that run did not converge in 500 outer iterations. A column whose run does
  not converge is retried once with the step reversed.
- Three damping values are tried, then two larger ones if none of the three lowers the
  calibration sum of squares. A candidate whose run does not converge is never accepted.
- A parameter whose composite scaled sensitivity is under 1% of the largest is held fixed in a
  step. A parameter that would cross a bound is set on it, and the rest are solved again.
- Every run starts from the heads of the last accepted point and may take 1,000 outer
  iterations, with the 0.01 ft closure of base5.
- The loop stops when validation RMSE rises while calibration RMSE falls, by any amount, and
  keeps the point before that step. The rule is applied only to the candidate the loop would
  accept, the one with the lowest calibration sum of squares; the other candidates' validation
  errors are recorded but not used. By construction the final validation RMSE cannot exceed the
  base one. The validation wells choose the stopping point.

**Identifiability.** At the final point the report gives the composite scaled sensitivity of
each parameter: the RMS, over the calibration wells, of the head change per unit change of ln
multiplier. It also gives the singular values and right singular vectors of the Jacobian, the
identifiability of each parameter for each number of singular vectors kept (Doherty and Hunt,
2009), and the linearised standard deviations and correlations. The standard deviations treat
the 2,808 residuals as independent. Nearby wells are not, so the deviations are too small.

**Before fitting: vertical K and solver noise.** Two reviewers expected the vertical K of the
confining units (A2, B and D, layers 6, 8 and 10) to control heads more than any horizontal K,
since the leakage through them sets the heads in the aquifers below. A rule was written down
before the test: a unit's vertical K joins the fit if its composite scaled sensitivity is at
least the median of the horizontal-K ones. Each vertical K was raised by the Jacobian's step
(x 1.105) at the base point:

| Parameter | Outer iterations | Composite scaled sensitivity (ft) | Without the top 1% of wells (ft) | Wells moving > 1 ft |
|---|---|---|---|---|
| Kv L6 A2 | 312 | 10.77 | 9.35 | 684 |
| Kv L8 B | 103 | 10.78 | 7.92 | 396 |
| Kv L10 D | 15 | 10.16 | 6.48 | 237 |
| Kh, median of 7 groups | | 5.53 | 3.88 | |

All three pass, so the fit has eleven parameters. The horizontal-K values come from the Jacobian
of calibration attempt 1, run before the cut conductances followed the multipliers. At the final
point of the calibration below, the horizontal-K median is 6.74 ft and the three vertical-K
values are 10.4-11.1 ft, so the test comes out the same there. A first try with vertical K x 3
converged for layer 8 (179 iterations), but layers 6 and 10 were still swinging by hundreds of
feet after 260 and 64 iterations and were stopped.

A finite difference is only as good as the solver's closure. A second rule was fixed in advance:
tighten the closure from 0.01 to 0.001 ft if the closure changes a Jacobian column by more than
0.055 ft RMS (10% of a median column). Re-solved at 0.001 ft, the base moved by 3.6e-7 ft RMS
and the layer 8 vertical-K column by 6.6e-6 ft RMS (largest 1.1e-4 ft). In these runs, meeting
the 0.01 ft closure left the heads far closer than 0.01 ft to the tighter solution, as
expected where Newton steps converge fast at the end. The closure stays at 0.01 ft. The test
covers one of the eleven columns, at base5. The recharge column has the largest sensitivity and
the slowest runs (685 to 859 outer iterations in the four Jacobians, one failure before its
reversed step converged), and it was not tested before the fit. It was tested after the fit,
at the kept point: re-solved at 0.001 ft (749 outer iterations), the recharge column of the last
Jacobian (run 55) changed by 3.5e-5 ft RMS (largest 4.2e-4 ft), against a column change of
2.12 ft RMS and the 0.055 ft threshold (`prefit/tight_rch_analysis.json`). Two columns of eleven
have now been tested; neither comes near the threshold.

**Is base5 the only solution?** base5 restarted from its own heads converges in 2 iterations
at the 0.01 ft closure (`scratch/warmtest.log`), and in 3 at 0.001 ft, where it moves by
3.6e-7 ft RMS (largest 9.2e-6 ft). Restarted from its heads plus 1 ft everywhere, it did not
converge: head changes per iteration grew to 66,206 ft between iterations 501 and 600, and the
run was stopped at iteration 699. Started from its heads minus 1 ft, the swing was 5,973 ft at
iteration 6, but that run was stopped at iteration 12 to free a processor, too early to say
whether it would have converged. So the +1 ft run is the only evidence: a start 1 ft higher did
not lead back to base5 in 699 iterations, and these runs cannot say whether another steady
solution exists. Every calibration run starts from the heads of the last accepted point, the
setting in which the steps above converged.

### Result (calibration attempt 3)

The run started at 17:20 and stopped by its own rule at 21:36. Iterations 1 to 3 lowered both
errors. In iteration 4 the candidate with the lowest calibration sum of squares (run 56,
damping 1) lowered the calibration RMSE by 1.8 ft and raised the validation RMSE by 0.19 ft, so
the loop kept the point of iteration 3:

| Iteration | Run | Calibration RMSE (ft) | Validation RMSE (ft) | Candidates that converged |
|---|---|---|---|---|
| 0 (base5) | 1 | 45.877 | 43.780 | |
| 1 | 15 | 44.297 | 43.062 | 1 of 3 |
| 2 | 28 | 43.261 | 42.656 | 2 of 3 |
| 3 (kept) | 43 | 42.556 | 42.455 | 2 of 3 |
| 4 (rejected) | 56 | 40.720 | 42.647 | 3 of 3 |

The 58 runs took 6.3 hours of solver time. Five did not converge in 1,000 outer iterations: four
lightly damped candidates, which the loop never accepts, and one recharge column of the third
Jacobian, which converged when its step was reversed.

**What the stop means.** The stop is the brief's rule applied as written. It is not evidence
that the fit had begun to overfit:

- The loop tests only the candidate with the lowest calibration sum of squares. The other two
  candidates of iteration 4 lowered both errors. Run 57 (damping 10, the value accepted in
  iterations 1 to 3) gave 42.076 ft on calibration and 42.395 ft on validation; run 58
  (damping 100) gave 42.498 and 42.445 ft. Run 56 differed from run 57 only in being ten times
  less damped.
- The 0.19 ft rise is smaller than the spread of validation RMSE over the eleven Jacobian runs
  at the kept point, 42.41 to 42.59 ft, each one step of a single multiplier.
- With the wells in dry cells left out, the rejected step has the lower validation RMSE: 38.22 ft
  against 38.56 ft on the 887 validation wells that are wet in both runs. A block bootstrap over
  the 24 validation blocks (5,000 resamples) puts the difference, rejected minus kept, between
  -1.56 and +0.64 ft at 95%.

Run 57 was not adopted, and the fit was not continued from it. Choosing run 57 now, because its
validation error is lower, would turn the validation wells into a selection set, and the 44 NWIS
wells would be the only check left. Keeping run 43 is provisional, chosen by the agent; the
decision is open. Run 57's full scores are in `score_run057.json`; the bootstrap is
`scratch/boot.py`, with its output in `scratch/boot.json`.

**Multipliers and how well the heads constrain them.** Composite scaled sensitivity (CSS) is in
feet of head per unit of ln multiplier, RMS over the 2,808 calibration wells, at the final
point. The standard deviation is of ln(multiplier), linearised, treating the residuals as
independent, so it is too small. "Identifiability" is the share of the parameter that lies in
the leading singular vectors of the Jacobian, for the 7 and the 10 largest of 11 (1 = resolved,
0 = not):

| Parameter | Final multiplier | CSS (ft) | sd of ln | Identifiability, 7 vectors | 10 vectors |
|---|---|---|---|---|---|
| Kh L1-4 (alluvial and mudflow units) | 2.106 | 2.24 | 0.395 | 0.00 | 0.07 |
| Kh L5 A1 | 1.445 | 6.74 | 0.144 | 0.81 | 0.98 |
| Kh L6 A2 | 1.270 | 4.60 | 0.213 | 0.05 | 1.00 |
| Kh L7 A3 | 0.886 | 8.77 | 0.121 | 0.80 | 1.00 |
| Kh L8 B | 1.894 | 3.88 | 0.242 | 0.01 | 0.99 |
| Kh L9 C | 1.000 | 9.78 | 0.116 | 0.86 | 0.99 |
| Kh L10-13 (D, E, F, bedrock) | 1.186 | 20.86 | 0.092 | 0.90 | 0.99 |
| Kv L6 A2 | 0.933 | 11.12 | 0.102 | 0.88 | 0.99 |
| Kv L8 B | 1.068 | 10.42 | 0.111 | 0.87 | 1.00 |
| Kv L10 D | 1.021 | 11.05 | 0.113 | 0.90 | 0.99 |
| Recharge | 0.940 | 42.40 | 0.071 | 0.93 | 0.99 |

The singular values run from 2,447 to 105 (condition number 23). The largest singular vector is
mostly recharge (identifiability 0.83 with one vector). No parameter fell under 1% of the largest
CSS, so none was held fixed, and none reached a bound. The largest correlations are between
recharge and the deep horizontal K (0.876) and between recharge and the vertical K of units D and
B (0.698, 0.669). That is consistent with steady heads constraining the ratio of recharge to
conductance, with these three trading against it. The horizontal K of layers 1-4 is resolved
only by the smallest singular vector, and that of unit B mostly by the ninth and tenth. With a
condition number of 23 these two are the least constrained parameters, not unconstrained ones.
The table shows 7 and 10 vectors to make that contrast visible; no criterion picked those
numbers. The same two moved the most: x 2.1 and x 1.9 at the kept point, and x 3.3 and x 4.65
in the rejected step of iteration 4.

**Errors by unit**, simulated minus measured head in feet, all 3,719 table 1.7 wells, with the
NWT rerun at the same wells for reference:

| Unit (layer) | n | base5 ME | base5 RMSE | Recalibrated ME | Recalibrated RMSE | NWT RMSE |
|---|---|---|---|---|---|---|
| All | 3,719 | 4.1 | 45.4 | -0.9 | 42.5 | 39.4 |
| L1 MFLU | 15 | -50.4 | 70.7 | -50.9 | 69.9 | 107.3 |
| L2 AL1 | 142 | 1.3 | 9.2 | -1.1 | 8.7 | 9.4 |
| L3 MFLV | 43 | 3.8 | 14.5 | 0.4 | 13.6 | 14.2 |
| L4 AL2 | 91 | 1.7 | 10.0 | -1.5 | 11.6 | 9.9 |
| L5 A1 | 275 | -0.7 | 32.2 | -5.7 | 29.8 | 30.7 |
| L6 A2 | 949 | -1.1 | 41.0 | -5.5 | 40.2 | 39.4 |
| L7 A3 | 973 | 2.2 | 33.0 | -2.9 | 32.6 | 33.2 |
| L8 B | 363 | 17.3 | 57.2 | 10.1 | 49.9 | 38.6 |
| L9 C | 454 | 5.2 | 40.2 | 0.1 | 39.1 | 36.2 |
| L10 D | 163 | 8.6 | 47.1 | 3.9 | 46.1 | 45.2 |
| L11 E | 71 | 8.9 | 59.6 | 4.1 | 58.6 | 55.9 |
| L12 F | 24 | -0.9 | 50.2 | -3.7 | 51.2 | 49.8 |
| L13 G (bedrock) | 156 | 25.4 | 113.7 | 16.1 | 100.1 | 80.9 |

**Other subsets** (base5 against the recalibrated model):

| Wells | n | base5 ME | base5 RMSE | Recalibrated ME | Recalibrated RMSE |
|---|---|---|---|---|---|
| Calibration | 2,808 | 3.7 | 45.88 | -1.3 | 42.56 |
| Validation | 911 | 5.4 | 43.78 | 0.2 | 42.45 |
| Calibration, wells in dry cells left out | 2,760 / 2,757 | 5.4 | 43.74 | 0.4 | 40.03 |
| Validation, wells in dry cells left out | 891 / 888 | 7.8 | 41.16 | 3.0 | 38.57 |
| At the water table (see below), all | 834 | -3.0 | 42.34 | -7.4 | 39.50 |
| At the water table, calibration | 684 | -1.7 | 41.22 | -5.9 | 37.79 |
| At the water table, validation | 150 | -9.2 | 47.09 | -14.3 | 46.53 |
| 10 or more cells from the cut | 3,381 | 3.7 | 44.95 | -1.4 | 42.54 |
| Under 10 cells from the cut | 338 | 8.4 | 49.38 | 4.0 | 42.44 |
| NWIS, not table 1.7 | 44 | 32.8 | 64.54 | 26.3 | 61.39 |

"At the water table" means the well's cell (after merging) is the uppermost active cell of its
column and the measured head lies between that cell's bottom and top. Wells in dry cells number
68 at base5 and 74 after recalibration. The bedrock wells carry 30% of the calibration sum of
squares at base5 and 26% after; layers 2-4 carry 0.3% at both points. At the NWIS wells the NWT
rerun has an RMSE of 64.1 ft and a mean error of +18.4 ft.

The water budget at the kept point closes to 0.00%: recharge 123.6 million ft3/d (x 0.94), net
outflow to streams 70.9 million, drains 14.6 million, the archive's general heads 17.0 million
and the cut 14.5 million. Through the same faces the NWT solution carries 15.66 million, so the
cut now carries 7% less than the archive model, where base5 carried 0.6% more (15.76 million).

**What the recalibration did and did not do.** It lowered the RMSE over all table wells from
45.4 to 42.5 ft, and the validation RMSE from 43.78 to 42.45 ft. The native model still fits the
table wells worse than the archive model (39.4 ft), most of all in unit B (49.9 against 38.6 ft)
and the bedrock (100.1 against 80.9 ft). Eleven unit-wide multipliers did not recover what the
conversion lost; the merge, the cut and the partly dry state each may carry part of that loss,
and the runs do not separate them. The fit improved most near the cut (49.4 to 42.4 ft) and in
unit B and the bedrock, where it started worst.

Some units got worse, and in the alluvial units only at the validation wells. Layer 4 (AL2) went
from 10.0 to 11.6 ft overall: its 51 calibration wells improved (8.26 to 7.55 ft) and its 40
validation wells did not (11.84 to 15.31 ft). The 25 validation wells of layer 2 (AL1) also rose,
9.20 to 9.95 ft. Both layers belong to the group whose horizontal K (x 2.1) the heads resolve
least. Layer 12 (F) went from 50.2 to 51.2 ft.

At the 44 NWIS wells the RMSE fell from 64.5 to 61.4 ft. A paired bootstrap over the wells puts
that change between -5.3 and -1.0 ft at 95%, but it treats nearby wells as independent, so the
interval is too narrow. Against the NWT rerun (64.1 ft) the difference is -2.7 ft, with an
interval of -9.2 to +3.5 ft, so at these wells the recalibrated model and the archive model
cannot be told apart. The recalibrated model is still too high there by 26.3 ft on average,
against the NWT rerun's 18.4 ft.

At the water table the RMSE fell from 42.3 to 39.5 ft over all 834 wells, and the gain is almost
all in the 684 fitted wells (41.2 to 37.8 ft). At the 150 validation wells it went from 47.1 to
46.5 ft, while the mean error moved from -9.2 to -14.3 ft. The median error over all 834 is
-1.7 ft, so the negative mean is consistent with a tail of wells where the model sits well
below the measured water table. The validation wells were calibration targets of the archive model, so the
1.33 ft validation gain tests the multipliers, not the model.

Reproduce:

```
python scripts/calibrate_mf6_corridor.py --extract-dir <out>/archive/model --work-dir <out>/calib \
    --report <out>/calib.json --start-heads <out>/corridor/base/cor.hds --warm-start --parallel 2 \
    --max-iterations 6 --outer-maximum 1000 --kv-layers 6,8,10
```

The report holds every run, the trace, the Jacobian's statistics and the diagnostics of the
base and final runs; the Jacobian itself is in `calib.jacobian.npz`. The unit table above was
scored on the run directories with the same code (`scratch/score_run.py` in the overnight
output, saved for base5, run 56 and run 43 as `score_base_rejected_final.json`), which
reproduces the report's calibration and validation RMSE to the digit.

### Attempts 1 and 2

Attempt 1 (16:12-16:38, eight parameters, 500 outer iterations at most) stopped in its first
Jacobian: the run with recharge x 1.105 did not converge in 500 iterations. Recharge now steps
down, a failed column is retried with the step reversed, and runs may take 1,000 iterations.
Attempt 2 (16:38-16:49) was stopped by hand during its first Jacobian after a reviewer found
that the cut GHB conductances ignored the K multipliers, so a multiplier changed the interior
but not the boundary. With the fix, every one of the 3,285 cut conductances doubles exactly at
Kh x 2.

## What this model can and cannot say yet

The corridor model gives steady-state heads in screened aquifers, averaged over 2005-15, on
500 ft cells. That is what table 1.7 measures and what the scores above test. It does not yet
give the water table, pore pressure or a Vs profile at the accuracy those need:

- At the 834 water-table wells the RMSE is 39.5 ft (12.0 m), with a mean error of -7.4 ft and a
  median of -1.7 ft. At the 150 of them that are validation wells it is 46.5 ft (14.2 m), mean
  error -14.3 ft. The hydrogeology reviewer put the need for pore pressure and Vs at about 1 m,
  with the seasonal swing.
- The model is steady. The transient model does not yet run in MODFLOW 6 (benchmark doc, Check
  6), so there is no seasonal or storm response.
- The merged horizontal K keeps transmissivity only at the regional heads (see "What the native
  model changes"); where the water table rises, some columns carry more transmissivity than in
  the archive model.
- base5 was not found again from starting heads 1 ft higher (699 iterations; the run from 1 ft
  lower was stopped too early to tell), so whether its solution is unique is not known.
- The calibration stopped on a validation rise of 0.19 ft, smaller than the spread between
  neighbouring runs, and a more damped candidate of the same iteration lowered both errors.
  The multipliers are where the brief's rule stopped the fit, not an optimum.
- The objective weights every well equally. The bedrock wells, with the largest misfits, carry
  a quarter of the calibration sum of squares, and the alluvial units at the surface under 1%.
