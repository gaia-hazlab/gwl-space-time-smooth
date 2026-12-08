# USGS southeast Puget Sound model as a MODFLOW 6 benchmark (issue #295)

Status on 2026-12-03. Written with AI assistance (Claude, acting as the gaia Scientific Coder
agent); the numbers below come from the scripts named in each section and have not been
reviewed by the Auditor or the Debugger & Tester.

## What the model is

Long, Wright, Fuhrig and Bright (2024, USGS SIR 2024-5026 chapters D-E,
doi:10.3133/sir20245026v2) built a MODFLOW-NWT model of the groundwater system of Pierce and
King counties: 416 rows by 433 columns of 500 ft (152.4 m) cells, 13 layers, a steady-state
version and a monthly transient version for 2005-2015. The model archive is
doi:10.5066/P9LU1PMQ. Lengths are in feet and time in days. The horizontal datum is NAD83
Washington State Plane South in US survey feet (EPSG:2286); heads are in feet above NAVD 88.

`data/raw/MANIFEST.md` lists what was downloaded, with sizes and checksums. The 10.6 GB
`output.zip`, which holds the published head and budget files, was not downloaded.

## Footprint against the Rainier-Tacoma corridor

`python -m src.data.fetch_usgs_sepuget_model footprint` reprojects the grid corners and the
archive's active-area polygon to EPSG:5070 and intersects them with the corridor box
(-2000000, 2900000, -1925000, 2985000 m; 6,375 km2).

| Quantity | Value |
|----------|-------|
| Active model area | 2,296 km2 |
| Corridor box inside the active area | 30.8% (1,963 km2) |
| Corridor box inside the grid rectangle | 50.5% |
| Active area that lies inside the corridor | 85.5% |

Tacoma, Orting, Enumclaw and the Newaukum Creek gauge (USGS 12108500) are inside the active
area. Paradise and the Rainier summit are outside the grid. The gauge sits 1.1 km inside the
northern edge of the active area. Whether the whole basin upstream of it is inside the model
was not checked against the basin polygon. The town positions are approximate
centre points.

Outputs: `data/processed/usgs_sepuget_model_footprint.json` (committed),
`data/processed/usgs_sepuget_model_outline_5070.geojson` and
`docs/figures/usgs_sepuget_model_footprint.png` (both gitignored, rebuilt by the script).

## Conversion to MODFLOW 6

The pixi `modflow6` package does not ship `mf5to6`. `scripts/convert_sepuget_to_mf6.py` reads
the NWT input with FloPy and writes each package for MODFLOW 6; its docstring has the
package-by-package table. Three points matter for anyone using the result.

Streams. Every stream segment of the steady-state model has ICALC = 0, meaning the stream
depth is given and not computed. MODFLOW 6 represents that as reaches with `STATUS SIMPLE` and
a specified stage. The routing rules follow the NWT source: a diversion segment receives the
diverted flow only, and the outflow of a segment that drains into a diversion segment leaves
the network. Two segments (162 and 199) do that in this model. Segment 471 drains into itself in
the archive; the converter routes it to segment 472 (Check 6) and refuses any stream network
that still contains a loop.

Thin cells. 28% of the active cells are under 1 ft thick; they are pinched-out layers kept as
pass-through cells. NWT computes the horizontal conductance between two cells from a
harmonic-mean hydraulic conductivity times the thickness and saturation of the upstream cell.
MODFLOW 6 with the Newton option takes the harmonic mean of the two transmissivities. For flow
from a 100 ft cell into a 0.2 ft cell of the same conductivity, the NWT conductance is about
250 times the MODFLOW 6 one.

Dry channels. In NWT a reach with ICALC = 0 that receives no inflow gains groundwater as soon
as the head is above the streambed top. A `SIMPLE` reach gains only above its stage, which is
higher by the stream depth.

The second and third points mean the MODFLOW 6 model is a different discretization of the
same inputs. Its steady state is not expected to equal the published one.

Since 2026-12-07 the transient model converts as well. 646 of its 1,024 segments use ICALC = 1
(depth from Manning's equation); they become `ACTIVE` reaches that compute their depth the same
way (Check 6).

## Check 1: the converted model evaluated at the archived heads

`--at-archived-heads` runs MODFLOW 6 without solving and prints the budget of the converted
model at `SES_ss/SES_ss_last.hds`. The readme describes that file as the final heads of an
earlier run of the same model, so it is a proxy for the published solution. The published
budget comes from the ZONEBUDGET listing in `ancillary.zip`, summed over its 19 zones.

| Term (ft3/d) | Published | MODFLOW 6 at archived heads | Difference |
|--------------|-----------|-----------------------------|------------|
| Recharge in | 1.5480e8 | 1.5480e8 | 0.00004% |
| Drains out | 1.5775e7 | 1.5774e7 | -0.002% |
| General-head in | 2.2887e6 | 2.2888e6 | +0.003% |
| General-head out | 2.7502e7 | 2.7501e7 | -0.004% |
| Wells in | 1.5862e6 | 1.6253e6 | +2.5% |
| Wells out | 8.9289e6 | 8.9675e6 | +0.43% |
| Streams, net to aquifer | -1.0648e8 | -1.0128e8 | 5.2e6 less gain by streams |

Recharge, drains and general-head boundaries reproduce the published budget to better than
0.005%, which says the grid, the active cells, those packages and the archived heads were read
correctly. The well difference is 0.02% of the 1.91e8 ft3/d total inflow; MODFLOW 6 applies
the injection rates as given, and why NWT reports 2.5% less was not looked into.

Stream leakage in and out are not comparable term by term. ZONEBUDGET reads NWT's cell-by-cell
file, where leakage is summed per cell, and MODFLOW 6 lists every reach. The net is
comparable, and it differs by 5.2e6 ft3/d, 2.7% of total inflow. A Python transcription of the
NWT ICALC = 0 rules, run at the archived heads, gives 1.3885e8 ft3/d from the aquifer to
streams (published 1.3888e8) and 3.180e7 ft3/d from streams to the aquifer (published
3.240e7). The same transcription without the dry-channel rule moves the net by 5.18e6 ft3/d.
So the dry-channel rule accounts for the stream difference at the archived heads; 2,823 of
11,480 reaches receive no inflow there. The transcription is in the session scratch space and
is not committed.

Because of that missing 5.2e6 ft3/d, the MODFLOW 6 budget at the archived heads is out of
balance by 2.57%. The published budget closes to 0.006%.

## Check 2: the MODFLOW 6 steady-state run

`python scripts/convert_sepuget_to_mf6.py --sim ss` starts from the archived heads and asks
for a maximum head change below 0.01 ft per outer iteration. The archive's NWT run used a
head tolerance of 5 ft.

The run did not converge. After 500 outer iterations (8 minutes on one core) the
maximum head change per iteration was still 2.3 ft and the model budget was out of balance
by 1.83%. The numbers below describe that unconverged state, compared with the archived heads.

| Cells | n | Median abs. difference | 95th pct. | Maximum | Within 1 ft |
|-------|---|------------------------|-----------|---------|-------------|
| All active | 879,424 | 0.23 ft | 5.6 ft | 262 ft | 78% |
| Archived head above cell bottom | 785,377 | 0.22 ft | 5.0 ft | 262 ft | 79% |
| Same, inside the corridor | 671,879 | 0.20 ft | 5.0 ft | 262 ft | 79% |
| Uppermost such cell per column, corridor | 82,988 | 0.35 ft | 7.8 ft | 262 ft | 71% |

The mean difference over all active cells is +0.66 ft: MODFLOW 6 heads sit higher. Drain
outflow is 15% above the published value (1.82e7 against 1.58e7 ft3/d) and general-head
outflow 4.8% below. The largest difference is in a 0.2 ft thick cell where the archived head
stands 286 ft above the cell top and MODFLOW 6 puts it 24 ft above. 8,212 cells differ by more
than 20 ft; about half of the affected columns are within two cells of a stream reach.

With the archive's own 5 ft tolerance MODFLOW 6 stops after one outer iteration, with heads
within 2.8 ft of the archived ones and a budget error of 1.84%. That result says only that one
Newton step from the archived heads is small. It is not a steady state.

Other solver settings tried, all with BiCGSTAB: an ILUT preconditioner (3 levels, drop
tolerance 1e-4) broke down in the second iteration; the under-relaxation values of the
archive's NWT file let the maximum head change grow back to 10-70 ft after 50 iterations;
switching off pseudo-transient continuation diverged within 10 iterations.

Against the simulated heads at the 3,992 calibration wells of appendix table 1.7, the
MODFLOW 6 cell heads have a median absolute difference of 1.1 ft. The archived cell heads
themselves differ from the table by 0.85 ft in the median, because the table values are
interpolated to the well positions.

## Check 3: thin cells as vertical pass-through (2026-12-04)

To test whether the thin cells keep the solve from settling, `--thin-passthrough-ft T` sets
IDOMAIN = −1 on active cells thinner than T ft that have an active cell above and below and hold no
boundary record (WEL, DRN, GHB, SFR, or recharge on the uppermost active cell). MODFLOW 6 then
connects the cells above and below directly. With T = 1 ft this removes 232,946 of the 879,476
active cells; T = 3 ft removes 233,098. Each run starts from the archived heads, with a target of
0.01 ft and a cap of 500 outer iterations.

| Run | Outer iterations | Max head change, last iteration | Saturated corridor cells: median abs. diff. | 95th pct. | Within 1 ft |
|---|---|---|---|---|---|
| Check 2 (no pass-through) | 500 | 2.3 ft | 0.20 ft | 5.0 ft | 79% |
| T = 1 ft | 500 | 0.33 ft | 1.11 ft | 36 ft | 48% |
| T = 1 ft, residual backtracking | 500 | 9.7 ft | 1.11 ft | 36 ft | 48% |
| T = 3 ft, residual backtracking | 500 | 6.2 ft | 1.13 ft | 36 ft | 48% |

None converged. Pass-through cuts the last head change sevenfold, so the thin cells are part of
why the solve does not settle. It also moves the heads away from the archived ones: the mean
difference in the corridor is +5.2 ft and the 95th percentile rises from 5.0 to 36 ft. The
sub-foot cells carry horizontal flow in the published model, and removing them makes a different
model, not a faithful conversion. Backtracking made the solve worse. (The head statistics of the
two T = 1 ft runs agree to three decimals in the corridor; their head files differ outside it.)

Run with `scripts/convert_sepuget_to_mf6.py --sim ss --thin-passthrough-ft 1 --tag _pt1` (and
`--backtracking`, `--tag`), produced with AI assistance (Claude Code).

## Check 4: the archive rerun in MODFLOW-NWT (2026-12-04)

`scripts/run_sepuget_nwt.sh` reruns the steady-state archive unchanged in MODFLOW-NWT 1.3.0, built
from the official source (`github.com/MODFLOW-ORG/mfnwt`, commit d21872a) with gfortran 8.5. The
prebuilt MODFLOW-ORG binary does not run on this host (it needs glibc 2.34; the host has 2.28). The
only change to the inputs is the path separator in the copied name file.

The run terminates normally after 23 outer iterations (203 inner), in 92 s on one core, with a
budget discrepancy of −0.01%, under the archive's own head tolerance of 5 ft. Against the archived
heads (`SES_ss_last.hds`), over all 879,424 active cells: median absolute difference 0.000 ft, 95th
percentile 0.007 ft, 99th 0.025 ft, maximum 1.9 ft; RMSE 0.017 ft. In the corridor's saturated
cells the 95th percentile is 0.005 ft and the maximum 1.5 ft.

So the published steady state reproduces on our machine, and the NWT rerun can serve as the
reference. Against it, the unconverged MODFLOW 6 run of Check 2 differs in the corridor's saturated
cells by a median absolute 0.20 ft, 95th percentile 5.0 ft and maximum 992 ft, with 79% of cells
within 1 ft. Numbers in `data/processed/usgs_sepuget_nwt_ss_comparison.json`. Produced with AI
assistance (Claude Code).

## Check 5: why MODFLOW 6 did not converge, and what converges (2026-12-06)

A Claude Code workflow ran 55 trials in six families plus combinations, each scored against the
NWT rerun of Check 4 on the corridor's saturated cells. One agent diagnosed the base run first; an
auditor agent rechecked the reported numbers at the end. Reports, the trial harness and the audit
are in `docs/reviews/2026-12-06-mf6-convergence/`. Every change is labelled as the same equations
(solver path only), a different discretization of the same inputs, or a change to the model.

**The base run was crawling, not cycling.** From iteration 102 to 500 one cluster held the
largest head change on every iteration. Within each stretch the change grew linearly with the
iteration count, which fits delta-bar-delta weights that collapsed to about 0.003-0.02 and regrew
by kappa = 1e-4 per iteration (an inference from the slope; the weights were not read). The
drift was global: between iterations 400 and 500, 13,323 cells moved more than 1 ft, 90% of the
moves upward, and the corridor 95th percentile against NWT got worse, from 4.64 to 4.98 ft.

Two hot spots carry most of the head differences:

- **A, a terrace at rows 198-208, columns 395-412.** Layer 5 has K of about 2,000 ft/d and is dry
  in NWT. MODFLOW 6 builds a mound there, 70-125 ft above NWT, at the wet/dry switch of a large
  horizontal conductance.
- **B, a sheet of 0.2 ft cells in layer 5 at rows 228-236, columns 294-308,** the uppermost active
  layer on an aquitard 170-213 ft thick. NWT holds a mound 150-286 ft above these cells; MODFLOW 6
  drains them to their bottom.

**Solver settings alone converge.** Delta-bar-delta with theta 0.9, kappa 5e-3, gamma 0.5 and
momentum 1e-3 reaches OUTER_DVCLOSE 0.01 ft in 300 outer iterations (766 s on one core) with a
budget error that rounds to 0.00%. Kappa 3e-3 takes 348 iterations; starting from the NWT heads
takes 308; a pseudo-transient spin-up followed by the old settings takes 326. Six routes that
solve the same equations reach the same field, agreeing to a 99th percentile of 0.012 ft or
better. That is consistent with a single MF6 steady solution; it does not prove one. This is now
the converter's default.

The converter with the new default, run end to end (`--sim ss`, 2026-12-06), reproduces this:
normal termination after 300 outer iterations, last head change 0.0098 ft, budget discrepancy
-0.0%, 8 minutes of MODFLOW 6 on one core. Against the archived heads, the corridor's saturated
cells give a median absolute difference of 0.619 ft and a 95th percentile of 9.45 ft. At the 3,992
calibration wells of appendix table 1.7 the median absolute difference is 1.49 ft; the archived
heads give 0.85 ft.

**The converged field is further from NWT than the unconverged run was.**

| Run | Converged | Corridor median abs. | 95th pct. | Max | Within 1 ft | Cells off > 20 ft |
|---|---|---|---|---|---|---|
| Base, stopped at 500 iterations | no | 0.202 ft | 4.98 ft | 262.0 ft | 78.8% | 8,212 |
| Same equations, new solver settings | yes, 300 it. | 0.617 ft | 9.45 ft | 285.8 ft | 59.6% | 13,381 |
| AMT-HMK averaging + new settings | yes, 261 it. | 0.316 ft | 6.05 ft | 285.9 ft | 73.3% | 15,571 |
| LOGARITHMIC averaging + new settings | yes, 298 it. | 0.372 ft | 6.73 ft | 285.9 ft | 67.6% | — |

The trial reports did not record the LOGARITHMIC run's count of cells off by more than 20 ft.

The base run's closer match came from stopping early. Converging moves 237,787 cells by more
than 1 ft from the 500-iteration heads, 97% of them upward.

**What remains is the conductance rule, not the solver.** NWT computes horizontal conductance
from a harmonic-mean K and the thickness of the upstream cell, chosen by flow direction. MODFLOW 6
6.7.0 has no upstream-thickness option. Its rules fix one hot spot and worsen the other:

- The default harmonic-transmissivity rule builds the mound at A.
  `ALTERNATIVE_CELL_AVERAGING AMT-HMK` brings A to within about 1 ft of NWT.
- At B, a 0.2 ft cell (K 200 ft/d) drains sideways into a 12.2 ft cell (K 7.7 ft/d). The
  harmonic rule gives about 19 times NWT's conductance there and AMT-HMK about 31 times, so both
  drain the sheet. AMT-HMK flips the bias: of its 15,571 cells off by more than 20 ft, 97.8% are
  below NWT and 80% are thin.

AMT-HMK differs from the faithful field by a 95th percentile of 9.22 ft on the corridor's
saturated cells. It is a different discretization, offered as an opt-in
(`--alt-cell-averaging AMT-HMK`), not as the conversion.

**Negative results.**

- Thickness floors that keep transmissivity (1, 5, 10 ft) and confining cells that are saturated
  in NWT are model changes. They converge only with the new solver settings, and then to a 95th
  percentile of 9.3-9.8 ft. The confinement assumption fails at the solution: 536 confined cells
  end below their top.
- Replacing SFR with RIV and DRN cells (NWT's dry-channel rule) changes neither convergence nor
  heads. At convergence the net stream exchange is -1.0459e8 ft3/d with SFR, against NWT's
  -1.0648e8 (1.8% less gain by streams). The same formulas give -1.0644e8 at the NWT heads, so the
  shortfall comes from the MF6 heads, not from the stream rule.
- The standard (non-Newton) formulation diverged at once. The COMPLEX and MODERATE presets,
  COOLEY under-relaxation and two linear-solver variants were slower or diverged. The name-file
  UNDER_RELAXATION flag had no effect: the iteration log was identical to the base.

**Caveats.**

- The convergence is marginal. The recommended run passes 0.01 ft only at its last iteration,
  and the working window is narrow. Kappa 1e-2 with gamma 0.5 limit-cycles (last change 22.7 ft
  after 500 iterations), and the archive's NWT relaxation values end at 7.4 ft.
- Restarting the unchanged model from its own converged heads with fresh relaxation weights
  (kappa 1e-2, gamma 0.2) took a 2,009 ft first step and never got below 49 ft in 500 iterations.
  Restarts and the transient model will need care.
- The transient model is untested with the new settings, and it has a known blocker. Archive
  segment 471 drains into itself, so the converter writes a closed reach loop, 5752-5759. MODFLOW
  6 warns about a circular dependency in every listing, and in the pseudo-transient runs the SFR
  inflow check at reach 5752 failed in every time step. This is probably a conversion defect.
  (Fixed on 2026-12-07; see Check 6.)
- SFR with a stage exactly at the streambed top appears to give a reach no conductance. That is
  an inference from the budget; the MF6 source was not read.

## Check 6: the stream loop and the transient model (2026-12-07)

**The loop.** Segment 471 is a small tributary of eight reaches (2,925 ft of channel) whose
streambed falls from 1,032.7 ft to 700.5 ft. Its OUTSEG is 471, in the SFR file and in appendix
table 1.1 alike, so the error is in the published input, not in FloPy's reading of it. The
archive itself says where the channel goes. The last reach of 471 and the first reach of segment
472 occupy the same cell (layer 5, row 268, column 289) at the same streambed top, 700.48 ft in
the SFR file. Segment 472 is a headwater: no segment drains into it and its specified inflow is
zero. Both segments belong to the same streambed-K parameter group (`puyalluprvalderton`). Of the
archive's 931 other segment junctions, 923 have the last reach of a segment and the first reach
of its OUTSEG in the same cell, and 7 more are one cell apart. So segment 471 joins segment 472,
and the converter now routes it there. Making it terminal instead would send its outflow out of
the network at a point where the archive has a channel continuing downstream. In NWT the loop
circulated 6.1e6 ft3/d (Check 5's stream trials).

The rule in the converter (`repair_self_loops`) is general: a segment that drains into itself
goes to the one headwater segment whose first reach lies in the cell of its last reach, at a
streambed no higher; without exactly one such segment it becomes terminal. `sfr2_to_mf6` then
refuses any network whose reach graph still has a cycle. MODFLOW 6 no longer reports a circular
dependency; its listing says the reach solution was ordered as a directed acyclic graph.

The fix leaves the steady state where it was. The converter run of 2026-12-07 converged after
301 outer iterations with a budget discrepancy of 0.0%. On the corridor's saturated cells the
heads differ from the archived ones by a median absolute 0.619 ft and a 95th percentile of
9.44 ft (Check 5: 0.619 and 9.45 ft). The net stream exchange is -1.0459e8 ft3/d, as in Check 5.

**ICALC = 1.** 646 of the transient model's 1,024 segments (7,226 of 11,481 reaches) compute their
stream depth from Manning's equation for a wide rectangular channel, all with Manning's n of
0.037. The NWT source (`gwf2sfr7_NWT.f`) and the MODFLOW 6.7.0 source (`gwf-sfr.f90`,
`gwf-sfr-steady.f90`) compute the depth the same way: d = (Q n / (C w S^0.5))^0.6, with the width
w interpolated to the reach midpoint, the reach slope S, and Q the midpoint flow less half the
reach's leakage. The only constant that differs is C. SFR2 uses CONST = 128390.4 (1.486 x 86400,
feet and days); MODFLOW 6 uses LENGTH_CONVERSION^(1/3) x TIME_CONVERSION, so the converter sets
LENGTH_CONVERSION = (CONST / 86400)^3 = 3.28138 and the two are equal. These reaches become
`ACTIVE`, with MANNING = ROUGHCH, and keep no specified stage. A test runs MODFLOW 6 on a toy
network and checks the simulated depth of each ACTIVE reach against the SFR2 formula to a
relative 1e-4. Only segment inflows change between stress periods in the archive; the converter
refuses a transient model whose geometry, roughness or routing changes.

**Smoke test: the first three months.** `--sim tr --max-periods 3` writes a copy of the transient
archive cut to its first three stress periods (31, 28 and 31 days, one time step each), with the
head-observation package left out, and converts that copy. `scripts/run_sepuget_nwt.sh` runs the
same copy in MODFLOW-NWT. Both start from the archive's starting heads, which the readme
describes as the December 2008 heads of an earlier run.

| | MODFLOW-NWT | MODFLOW 6, converter defaults |
|---|---|---|
| Period 1 | converged, 33 outer iterations | did not converge in 500 outer iterations |
| Period 2 | converged, 47 outer iterations | not reached |
| Period 3 | converged, 76 outer iterations | not reached |
| Budget discrepancy (rate) | -0.26%, -0.01%, -0.00% | -0.00% for the non-converged step of period 1 |
| Wall time, one core | 12.7 min | 38 min, after which MODFLOW 6 ended the run |

NWT converges to its own head tolerance of 5 ft. MODFLOW 6, with the delta-bar-delta setting that
solves the steady state, never got its largest head change per outer iteration below 58.6 ft in
the first time step; it was 104.8 ft at iteration 500. The cells that carried the largest change
in the last 200 iterations are of two kinds. Some are 0.2 ft placeholder cells with K = 200 ft/d,
for example in layer 5 at rows 239-243, columns 259-278, where NWT's own head falls by 76-97 ft
in that first month. Others are thick, high-K cells in layer 5 at rows 218 and 222, columns 36
and 28 (K 1,971 and 1,643 ft/d), whose starting heads are 0.1 and 11.2 ft above the cell bottom.
After the 500th iteration MODFLOW 6 wrote the heads and budget of that non-converged time step
and ended the run ("Simulation convergence failure", `mf6/tr_p3/mfsim.lst`). The budget closes
(-0.00%) although the largest head change in the last iteration was 104.8 ft, so here a closed
budget says nothing about convergence. Those heads are not a solution, and they were not
compared with NWT.

So the transient model now converts and MODFLOW 6 accepts it, but it does not yet run. The thin
cells that limit the steady state (Check 5) are again where the solve stalls, which is one more
reason for the native corridor model with merged cells (`docs/mf6_corridor.md`). Not tried
tonight: smaller time steps, adaptive time stepping, or other relaxation settings for the
transient run.

Commands, with `$OUT` an output folder outside the repository:

```
python scripts/convert_sepuget_to_mf6.py --sim tr --max-periods 3 --extract-dir $OUT/archive/model \
    --work-dir $OUT/mf6 --tag _p3 --report $OUT/mf6/tr_p3_comparison.json
MFNWT=<path to mfnwt> scripts/run_sepuget_nwt.sh $OUT/mf6/nwt_tr_p3/model/SES_tr
python scripts/convert_sepuget_to_mf6.py --sim tr --max-periods 3 --extract-dir $OUT/archive/model \
    --work-dir $OUT/mf6 --tag _p3 --compare-only \
    --nwt-heads $OUT/mf6/nwt_tr_p3/output/output.SES_tr/SES_tr.hds   # once MODFLOW 6 writes heads
```

Produced with AI assistance (Claude Code).

## What this does and does not establish

Established: the archive's inputs load, the corridor lowland is inside the model, and the
recharge, drain and general-head terms of the converted model match the published budget at
the published heads.

Established on 2026-12-04: the archive reruns in MODFLOW-NWT and reproduces its published heads (Check 4).

Established on 2026-12-06 (Check 5): the converted model converges in MODFLOW 6 with different
solver settings, and the remaining head differences come from the horizontal conductance rule at
thin cells, tested by changing the rule. The converged MODFLOW 6 heads differ from NWT in the
corridor's saturated cells by a median of 0.617 ft and a 95th percentile of 9.45 ft.

Established on 2026-12-07 (Check 6): the stream loop at segment 471 is an input error with a
clear physical fix, and the transient model converts, including its Manning-depth reaches.

Not established: whether those differences pass the acceptance test of #295, and a transient run.
The first transient time step does not converge in MODFLOW 6 with the steady-state solver
settings (Check 6).

Not done: a converged transient run, the comparison with the files in `output.zip`, the export of
layer surfaces to the 90 m grid, and the overlap table for the eight gauge basins.

Options for the benchmark: use the NWT rerun as the reference heads, which works now; accept the
faithful MODFLOW 6 field with its documented differences; or build the corridor model natively in
MODFLOW 6 with the sub-foot cells merged into their neighbours and recalibrate. On 2026-12-07 the
user chose the third; `docs/mf6_corridor.md` describes that model.

## Reproduce

```
pixi run python -m src.data.fetch_usgs_sepuget_model fetch
pixi run python -m src.data.fetch_usgs_sepuget_model footprint
pixi run python scripts/convert_sepuget_to_mf6.py --sim ss --at-archived-heads
pixi run python scripts/convert_sepuget_to_mf6.py --sim ss
pixi run python scripts/convert_sepuget_to_mf6.py --sim ss --alt-cell-averaging AMT-HMK --tag _amthmk   # not faithful
pixi run python scripts/convert_sepuget_to_mf6.py --sim tr --max-periods 3 --tag _p3   # Check 6; does not converge
pixi run pytest tests/test_usgs_sepuget_model.py -q
```

The tests need no network and no archive files. They run the conversion on a toy NWT model
with the same package set.
