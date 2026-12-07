# Thickness floor: SE Puget Sound MF6 conversion (issue #295)

Written with AI assistance (Claude Code). All runs are scratch runs under
`/tmp/claude-39101/s/088714042374/scratchpad/mf6_trials/runs/`. The geometry builder is
`/tmp/claude-39101/s/088714042374/scratchpad/mf6_trials/tf.py` and the run wrapper is `tf_run.py`.

## What was changed

Every active convertible cell (ICELLTYPE 1, layers 2-10) thinner than a floor `tmin` was thickened to `tmin` by
moving layer interfaces. The top of each column and the model bottom stay fixed (largest change
in the layer 13 bottom: 5e-13 ft). The added thickness comes from the nearest active cell below
that can give it up and still be at least `tmin` thick, so cell bottoms only move down. This
matters: in a first version that also took thickness from cells above, 18 or more SFR reaches ended up with
their bed bottom below the raised cell bottom and MF6 stopped on input. The fallback to a donor
above is allowed only if no SFR, DRN or GHB cell lies between the thin cell and the donor. Cells
with no donor stay thin (1,520 cells at 1 ft, 2,018 at 5 ft, 3,299 at 10 ft). The confined
layers 11-13 were not changed.

For every cell whose thickness changed (the thin cell and its donor):

- K_new = K × t_old / t_new, so K × thickness (transmissivity at full saturation) is unchanged.
- K33_new = K33 × t_new / t_old, so each half-cell vertical resistance t/(2 K33) is unchanged.
  Without VARIABLECV, MF6 computes vertical conductance from full cell thickness, so every
  vertical conductance in the model is exactly unchanged.
- Cells between a thin cell and its donor keep their thickness, K and K33, but move down.

What is not preserved: the elevation of every moved interface, and therefore the saturated
thickness and transmissivity of partly saturated cells, the wet/dry switch point, and the position
of cells relative to stream beds, drains and GHB stages. Interface moves: up to 7.2 ft (p99 5.6
ft) at a 1 ft floor, 44.4 ft (p99 33.6 ft) at 5 ft, 90.0 ft (p99 74.1 ft) at 10 ft. Cells changed:
259,683 / 270,450 / 307,829.

**Fidelity class: model change** (geometry and parameters). None of the floor runs is a
faithful conversion. The control run is a solver-path change only.

Heads are compared cell by cell with the base geometry. In a thickened cell the head is the head of
a cell whose centre has moved by a few feet (1 ft floor) to tens of feet (10 ft floor).

## Runs

Corridor numbers are over the corridor's saturated cells (n = 671,879), against the NWT rerun.
Base for reference: 500 iterations, not converged, last dvmax 2.3 ft, budget 1.83%, median 0.202
ft, p95 4.98 ft, max 262.0 ft, 78.8% within 1 ft.

| tag | change | fidelity | outer its | last dvmax (ft) | 0.01 / 0.1 / 5 ft | budget % | median | p95 | max | within 1 ft |
|---|---|---|---|---|---|---|---|---|---|---|
| thickness-floor-1ft | floor 1 ft, base IMS | model change | 500 (cap) | 0.408 | no / no / yes | 0.36 | 0.421 | 7.51 | 285.8 | 66.2% |
| thickness-floor-5ft | floor 5 ft, base IMS | model change | 300 (cap) | -0.152 | no / no / yes | 0.09 | 0.516 | 8.81 | 286.3 | 62.1% |
| thickness-floor-10ft | floor 10 ft, base IMS | model change | 300 (cap) | -0.192 | no / no / yes | 0.00 | 0.549 | 10.19 | 287.3 | 60.6% |
| thickness-floor-5ft-k1e-3 | floor 5 ft + DBD kappa 1e-3, theta 0.9, gamma 0.2 | model change | 350 | -0.0097 | yes (it 350) / yes (it 301) / yes | 0.00 | 0.654 | 9.77 | 286.3 | 58.0% |
| thickness-floor-1ft-k1e-3 | floor 1 ft + same DBD | model change | 463 | 0.0042 | yes (it 463) / yes (it 416) / yes | 0.00 | 0.644 | 9.31 | 285.8 | 58.7% |
| thickness-floor-control-k1e-3 | base geometry + same DBD | solver path | 500 (cap) | 0.141 | no / no / yes | 0.05 | 0.552 | 8.76 | 285.8 | 61.7% |
| thickness-floor-test5_om3 | floor 5 ft, 3 iterations (input check) | model change | 3 (cap) | -775.2 | no | -9.8 | 0.180 | 4.79 | 257.9 | 78.9% |

The 5 ft and 10 ft base-IMS runs were first started with a 500-iteration cap. With 24 mf6
processes on the machine they ran at about 5 s per outer iteration and would have hit the 2,400 s
timeout before writing heads, so I stopped them at iterations 128-129 and reran them with a
300-iteration cap. Wall times were 536-913 s per run.

## Findings

The floor makes the model converge only together with faster DBD regrowth. With the base IMS
settings (kappa 1e-4), none of the three floors reached 0.1 ft. At 300-500 iterations the last
dvmax was 0.15-0.41 ft, which is smaller than the base's 2.3 ft at 500. With kappa 1e-3, theta 0.9
and gamma 0.2, the 5 ft floor reached 0.01 ft at outer iteration 350 and the 1 ft floor at 463,
both with a 0.00% budget error. The control with the same IMS settings and the original geometry
had not converged at 500 iterations (last dvmax 0.141 ft, budget 0.05%, no sign flips in the last
50). So the floor shortened the run, but most of the change in dvmax comes from the relaxation
settings. I did not run the control past 500 iterations, so I cannot say whether it would
converge on its own a little later.

The converged answers sit further from NWT than the unconverged base does. The corridor p95 is
9.31 ft (1 ft floor) and 9.77 ft (5 ft floor), against 4.98 ft for the base at 500 iterations.
The fraction within 1 ft drops from 78.8% to 58-59%. This agrees with H2 from the diagnosis: the
MF6 iterate moves away from NWT as it converges. The floor itself is a small part of that move.
The converged 1 ft floor run and the control differ from each other by a median of 0.022 ft and a
p95 of 1.52 ft (max 19.8 ft) on the corridor's saturated cells. That number includes the
control's remaining non-convergence. The 5 ft and 1 ft converged runs differ by p95 1.74 ft (max
44.5 ft). In the base-IMS runs a thicker floor gives a worse head match (p95 7.51, 8.81 and
10.19 ft at 1, 5 and 10 ft).

Neither hot spot changes. At hot spot A (R203 C403-407, layer 5) MF6 stays 89-122 ft above NWT
in every run, as in the base. At hot spot B (R230-231 C297, layer 5) the difference goes from
-262 ft in the base to -276 to -286 ft with a floor. Thickening the 0.2 ft cells with T preserved
does not remove the conductance difference between NWT (upstream saturated thickness) and MF6
Newton (harmonic mean of transmissivities). It only changes how the thin cells wet and dry. The
cells more than 20 ft off NWT went from 8,212 in the base to 11,828 (1 ft floor, base IMS) and
16,030 (5 ft floor, converged).

Conclusion for this family: a transmissivity-preserving thickness floor is a model change.
Combined with DBD kappa 1e-3, theta 0.9 and gamma 0.2, it gives a model that converges to
0.01 ft with a 0.00% budget error. That model does not reproduce NWT better: corridor p95 is 9.3
ft against the base's 4.98 ft. The relaxation change alone (the control) gets close to the same
heads without changing the model, so the faithful route is to make the solver-path change
converge on the original geometry, for example with a longer cap or a slightly larger kappa.
After that, the roughly 9 ft p95 gap to NWT will still have to be explained through the
conductance formulation, not through cell thickness.
