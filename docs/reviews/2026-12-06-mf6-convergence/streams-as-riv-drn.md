# Streams as RIV/DRN: MODFLOW 6 conversion of the SE Puget Sound model (issue #295)

Strategy family `streams-as-riv-drn`, 2026-12-06. Runs, comparisons and this report were produced
with AI assistance (Claude Code) and have not been reviewed.

## What was done

**Reach flow classes from the reference.** The NWT rerun in `data/processed/usgs_sepuget_nwt` saves
stream leakage and streamflow per cell only (ISTCB2 = -50), so it cannot say which reach had inflow.
I copied the NWT model to `scratchpad/mf6_trials/sfr_nwt/`, set ISTCB2 to a formatted unit (91) and
reran MODFLOW-NWT. Nothing else changed. The run ended normally after 1 min 41 s and wrote the
per-reach table `sfr_nwt/output/output.SES_ss/SES_ss_sfr_reach.txt`. Of the 11,480 reaches:

- 2,793 have no inflow. 403 of them gain water under the dry-channel rule, 11.8e6 ft3/d in total,
  and 2,390 carry no leakage.
- 8,687 have inflow. In 112 of them the loss to the aquifer uses all of the inflow
  (flow-limited, 3.90e6 ft3/d).

The NWT listing gives stream leakage of 4.9003e7 ft3/d into the aquifer and 1.5549e8 ft3/d out of
it, a net of -1.0648e8, which matches the published net. MF6 reaches are numbered like NWT reaches:
all 11,480 cells match, and the conductances agree to 0.05%.

**A check on the transcription.** A Python routing of the NWT ICALC = 0 rules over the MF6 SFR
network (`streams/sfrlib.py`), run at the NWT heads, gets the dry/flowing class right for 11,479 of
11,480 reaches. Its net leakage is -1.0644e8 ft3/d against NWT's -1.0648e8. The RIV/DRN formulas
reproduce NWT's per-reach leakage except at the 112 flow-limited reaches. Treated as RIV, those
reaches would lose 2.02e7 ft3/d at the NWT heads instead of 3.90e6.

**A side finding.** Segment 471 drains into itself in the archive (OUTSEG = 471). The converter
writes it as a closed loop, reaches 5752 to 5759. NWT ends with 6.1e6 ft3/d circulating in that
loop. The router breaks the loop and feeds reach 5752 the NWT loop flow. I did not check what MF6
SFR does with the loop.

**Variants.** Each starts from the archived heads with the base IMS settings and a 500 outer
iteration cap.

- `nwtclass`: SFR removed. No-inflow reaches become DRN at the streambed top with the SFR
  conductance (NWT's dry-channel rule). Flowing reaches become RIV at the specified stage, with the
  bottom at streambed top minus thickness. The 112 flow-limited reaches become WEL injection at
  their NWT loss rate.
- `nwtclass-nowel`: as `nwtclass`, but the 112 flow-limited reaches are RIV. This variant takes
  only the classes from the reference, no fluxes.
- `iter1`: classes recomputed once by routing the NWT rules over the 500-iteration heads of
  `nwtclass`. 132 reaches went from dry to flowing, 37 from flowing to dry and 76 changed
  flow-limited status, leaving 2,698 DRN, 8,660 RIV and 122 WEL (4.08e6 ft3/d).
- `sfr-drytop`: the cheaper variant. SFR is kept, and the stage of the 2,793 no-inflow reaches is
  set to the streambed top.
- `sfr-drytop-eps`: as `sfr-drytop`, with the stage at streambed top + 0.001 ft.

**Fidelity.** All five runs are labelled `model_change`. Each replaces a stream boundary, or its
stage data, with values fixed from the NWT solution. A reach cannot change class during the solve,
and `nwtclass` and `iter1` also fix a flux. The changes follow NWT's own rules at the reference
state, but the result is not an independent conversion.

## Results

Corridor statistics are over the saturated corridor cells against the NWT rerun (n = 671,879).
Stream fluxes are in 1e7 ft3/d: into the aquifer / out of the aquifer / net. NWT rerun: 4.900 /
15.549 / -10.648.

| Run | Change | Fidelity | Outer it. | Last dvmax (ft) | Budget % | Corridor median / p95 / max (ft) | Within 1 ft | Streams in / out / net |
|---|---|---|---|---|---|---|---|---|
| base (500) | none | reference conversion | 500 | 2.32 | 1.83 | 0.202 / 4.98 / 262.0 | 78.8% | 4.442 / 14.613 / -10.171 |
| `nwtclass` | RIV + DRN + WEL, NWT classes | model_change | 500 | 1.60 | 1.77 | 0.196 / 4.99 / 262.5 | 78.8% | 4.806 / 14.982 / -10.176 |
| `nwtclass-nowel` | RIV + DRN, NWT classes | model_change | 500 | 1.52 | 1.82 | 0.192 / 4.93 / 259.8 | 79.0% | 5.174 / 15.328 / -10.155 |
| `iter1` | RIV + DRN + WEL, classes from MF6 heads | model_change | 500 | 3.10 | 1.78 | 0.197 / 4.98 / 262.2 | 78.8% | 4.829 / 15.001 / -10.172 |
| `sfr-drytop` | SFR, stage = streambed top on no-inflow reaches | model_change | 500 | 1.55 | 2.03 | 0.215 / 5.12 / 261.5 | 78.1% | 4.295 / 14.388 / -10.093 |
| `sfr-drytop-eps` | as above, + 0.001 ft | model_change | 500 | 2.17 | 1.79 | 0.202 / 4.98 / 262.3 | 78.8% | 4.799 / 14.973 / -10.174 |

None of the runs converged at 0.01 ft or at 0.1 ft. All pass the archive's 5 ft tolerance at the
first outer iteration, as the base does. No run had an inner solve reach INNER_MAXIMUM, and none
had a sign flip of dvmax in the last 50 iterations. Wall times were 506-694 s on a loaded machine.

## Findings

The stream representation does not explain the failure to converge, and it barely moves the heads.
In every variant the maximum head change sits in the hot spot A terrace cluster (L5 R203-204 C403;
L1 R203 C403 in `sfr-drytop-eps`) for the last 100 iterations. It crawls upward at 1.5-3.1 ft
per iteration, the same as the base. The first diagnosis found the stream reaches in those
columns to carry no flow, which fits this result.

Corridor p95 stays between 4.93 and 5.12 ft, against 4.98 ft for the base. Split by distance to
a reach column, the near-stream p95 (312,221 cells) is 6.67-6.69 ft for the RIV/DRN runs against
6.67 ft for the base. At the reach cells themselves (8,113) it is 5.54-5.69 ft against 5.60 ft.
Numbers are in `streams/nearstream.json`.

The gross stream terms move toward NWT with RIV/DRN: leakage into the aquifer goes from 4.44e7 to
4.81e7 ft3/d, and gain from the aquifer from 1.461e8 to 1.498e8. The net does not move. It stays
at -1.016e8 to -1.018e8 in every variant, 4.7e6 ft3/d short of NWT's -1.0648e8. Drain outflow
stays at 1.82e7 ft3/d (published 1.58e7).

At the NWT heads the same RIV/DRN formulas give a net of -1.0644e8. So the shortfall in the MF6
runs comes from where the unconverged heads have drifted, not from the stream rule. It is about
the size of the 1.8% budget error itself. I read this as: the Check 1 stream difference, which the
dry-channel rule explains at the archived heads, says nothing about convergence. That reading is
an inference from these budgets.

Iterating the classes once from the MF6 heads changed 245 reaches and left the outcome the same.
The cheap variant first failed in a way worth knowing. With the stage exactly at the streambed top,
MF6 SFR appears to give a zero-depth reach no conductance. In `sfr-drytop`, reach 7979 (conductance
4.0e5 ft2/d) had a head 60 ft above its streambed top, yet total stream gain fell to 1.439e8 ft3/d.
That is consistent with zero conductance at zero depth; I did not read the MF6 source. Adding
0.001 ft to the stage gives the expected gains.

Recommendation: do not pursue stream representation as a route to convergence. The RIV/DRN
classification and the NWT per-reach table are useful for budget checks after the model converges
some other way.

## Files

- `runs/streams-as-riv-drn-{nwtclass,nwtclass-nowel,iter1,sfr-drytop,sfr-drytop-eps}/`
  (`comparison.json`, `ses.hds`, `ses.lst`, `ses.ims.csv`, `ses_str.*`)
- `streams/sfrlib.py`, `streams/build.py`, `streams/run1.py`, `streams/budget.py`,
  `streams/nearstream.py`, `streams/stream_budgets.json`, `streams/class_*.npz`
- `sfr_nwt/`: NWT rerun copy with per-reach output. The .cbb and .ddn files were deleted.
