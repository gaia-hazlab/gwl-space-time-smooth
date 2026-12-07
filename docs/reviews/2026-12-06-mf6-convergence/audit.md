# Audit: MF6 convergence trials for issue #295

Audit run with AI assistance (Claude Code). I only read files and ran small Python checks. I did not run mf6 and changed nothing in the repo or in the trial folders. My scripts are in `/tmp/claude-39101/s/088714042374/scratchpad/audit/` (`recompute.py`, `combo.py`, `flag.py`).

## Confirmed numbers

**Convergence and budget.** I parsed `ses.ims.csv`, `ses.lst` and `mfsim.lst` for all 14 runs that `combined.md` calls converged. Each one:
- has OUTER_DVCLOSE 0.01 in its `ses.ims`
- has "Normal termination of simulation" in `mfsim.lst`
- has no "did not converge" or failure line
- has a last |dvmax| under 0.01 ft
- has a percent discrepancy printed as 0.00 or -0.00

Outer-iteration counts and the first iteration at or below 0.01, 0.1 and 5 ft all match the table:

| run | its | last dvmax (ft) | first ≤0.1 | first ≤5 |
|---|---|---|---|---|
| ims-sweep-dbd-k5e3 (recommended) | 300 | 0.00982 | 261 | 1 |
| combo-d5-nwtstart | 308 | 0.00391 | 284 | 248 |
| ims-sweep-dbd-k3e3 | 348 | 0.00876 | 303 | 1 |
| confined-…-ctrl-nocfn-dbdk1e-2 | 289 | 0.00773 | 279 | 1 |
| pseudo-transient-ss-restart-base | 326 | 0.00985 | 259 | 180 |
| pseudo-transient-ss-restart-base-from-s0.001 | 338 | 0.00968 | 266 | 86 |
| combo-amthmk-d5 / log / amtlmk | 261 / 298 / 358 | -0.0086 / -0.0033 / 0.0069 | | |
| combo-rivdrn-d5 / amthmk-rivdrn-d5 | 294 / 323 | 0.0087 / 0.0091 | | |
| thickness-floor-1ft-k1e-3 / 5ft-k1e-3 | 463 / 350 | 0.0042 / -0.0097 | | |
| confined-…-m5-dbdk1e-2 | 216 | 0.0094 | | |

- For the recommended run, IN - OUT is -21 ft³/d out of 2.03e8, so the discrepancy really does round to 0.00%.
- Its wall time is 12 min 45.5 s, which matches the reported 766 s.
- The non-converged base-equivalent run ends at 2.3167 ft with a 1.83% discrepancy, as reported.
- The recommended run's last 20 iterations still reach 0.096 ft. It passes 0.01 ft only at its final iteration.

**Corridor head statistics.** I recomputed these from the `.hds` files with `compare_heads` from `scripts/convert_sepuget_to_mf6.py`, using geometry loaded from the base MF6 DIS and the NWT rerun as reference. All match the reports to the stated precision (n = 671,879):

| run | median abs | p95 | max | within 1 ft |
|---|---|---|---|---|
| ims-sweep-dbd-k5e3 | 0.6171 | 9.4463 | 285.82 | 0.5955 |
| ims-sweep-dbd-k3e3 | 0.6171 | 9.4463 | 285.82 | 0.5955 |
| combo-d5-nwtstart | 0.6171 | 9.4463 | 285.82 | 0.5955 |
| pt-ss-restart-base-from-s0.001 | 0.6171 | 9.4464 | 285.82 | 0.5955 |
| ims-sweep-nam-nour (= base) | 0.2025 | 4.9775 | 262.03 | 0.7878 |
| combo-amthmk-d5 | 0.3160 | 6.0496 | 285.92 | 0.7331 |

**The 999.0 masking is justified.** 52 active cells hold 999.0 in the NWT rerun file and 1e30 in the archived `SES_ss_last.hds`. Without the mask the maximum difference is 992.2 ft (base: 992.3 ft). That confirms the report's statement that the 992 ft figure in Check 4 is a flag artifact.

**Pairwise agreement with the recommended run**, all active cells:

| run | median | p95 | p99 | max |
|---|---|---|---|---|
| nwtstart | 3.7e-6 | 0.00056 | 0.0034 | 1.56 |
| k3e3 | 8.5e-6 | 0.00079 | 0.012 | 0.164 |
| ctrl k1e-2 | 5.3e-6 | 0.00011 | 0.00099 | 0.129 |
| pt-restart-base | 7.6e-7 | 0.00016 | 0.00099 | 0.13 |

The reported nwtstart figures (median 4e-6, p95 0.0006, p99 0.0034, max 1.56) are confirmed.

**Hot spots and cell counts**, 1-based indices:
- Faithful run, L5 R203 C403: 1261.7 ft against NWT 1142.1 ft and cell bottom 1261.0 ft. AMT-HMK puts it at 1143.0 ft.
- L5 R230 C297: 716.0 ft against NWT 1001.8 ft, a difference of -285.8 ft.
- L13 R268 C319: AMT-HMK is 141.2 ft below NWT; the faithful run is 1.5 ft below.
- Cells more than 20 ft off NWT: 13,381 in the faithful run (12.7% below NWT) and 15,571 with AMT-HMK (97.8% below NWT, 80.3% under 1 ft thick).

**Net stream exchange**, in 1e8 ft³/d, recomputed from the listings:
- RIV/DRN: -1.0453
- SFR faithful: -1.0459
- AMT-HMK + SFR: -1.0624
- AMT-HMK + RIV/DRN: -1.0617

All four match the reports.

**Inputs of the same-equations runs.** I diffed every same-equations input file against `data/processed/usgs_sepuget_mf6/ss`. The only differences are:
- the IMS settings
- the IC, in the restart and NWT-start runs
- the removed output lines (SFR BUDGET FILEOUT; OC BUDGET/SAVE BUDGET)

DIS, NPF, NAM and the boundary packages are identical. The combo-amthmk, log and amtlmk runs differ from base only by the single NPF line `ALTERNATIVE_CELL_AVERAGING`.

## Discrepancies

1. **combined.md, "every model change tried so far … matched NWT worse".** The table does not support this on p95. Against the faithful run's 9.45 ft:
   - `thickness-floor-1ft-k1e-3` has p95 9.31 ft. It is worse on median (0.644 ft) and within 1 ft (58.7%).
   - `confined-where-saturated-m5-dbdk1e-2` has p95 9.41 ft and median 0.616 ft.
   - `combo-amthmk-rivdrn-d5`, also a model change, has p95 6.07 ft.

   The accurate statement is that these model changes give mixed or marginal differences, not uniformly worse matches.
2. **combined.md, "AMT-HMK and the faithful field differ by p95 13.6 ft".** The mask is not stated. On the headline mask (corridor saturated cells) I get p95 9.22 ft, and 8.92 ft on all saturated cells. About 14 ft appears only over all active cells, including cells NWT has below their bottom.
3. **combined.md, combo-amthmk-hcs-d5 "limit-cycles at 18-63 ft (26 sign flips in the last 50)".** The flip count is confirmed (26). The |dvmax| range over the last 50 iterations is 20.5-58.5 ft. 18-63 ft must come from a different window, and the report does not say which.
4. **"Ranked table of every run".** Fifteen run folders are not in the table:
   - pseudo-transient-ats-s0.01-dbd, -ats-s0.001-dbd, -ats-conf-base, -geo-conf-dbd, -geo-s0.01-dbd and -diag-sfrconv
   - base_om400, base_om5
   - diag_ptcout_om150, diag_restart500_om30, diag_restart500_noptc_om30
   - test_amthmk_om3, test_regen_om3, thickness-floor-test5_om3
   - ims-sweep-dbd-k5e3's siblings are all present.

   The transient legs are in `pseudo-transient.md`. The rest are diagnostics or harness tests. None changes the conclusion, but "every run" is not literally true.
5. **"no solver setting will move it closer to NWT".** This is stronger than the evidence. Six routes, including one started from the NWT heads, agree to p99 ≤ 0.012 ft. That is consistent with a unique MF6 solution but does not prove it. The paragraph's own hedge, "consistent with a single MF6 steady solution", is the right strength. Also, two "converged" runs still differ by up to 1.56 ft in a few cells.
6. **Small labelling point.** `ims-sweep-nam-nour` is called "= base" while it drops NEWTON UNDER_RELAXATION from the name file. The family report shows its `ses.ims.csv` is byte-identical to the base run's, and I confirmed that, so the numbers are right. The two configurations are not the same, though; the outputs are.

## Fidelity flags

- The recommended change (IMS DBD 0.9/5e-3/0.5/1e-3) is correctly classed as same-equations. Its inputs are identical to base apart from IMS and output options.
- AMT-HMK, LOGARITHMIC and AMT-LMK are correctly classed as different discretizations and are offered only as a non-faithful opt-in.
- RIV/DRN, confinement, thickness floors and THICKSTRT are all labelled model-change in both `comparison.json` and the table.
- No run that converges by changing the model is presented as a faithful conversion.
- Minor: table rows 19-24 label the transient spin-up legs (STO added) "same-equations". Only the steady restarts that follow them solve the base equations. The legs are a continuation path, and "solver path (transient leg)" would be more exact. None of them is claimed to converge.
- Newton-off runs are labelled different-discretization. That is defensible, since Newton off is a different formulation and has no rewetting.

## Negative results missing from combined.md

- **The SFR self-loop.** Segment 471 drains into itself (OUTSEG = 471), so reaches 5752-5759 form a closed loop. Every listing carries the MF6 warning "cannot calculate a Directed Asyclic Graph … circular dependency" (MF6's own spelling). `pseudo-transient.md` found that the SFR inflow check at reach 5752 blocked convergence of every transient time step. combined.md only says `--sim tr` "has not been run". It should add that the transient path has a known SFR blocker and that the loop may be a conversion defect.
- **Re-entry failure.** The unchanged model, restarted from converged heads with fresh DBD weights (k1e-2/g0.2), took a 2,009 ft first step and never got below 49 ft in 500 iterations. This is in the table (row 14) but not in the prose. It matters for restarts and for the transient model.
- **Zero conductance at stage = streambed top.** With the stage exactly at the streambed top, SFR SIMPLE appears to give a zero-depth reach no conductance (`streams-as-riv-drn.md`). It is omitted. It matters only if dry reaches are ever re-staged.
- **The 5 ft check does not discriminate.** combined.md does not say that every run with an IMS CSV passes 5 ft at outer iteration 1; `combo-d5-nwtstart` passes at 248. The family reports say it.

## Verdict

The recommendation stands. The recommended run (`ims-sweep-dbd-k5e3`) terminated normally and converged to 0.01 ft at outer iteration 300 (last dvmax 0.00982 ft) with a 0.00% budget discrepancy. It changes only IMS under-relaxation, and its inputs are otherwise identical to the base, so it solves the same discrete equations. Its corridor statistics recompute exactly: median 0.617 ft, p95 9.45 ft, max 285.8 ft, 59.6% within 1 ft. Five other same-equations routes reach the same field. That supports the report's main finding: the converged faithful MF6 answer is further from NWT than the unconverged base, and the remaining gap comes from the conductance rule, not the solver.

Two caveats should be added before the report goes out:
- Convergence is marginal. The run passes 0.01 ft only at its last iteration, and kappa 1e-2 with gamma 0.5 limit-cycles, so the working window of settings is narrow.
- The transient path is untested and has a known SFR self-loop blocker.

The report also needs these text corrections:
- Soften "every model change matched worse" and "no solver setting will move it closer".
- State the mask for the 13.6 ft figure (9.22 ft on the headline mask).
- Fix the HCS range or name its window.
- Drop "every run" from the table title.
- Add the SFR loop and re-entry failure to the prose.
