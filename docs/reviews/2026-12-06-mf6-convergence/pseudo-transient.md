# Pseudo-transient continuation for the SE Puget Sound MF6 conversion (issue #295)

Written with AI assistance (Claude Code). All runs are under
`/tmp/claude-39101/s/088714042374/scratchpad/mf6_trials/runs/pseudo-transient-*`. Each has
`comparison.json`; the transient runs also have `steps.json` with the head change between saved
time steps. Scripts: `pt.py`, `pt_batch1.py` to `pt_batch4.py`, `pt_restart.py`, `pt_diag_sfr.py`
in the same folder. Extra comparisons are in `reports/pseudo-transient-extra.json`.

## Result in one paragraph

A transient spin-up followed by a separate steady-state run converged the unchanged steady-state
equations to OUTER_DVCLOSE 0.01 ft. The steady run started from the transient's last heads, used the
base IMS settings, and converged in 326 outer iterations; started from a second transient it took 338.
The budget discrepancy is -0.00% (in 203,195,792, out 203,195,952 ft3/d). The two converged solutions
agree to a maximum of 0.008 ft, so this looks like the unique steady solution of the MF6 equations.
It is further from NWT than the unconverged base: on the corridor's saturated cells the median is 0.617 ft,
p95 9.45 ft, max 285.8 ft and 59.6% within 1 ft, against 0.202 / 4.98 / 262.0 ft and 78.8% for the base
at 500 iterations. This is a solver path to the same discrete equations, so the remaining head
mismatch belongs to the discretization (thin cells, conductance and the Newton formulation), not to the solver.

## Runs

Fidelity: every run is a solver path. STO and TDIS change only the path to the steady state; the
steady restarts use the base packages unchanged, with only the starting heads (IC) replaced. The
transient end states are approximations of the steady state and are labelled as such.

| tag | change | fidelity | outer its | last dvmax (ft) | budget % | corridor median / p95 / max (ft) | within 1 ft |
|---|---|---|---|---|---|---|---|
| ats-sy0.1 | STO convertible (ICONVERT 1 L1-10), SS 1e-5/ft, SY 0.1; ATS dt0 1 d | solver path | 4 (killed) | 12,910 (diverging) | n/a | no heads | n/a |
| geo-sy0.1 | as above, 40 fixed steps TSMULT 1.5, dt1 4.5 d | solver path | 10 (killed) | 77,592 after -241,240 | n/a | no heads | n/a |
| ats-s0.01 | STORAGECOEFFICIENT S 0.01, SY 0.1, convertible; ATS dt0 1 d; base IMS | solver path | killed in step 1 | dt 1 d failed (100 its, -150.8), dt 0.25 failed (100, -37.6), dt 0.0625 passed in 49 | n/a | not compared | n/a |
| ats-s0.01-dbd / ats-s0.001-dbd | as above, dt0 0.01 d, archive DBD (theta 0.7, kappa 0.01, gamma 0.1) | solver path | killed in step 1 | S 0.001: 971.7 ft at dt 0.0025 d | n/a | not compared | n/a |
| ats-conf-dbd / ats-conf-base | ICONVERT 0 everywhere, S 0.01; ATS dt0 0.01 d | solver path | killed; dt cut to 1.6e-4 d | SFR reach 5752 check held every step (see below) | n/a | not compared | n/a |
| geo-conf-dbd | ICONVERT 0, S 0.01, 45 steps TSMULT 1.6 | solver path | killed after 5 steps | GWF passed 0.01 ft in 12 its in step 5; SFR held the rest | n/a | not compared | n/a |
| diag-sfrconv | one step, dt 0.01 d, SFR PACKAGE_CONVERGENCE output | diagnostic | 20 | -1.506 (SFR dinflowmax, reach 5752) | n/a | n/a | n/a |
| geo-conf-s0.01 | ICONVERT 0, S 0.01, 45 steps TSMULT 1.6 to 1e8 d, 30 its/step, CONTINUE | solver path (transient end) | 1,161, timed out at 2,400 s | last saved step ends at 9.54e6 d | not printed (timed out) | 0.617 / 9.44 / 285.8 | 59.5% |
| geo-conf-s0.001 | same with S 0.001 | solver path (transient end) | 977, timed out at 2,400 s | last saved step ends at 3.55e5 d | not printed | 0.617 / 9.44 / 267.0 | 59.6% |
| **ss-restart-base** | steady state, base IMS, start = geo-conf-s0.01 end | solver path | **326, converged** | 0.00985 (0.1 ft at 259, 5 ft at 180) | -0.00 | 0.617 / 9.446 / 285.8 | 59.55% |
| ss-restart-arch | same start, archive DBD values | solver path | 500, not converged | 7.36 | -0.00 | 0.617 / 9.446 / 285.8 | 59.55% |
| **ss-restart-base-from-s0.001** | steady state, base IMS, start = geo-conf-s0.001 end | solver path | **338, converged** | 0.00968 (0.1 ft at 266, 5 ft at 86) | -0.00 | 0.617 / 9.446 / 285.8 | 59.55% |

Wall times: each transient used the full 2,400 s timeout; the converged steady runs took 493 s and 339 s
on one core with the machine shared with other agents.

## Findings, including the negative ones

**Convertible storage does not damp the cells that need damping.** With ICONVERT 1 and a physical SY
of 0.1, the first time step diverged at dt 1 d and at 4.5 d (dvmax 12,910 ft and -241,240 ft). The
0.2 ft cells under a head far above their top get only SS times 0.2 ft of storage, and cells with heads
below their bottom (the dry stack at hot spot A) get none. A per-cell storage coefficient
(STORAGECOEFFICIENT) still failed in step 1 with convertible cells. Making every cell confined in STO
(ICONVERT 0, S 0.01 or 0.001 per cell) fixed this, because storage is then linear in head in every cell.
ICONVERT is read only by STO; Newton conductances still come from NPF ICELLTYPE, so this does not
change the steady equations.

**SFR reach 5752 blocks convergence of every transient step.** Once the groundwater change fell below
0.01 ft, the SFR package check took over: reach 5752 (L5 R272 C292) reports an inflow change of
exactly 150.6 ft x dt (d) on every outer iteration (-1.506 at dt 0.01 d, -38.62 at 0.619 d), whatever the
under-relaxation. The diagnostic run shows that this is the SFR `dinflowmax` term, not a stage change.
Its upstream reach 5759 has a streambed top of 700.5 ft against 1032.7 ft for reach 5752, which looks like
a geometry or connection problem in the converted network; I did not change it. Because of this, ATS
cut dt down to 1.6e-4 d and stalled, and the fixed-step runs used CONTINUE with every step ending at
its 30-iteration cap. The check did not block the steady restarts, which converged. With PACKAGE_CONVERGENCE
output on, ses.ims.csv reports the SFR value from the first iteration, so the per-step groundwater
convergence of the two long transients is not known.

**The transient reaches the same state from two different paths.** With S 0.01 (stopped at 9.54e6 d) and
S 0.001 (stopped at 3.55e5 d), the final heads agree at p95 0.0 ft, with 669 active cells more than 1 ft
apart. In the last saved step of the S 0.01 run (dt 3.6e6 d), the maximum head change was still 297 ft,
the p99 was 0.051 ft, and 42,850 cells moved more than 0.01 ft. So the transient end is near steady
almost everywhere, but not in a few hundred cells. The steady restart then needed 326 iterations,
with oscillating steps of up to 1,883 ft around iteration 74 before a monotone decay at about 3.5% per
iteration. The converged heads differ from the transient end by p95 0.003 ft and max 91.6 ft.

**The converged MF6 steady state sits further from NWT than the unconverged base.** Against the base at 500
iterations, the converged heads differ by median 0.31 ft, p95 6.11 ft and max 107 ft, and they are further
along the direction the base was drifting (H2). Hot spot A: L5 R203 C404 is at 1270.0 ft (bottom 1268.0,
NWT 1147.5, base 1269.3). Hot spot B: L5 R230 C297 drops to 716.0 ft, 0.2 ft above its bottom, against
1001.8 ft in NWT and 739.8 ft in the base. 13,381 active cells differ from NWT by more than 20 ft (8,212 in
the base); 87% of them are above NWT and 50% are under 1 ft thick. 3,787 cells are dry in NWT and wet in
MF6; 969 are the reverse. The archive's DBD values (kappa 0.01) did not converge from the same start
(7.36 ft after 500 iterations), so the base's small kappa helps once the start is close enough.

**What this means for the conversion.** The pseudo-transient path answers the convergence question: the
MF6 equations as converted have a steady solution that the base IMS settings can reach from a good start.
It does not make the conversion faithful. At convergence the corridor p95 is 9.45 ft and 40% of saturated
corridor cells are off by more than 1 ft. The fix has to come from the discretization side (H3: cell
averaging for thin cells, the upstream-weighting difference), and any such change should be judged on
this converged state, not on the 500-iteration base. The steady restart from these heads is also a cheap
way to test those changes, because it converges in about 330 iterations.
