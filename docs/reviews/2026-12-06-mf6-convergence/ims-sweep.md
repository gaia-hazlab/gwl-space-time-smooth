# ims-sweep: IMS solver settings for the SE Puget Sound MF6 conversion (issue #295)

Written with AI assistance (Claude Code). All runs start from the archived heads (the base
`ses.ic`), use the base DIS/NPF/packages unchanged, and change only IMS settings or the GWF
name-file Newton flag. Every run here is a **different solver path to the same discrete
equations** (fidelity class `solver_path`). Run directories:
`/tmp/claude-39101/s/088714042374/scratchpad/mf6_trials/runs/ims-sweep-*`, each with
`comparison.json` (and `killed_note.json` for the four runs stopped by hand).
Driver: `/tmp/claude-39101/s/088714042374/scratchpad/mf6_trials/ims_sweep/batch.py`.

Base DBD settings: theta 0.8, kappa 1e-4, gamma 0, momentum 0. OUTER_DVCLOSE 0.01 ft and
OUTER_MAXIMUM 500 in every run. "Pass 5 ft" is the harness flag (any outer iteration at or
below 5 ft); every run with a csv passes it at iteration 1, so it does not discriminate.
Corridor columns are the saturated cells of the Rainier-Tacoma corridor against the NWT rerun
(n = 671,879).

| tag | change | outer | last dvmax (ft) | pass 0.01 / 0.1 | budget % | median (ft) | p95 (ft) | max (ft) | within 1 ft |
|---|---|---|---|---|---|---|---|---|---|
| base (500 it, reference) | none | 500 | 2.317 | no / no | 1.83 | 0.202 | 4.98 | 262.0 | 78.8% |
| ims-sweep-dbd-k5e3 | DBD theta 0.9, kappa 5e-3, gamma 0.5, momentum 1e-3 | **300** | **0.0098** | **yes (300) / yes (261)** | -0.00 | 0.617 | 9.45 | 285.8 | 59.6% |
| ims-sweep-dbd-k3e3 | DBD theta 0.9, kappa 3e-3, gamma 0.5, momentum 1e-3 | **348** | **0.0088** | **yes (348) / yes (303)** | 0.00 | 0.617 | 9.45 | 285.8 | 59.6% |
| ims-sweep-dbd-k1e3 | DBD theta 0.9, kappa 1e-3, gamma 0.3, momentum 0 | 500 | 0.141 | no / no | 0.05 | 0.552 | 8.76 | 285.8 | 61.7% |
| ims-sweep-dbd-k1e2 | DBD theta 0.9, kappa 1e-2, gamma 0.5, momentum 1e-3 | 500 | 22.7 | no / no | -0.00 | 0.617 | 9.45 | 285.8 | 59.6% |
| ims-sweep-simple-g02 | SIMPLE under-relaxation, fixed 0.2 | 500 | -133.1 | no / no | -0.00 | 0.617 | 9.44 | 285.8 | 59.6% |
| ims-sweep-nam-nour | name file NEWTON without UNDER_RELAXATION | 500 | 2.317 | no / no | 1.83 | 0.202 | 4.98 | 262.0 | 78.8% |
| ims-sweep-moderate | COMPLEXITY MODERATE preset (DBD 0.9/1e-4, ILU0 MILU 0.97, 100 inner) | 500 | 9,354 | no / no | -182.6 | (diverged; max 6.6e6) | | | |
| ims-sweep-cooley | COOLEY under-relaxation | 62, stopped | 706.7 (stalled) | no / no | n/a | n/a | | | |
| ims-sweep-complex | COMPLEXITY COMPLEX preset (base DBD + 20 backtracks + ILUT 5, drop 1e-4) | 1 in 668 s, stopped | n/a | no / no | n/a | n/a | | | |
| ims-sweep-linear | ILUT 1 level drop 1e-3, RCM, DIAGONAL scaling, RELATIVE_RCLOSE 1e-4, 2 orthogonalizations | 10 in 669 s, stopped | 25.3 | no / no | n/a | n/a | | | |
| ims-sweep-linear-rcm | RCM, DIAGONAL scaling, INNER_MAXIMUM 100 (ILU0, absolute RCLOSE 100) | 49 in 617 s, stopped | -1,006 | no / no | n/a | n/a | | | |

## Findings

The MF6 conversion converges to OUTER_DVCLOSE 0.01 ft with IMS settings alone. DBD with
theta 0.9, gamma 0.5, momentum 1e-3 and kappa 5e-3 closed in 300 outer iterations (12 min 46 s
on one core), and kappa 3e-3 closed in 348 (10 min 19 s). Both terminate normally with a
budget discrepancy that rounds to 0.00%. The base stalls because its weights cannot regrow
(kappa 1e-4); kappa 1e-3 with gamma 0.3 got to 0.14 ft in 500 iterations and was still
falling. Kappa 1e-2 and SIMPLE 0.2 overshoot: the field settles but a few cells keep a
limit cycle (kappa 1e-2 at L5 R27 C253, 20 sign flips in the last 50; SIMPLE 0.2 at
±65-290 ft in the hot spot B thin-cell sheet, L5 R226-234 C280-298).

The converged answer is reproducible but it is further from NWT, not closer. The two
converged runs agree with each other to 0.164 ft max (299 cells over 0.1 ft, none over 1 ft),
and the late iterates of kappa 1e-2 and SIMPLE 0.2 sit on the same field outside their few
oscillating cells. Against NWT, the corridor's saturated cells give median 0.617 ft, p95 9.45 ft,
max 285.8 ft and 59.6% within 1 ft, against 0.202 / 4.98 / 262.0 / 78.8% for the unconverged
base at 500 iterations. Relative to the base-500 heads, 237,787 cells moved more than 1 ft
and 97% of those moves are upward, which is the drift the diagnosis saw, carried to its end.
13,381 cells differ from NWT by more than 20 ft (87% above NWT; 50% under 1 ft thick; 32% dry
in NWT), up from 8,212 in the base. 3,787 cells are dry in NWT and wet in MF6; 969 the reverse.
The largest difference is still L5 R230 C297 (0.2 ft thick, hot spot B), now -285.8 ft.
At hot spot A, L5 R203 C403 sits at 1261.7 ft against an NWT head of 1142.1 ft and a cell
bottom of 1261.0 ft. Because these runs change only the solver path, the 9.45 ft p95 is the
gap between the MF6 discrete equations and the NWT ones for this model, and the earlier
4.98 ft was partly an artefact of stopping early. This supports hypothesis H2: closing the
gap to NWT needs a discretization change (conductance rule, thin-cell treatment, SFR dry-channel
rule), not a solver setting.

Negative results. The Newton UNDER_RELAXATION flag in the GWF name file has no effect: the
run reproduces the base `ses.ims.csv` byte for byte. COOLEY stalls from outer iteration 10,
repeating the same 706.72 ft change at L2 R127 C280 with 162 inner iterations per outer
iteration; the heads stop moving and the run was stopped at 62. The MODERATE preset
(MILU 0.97, 100 inner) diverges to steps of 1e4-8e4 ft and a -182.6% budget. The COMPLEX
preset uses the base DBD weights plus backtracking and ILUT(5); it spent 11 min on its second
outer iteration and was stopped, so it adds nothing over the earlier backtracking and ILUT
failures. Both linear-solver variants made things worse: with RELATIVE_RCLOSE 1e-4 plus ILUT(1),
RCM and diagonal scaling, the inner solve hit 300 iterations on every outer iteration after
the first, and with RCM, diagonal scaling and a 100-iteration cap it hit the cap every time
and produced steps up to 19,360 ft. The base ILU(0) BICGSTAB linear setup is adequate. CG was
not run: the Newton Jacobian is nonsymmetric, and the linear solver is not the limit here
(base late outer iterations use 8-17 inner iterations). The SIMPLE complexity preset was not
run either; it carries no under-relaxation, and PTC-off runs already diverged.

Recommended IMS for the conversion as it stands: DBD theta 0.9, kappa 3e-3 to 5e-3, gamma 0.5,
momentum 1e-3, everything else as the base. It converges faithfully to the MF6 discretization
of the archive inputs. It does not reproduce NWT to the 5 ft p95 level, and nothing in this
family can, since all of it solves the same equations.
