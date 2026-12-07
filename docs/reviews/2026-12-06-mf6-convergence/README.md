# MODFLOW 6 convergence trials for the SE Puget Sound model (#295), 2026-12-06

The summary is Check 5 of `docs/usgs_sepuget_benchmark.md`. This folder holds the evidence behind it.

A Claude Code workflow (nine agents, about 2 h 8 min) ran the trials. One agent diagnosed the base run
and wrote the shared harness. Six agents each tried one family of fixes. One agent combined the
compatible results, and an auditor agent rechecked the numbers against the run files.

| File | What it is |
|---|---|
| `diagnosis.json` | Where the base run's iterations stall, the two hot spots, MODFLOW 6.7.0 option notes, and the harness usage |
| `conductance-rule.md` | NPF ALTERNATIVE_CELL_AVERAGING (AMT-HMK, AMT-LMK, LOGARITHMIC) and the non-Newton formulation |
| `confined-where-saturated.md` | ICELLTYPE 0 where NWT is saturated, THICKSTRT, and the unconfined control that converged |
| `thickness-floor.md`, `thickness_floor_builder.py` | Transmissivity-preserving thickness floors of 1, 5 and 10 ft |
| `ims-sweep.md` | IMS settings only; the recommended delta-bar-delta setting comes from here |
| `pseudo-transient.md`, `pseudo-transient-extra.json` | Storage plus growing time steps, then a steady restart |
| `streams-as-riv-drn.md` | SFR replaced by RIV/DRN with NWT's reach classes; the SFR self-loop |
| `combined.md` | Ranked table and the recommendation, with the proposed converter change (since applied) |
| `audit.md` | The auditor's check. Its corrections are applied in Check 5, not in `combined.md`: the 13.6 ft figure in `combined.md` is 9.22 ft on the corridor's saturated cells, "no solver setting will move it closer" is stronger than the evidence, the table is not every run, and the SFR loop and the restart failure belong in the prose |
| `harness.py` | The trial harness. It finds the repo root from its own location. Runs go to `$MF6_TRIAL_ROOT` (default `mf6_trials` in the system temp folder), and `$MF6_EXE` picks the `mf6` binary (default: the pixi environment's, then `mf6` on `PATH`). `thickness_floor_builder.py` imports it from this folder |

The run folders (head files, listings, `comparison.json` per run) stayed in the session scratch folder
and are not kept. Neither are the small batch and analysis scripts the reports name (for example
`combo/run_combo.py`, `ims_sweep/batch.py`, `tf_run.py`): they were one-off drivers around
`harness.py` with session paths written into them. The reports write that folder as `<trial root>/`,
the same place `$MF6_TRIAL_ROOT` points the harness to. Each report gives the settings needed to
rerun a trial with `harness.py`.

Produced with AI assistance (Claude Code). The reports are the agents' own text.
