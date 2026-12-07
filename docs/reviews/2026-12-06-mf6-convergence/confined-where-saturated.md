# Strategy family: confined-where-saturated (issue #295, SE Puget Sound MF6 conversion)

Runs and write-up made with AI assistance (Claude Code). Run directories are under
`/tmp/claude-39101/s/088714042374/scratchpad/mf6_trials/runs/confined-where-saturated-*`, each with
`comparison.json`. The runner script is
`/tmp/claude-39101/s/088714042374/scratchpad/mf6_trials/cws/run_cws.py`.

## What was changed

ICELLTYPE was set to 0 (confined, full-thickness transmissivity) on convertible cells (layers 1-10)
whose NWT rerun head is at least `margin` ft above the cell top: 389,087 cells at a 5 ft margin and
339,370 at 20 ft, out of 622,901 convertible cells. The THICKSTRT variants also set ICELLTYPE -1 on the
remaining convertible cells whose archived starting head is at least 1 ft above the cell bottom
(133,503 cells at m5, 183,220 at m20), which fixes their transmissivity at K(strt - bot). Cells dry in
NWT stay convertible. Every confinement run is labelled **model_change** in `comparison.json`, because
ICELLTYPE is a model input and the equations differ wherever the assumption fails. If every confined
cell ended at or above its top, the converged heads would also solve the original equations; the
assumption check below shows that this does not hold.

Corridor numbers are over the corridor's saturated cells (n = 671,879), against the NWT rerun with the
52 cells holding 999.0 removed. "Passes at 5 ft" is true for every run that ever had a step of 5 ft or
less, which here is iteration 1; it says nothing useful about convergence.

## Runs

| tag (`confined-where-saturated-`) | change | fidelity | outer its | last dvmax (ft) | 0.01 / 0.1 / 5 ft | budget % | corridor median / p95 / max (ft) | within 1 ft | wall (s) |
|---|---|---|---|---|---|---|---|---|---|
| base 500 (reference) | none | - | 500 | 2.3 | no / no / yes | 1.83 | 0.202 / 4.98 / 262.0 | 0.788 | ~480 |
| `m5` | ICELLTYPE 0 where NWT head >= top + 5 ft; base IMS | model_change | 500 | 2.247 | no / no / yes | 1.80 | 0.203 / 4.99 / 291.0 | 0.788 | 700 |
| `m20` | same, margin 20 ft; base IMS | model_change | 500 | 2.180 | no / no / yes | 1.82 | 0.202 / 4.98 / 290.9 | 0.788 | 746 |
| `m5-thickstrt` | m5 plus ICELLTYPE -1 + THICKSTRT on wet convertible cells | model_change | 500 | -0.654 | no / no / yes | 4.82 | 0.701 / 21.38 / 369.0 | 0.554 | 810 |
| `m20-thickstrt` | m20 plus the same THICKSTRT set | model_change | 500 | -0.654 | no / no / yes | 4.82 | 0.701 / 21.38 / 369.0 | 0.554 | 818 |
| `m5-dbdk1e-2` | m5 plus DBD theta 0.9, kappa 0.01, gamma 0.2 | model_change | **216** | 0.0094 | **yes / yes / yes** | -0.00 | 0.616 / 9.41 / 312.6 | 0.596 | 465 |
| `m5-dbdk1e-3` | m5 plus DBD theta 0.9, kappa 0.001, gamma 0.3 | model_change | 500 | 0.143 | no / no / yes | 0.02 | 0.574 / 8.93 / 312.6 | 0.610 | 690 |
| `ctrl-nocfn-dbdk1e-2` | **unchanged model**, DBD theta 0.9, kappa 0.01, gamma 0.2 | solver_path | **289** | 0.0077 | **yes / yes / yes** | -0.00 | 0.617 / 9.45 / 285.8 | 0.596 | 502 |
| `restart-from-m5k2` | unchanged model started from the `m5-dbdk1e-2` heads, same IMS | solver_path | 500 | -48.98 | no / no / no | -0.00 | 0.617 / 9.45 / 285.8 | 0.596 | 805 |

Assumption check (confined cells whose final MF6 head is below the cell top / below the cell bottom):
`m5` 521 / 454, `m20` 179 / 169, `m5-dbdk1e-2` 536 / 460 (251 more than 10 ft below top, worst
-120.5 ft), `m5-thickstrt` 5,203 / 4,059. In the converged unchanged-model run, 352 of the m5 confined
cells sit below their top, so the assumption fails because the MF6 solution itself leaves those cells
partly saturated, not only because of the confinement.

## Findings

Confinement alone does nothing for convergence. With the base IMS, `m5` and `m20` crawl the same way
the base does (last dvmax 2.25 and 2.18 ft after 500 iterations, no sign flips in the last 50) and land
on the same corridor statistics (p95 4.99 and 4.98 ft against 4.98 ft). The dvmax cell in their last
100 iterations is the hot spot A cluster, L5 R203 C403 (84 and 87 times) and L5 R204 C403. Those cells
are dry in NWT, so no saturation-based mask can confine them; the family targets cells that were never
the problem. The maximum corridor difference rose from 262 to 291 ft at L5 R233 C296, in the thin-cell
sheet of hot spot B, where cells that NWT holds 150-286 ft above their top end below their bottom in
MF6 and, confined, keep their full transmissivity.

THICKSTRT makes things worse. It moves dvmax to other cells (L8 R88 C288, L5 R252 C324), stalls at
-0.65 ft, raises the budget error to 4.82% and the corridor p95 to 21.4 ft. The m5 and m20 THICKSTRT
runs give identical iteration histories and heads. The cells that differ between their masks all have
starting heads above the cell top, and the identical output is consistent with MF6 capping the THICKSTRT
thickness at top - bot; I did not check that in the source.

The one convergence in this family came from the relaxation settings, not the confinement. `m5-dbdk1e-2`
reached 0.01 ft in 216 outer iterations with a 0.00% budget error. The control, the unchanged model with
the same DBD settings (theta 0.9, kappa 0.01, gamma 0.2), converged too, in 289 iterations, with a 0.00%
budget error and dvmax falling smoothly over the last 15 iterations (0.19 to 0.008 ft). That control is
a solver_path change and a faithful solution of the converted model's discrete equations. Confinement
saved 73 iterations (about 35 s of wall time) and moved heads relative to the faithful solution by median
0.0006 ft, p95 0.067 ft, p99 0.55 ft, max 120 ft (5,361 cells over 1 ft, 451 over 10 ft, concentrated in
the 536 cells where the assumption fails). That is not worth a model change. With kappa 0.001 and
gamma 0.3, the confined model stalled at 0.14 ft after 500 iterations.

Converging moves the heads away from NWT. The converged MF6 solution, with or without confinement, has
a corridor median of 0.62 ft, p95 9.4 ft and 59.6% of cells within 1 ft, against 0.20 ft, 4.98 ft and
78.8% for the unconverged base at 500 iterations. 13,495 active cells differ from NWT by more than 20 ft
in `m5-dbdk1e-2` (86% above NWT); 6,799 of them are under 1 ft thick and 4,196 are dry in NWT. This
supports H2: the base's 4.98 ft p95 is an artifact of stopping early, and the MF6 Newton discretization
of this model, as converted, has a steady state roughly 9 ft (p95) from the NWT one. The remaining gap is
a discretization question (thin-cell conductance, upstream weighting), not a solver one.

The converged state is hard to re-enter. Restarting the unchanged model from the `m5-dbdk1e-2` heads
with fresh DBD weights produced a 2,009 ft first step and never got below 49 ft in 500 iterations, while
its final heads still matched the converged control to p99 0.006 ft (72 cells over 1 ft, max 29 ft).
The large steps sit in a few L5 and L6 cells (L5 R239 C277, L6 R88 C232, L6 R82 C260). So the converged
solution is reached only along a damped path; a Newton step from close by overshoots in a handful of
thin or nearly dry cells. This matches the earlier restart diagnostics from the 500-iteration base.
