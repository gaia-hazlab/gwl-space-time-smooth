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
the network. Two segments (162 and 199) do that in this model.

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

Only the steady-state model converts. The transient model uses ICALC = 1 (depth from
Manning's equation), which the converter refuses, and its input files were not unpacked.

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

## What this does and does not establish

Established: the archive's inputs load, the corridor lowland is inside the model, and the
recharge, drain and general-head terms of the converted model match the published budget at
the published heads.

Established on 2026-12-04: the archive reruns in MODFLOW-NWT and reproduces its published heads (Check 4).

Not established: a converged MODFLOW 6 steady state, and therefore the head and budget
differences the acceptance test of #295 asks for. Whether the thin-cell conductance rule is
what keeps the MODFLOW 6 run from settling is a reading of the two source codes and of where
the head differences sit. It was not tested by changing the rule.

Not done: the transient run, the comparison with the files in `output.zip`, a rerun of the
original model in MODFLOW-NWT, the export of layer surfaces to the 90 m grid, and the overlap
table for the eight gauge basins.

Options for a faithful benchmark, in order of effort: rerun the archive in MODFLOW-NWT and
use it as the reference, which needs an NWT executable in the environment; or accept the
MODFLOW 6 model as a new discretization, merge the sub-foot cells into their neighbours, and
recalibrate. The second is a modelling decision for the Theoretician and the Auditor, not an
engineering one.

## Reproduce

```
pixi run python -m src.data.fetch_usgs_sepuget_model fetch
pixi run python -m src.data.fetch_usgs_sepuget_model footprint
pixi run python scripts/convert_sepuget_to_mf6.py --sim ss --at-archived-heads
pixi run python scripts/convert_sepuget_to_mf6.py --sim ss
pixi run pytest tests/test_usgs_sepuget_model.py -q
```

The tests need no network and no archive files. They run the conversion on a toy NWT model
with the same package set.
