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
scores the model, and `scripts/calibrate_mf6_corridor.py` recalibrates it. The tests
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
pin its head, so a change of K during calibration could not move it. With the GHB the kept cell
responds, and before calibration the two choices give nearly the same heads. A toy test checks
the construction: a parent model cut to its interior with these GHBs reproduces the parent's
interior heads to 1e-6 ft. For convertible cells the conductance is frozen at the regional
saturated thickness, a linearisation. Using the NWT heads at the cut, rather than heads from a
MODFLOW 6 regional run, is provisional and chosen by the agent: the NWT solution is the
published, calibrated one, and the faithful MODFLOW 6 conversion is known to differ from it at
thin cells.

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
| 2 | first merge: thickness-weighted K, merged cell convertible if any part was | killed near 195 | 100-300 ft |
| 3 | K weighted by regional saturated thickness; host's cell type; placeholder-only runs removed | killed at 191 | 250-650 ft |
| 4 | run 3 with the 53 HNOFLO cells inactive | killed at 18 | 1,000-37,000 ft |
| wet1 | run 4, dry recharge cells started 1 ft above their bottom | killed at 40 | 1,000-20,000 ft |
| nomerge | the cut alone, no merging (control) | killed at 468 | limit cycle of 9-85 ft |
| base5 | confined stacks; K that keeps the group's transmissivity | **366, converged** | 0.0088 ft at the end |
| strong | base5 with an ILUT(5) preconditioner and backtracking | killed at 20 | 2,000-10,000 ft |
| mf6start | base5 started from the regional MODFLOW 6 heads | killed at 31 | 600-60,000 ft |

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

A run started from the heads of a converged run converges fast: base5 restarted from its own
heads took 2 outer iterations, and base5 with the layer 5 K raised by 10% took 77 (3 min
against 18 min cold). The recalibration uses such warm starts.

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
  88 (provisional, chosen by the agent). The NWIS wells are not calibration targets of the
  archive model, so they test it outside its calibration data, but 44 wells is a small set.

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
unchanged. The faithful conversion scores like the NWT rerun (39.0 ft), so the loss comes from
the merge and the cut, not from the change of code. Which of the two, and which cells, is not
yet known.

Reproduce (paths under the overnight output directory):

```
python scripts/build_mf6_corridor.py --extract-dir <out>/archive/model --work-dir <out>/corridor/base \
    --run --regional-mf6-heads <out>/mf6/ss/ses.hds --report <out>/corridor/base.json
```

The report holds every count above, the budget and the scores by unit.
