# Soil-state twin: handoff for the next session

Living document. Last updated 2026-12-05 evening PST. Read it before touching the soil-state work,
and update it before ending a session. It was written by Claude Code (Opus 5.5) with the user, and
it records AI-assisted work throughout.

## State on 2026-12-05 (start here)

- **PR #363** (`soil-state-enkf` into `main`) has CI green and a Copilot review (three medium
  issues, fixed in b67f370). It is still blocked by the `protect-main` ruleset, which wants one
  approving code-owner review; the user's account may bypass it (`gh pr merge --admin`), but
  that is the user's call. Merging rebuilds the public Pages site. `gh` works for PRs as
  `env -u GH_TOKEN gh ...` (the exported PAT cannot open or merge them; the saved login can).
- **Docs rewrite** on branch `docs-simplify` (worktree `../gwl-docs-simplify`, commit 6896cde,
  pushed, no PR yet): four pages (Overview, Physics, Sensors, Use cases) replace the 15-chapter
  twin site; report.html, the audit page, the pilot demo and the old PDF are removed (history,
  b30dcf2). Renders cleanly. Rebase onto `main` after #363 merges, then open the PR.
- **Solver changes today.** `VanGenuchten(h_e=...)`: the Ippisch, Vogel & Bastian (2006)
  air-entry modification; h_e = 0 is the old model exactly, the storm script defaults to
  -0.02 m. Lateral flow now places only the net exchange per column (the gross placement
  overfilled unsaturated cells where outflow was large), and a column that still fails is
  switched off, logged, dumped to `lateral_fail_col<c>_hour<k>.npz` and counted in
  `summary.json`. Every lateral run made before this used the gross placement, including the
  Green River runs on the dashboard: rescore them.
- **Runs in flight** (started from the 2026-12-05 session; they stop if it ends). NE box
  (`--box -1955000 2945000 -1925000 2985000`, 31 storm reports): `ne_1d_rock1e-07`,
  `ne_lat10_rock1e-07`, `ne_lat30_rock1e-07`, `ne_lat100_rock1e-07`, each with nine strength
  sets (`--strength`, phi 35/38/41 x root cohesion 4/10/20 kPa). Green River profile run for the
  talk: `talk_green_lat30` (`--profile-through -1944250 2961703`). To restart, rerun
  `scripts/run_storm_lateral.py` with those arguments; then
  `scripts/export_storm_dashboard.py <tags>` for the dashboard tables.
- **Air-entry kink fix (76cc496).** The profile run stopped twice at hour 257 in column 26159
  (saturated, ponded, light rain). It was not lateral flow: the Newton overshoot guard sat at
  psi = 0, not at h_e, and missed draining crossings, so the surface cell cycled across the
  air-entry kink. Guard now at h_e in both directions; regression test added.
  `talk_green_lat30` restarted with it. The NE runs started before the fix; restart any that
  fail with `dt_min`.
- **Strength finding.** With the placeholder strength, under 1% of steep cells are below FS 1
  before the storm and 82-96% during it, so "stable before the storm" does not constrain
  strength. Show the nine sets instead of picking one.
- **Talk material** (`scripts/talk/`, outputs in `data/processed/talk/`, gitignored):
  `da_movie.mp4` is done (synthetic twin: water-table RMSE 0.44 m open loop, 0.14 m filter).
  `make_storm_movie.py` needs `talk_green_lat30` and then renders the storm movie.
- **Dashboard** "Soil-state reanalysis: EnKF runs" (private, claude.ai) has a storm section,
  not yet seen rendered.

## Goal

Get the subsurface right, at the space and time scales the hazards need. The test zone is the Mount
Rainier summit to Tacoma debris-flow corridor (EPSG:5070 box −2000000 2900000 −1925000 2985000), and
the test year is 2025, because of the December floods.

The hazards need three things:

| Hazard | Variable | Depth | Scale |
|---|---|---|---|
| Debris-flow initiation | pore pressure and suction | 0.5–3 m | slopes, hourly |
| Liquefaction, lahar runout bed | depth to water, seasonal high, within 1 m | 0–10 m | valley fill |
| Shaking | Vs profile | 0–30 m | everywhere |

The user's decisions on 2026-12-03:

- **Time step.** Hourly is the target; it matters for floods. The daily step is a stopgap.
- **SMAP L4 brightness-temperature assimilation.** Wanted, but only after the subsurface plan below.
- **Forecasts.** Brandon Kerns's ACE2 (raw 1° and the downscaled Stage IV product) for forecasting
  after the nowcast.

## Where things are

- **Branch:** `soil-state-enkf`, pushed to origin through commit 028c3d7 (2026-12-03 21:20 PST).
  Pushes go over SSH and work. `gh` commands (issues, PR comments) still need the token fix
  below. Push again before working from another machine.
- **Methods doc**, for geophysicists, hydrologists and atmospheric scientists:
  `docs/soil_state_reanalysis.md`. Keep it current with every technical change.
- **Twin doc on assimilation:** [`docs/twin/04-assimilation.qmd`](https://github.com/gaia-hazlab/gwl-space-time-smooth/blob/b30dcf2/docs/twin/04-assimilation.qmd) (removed from the site on 2026-12-05; kept at commit b30dcf2). It includes the sections on sensors
  that never coincide and on day alignment.
- **Panel review of trial 3** (five AI reviewers, 2026-12-03): `docs/reviews/2026-12-03-soil-state-panel/`.
  It holds the five reports, the brief, and the inputs used (`inputs/ckpt_dates.txt`,
  `inputs/manifest_trial3.json`).
- **Dashboard:** https://claude.ai/artifact/XUBty3imW3oxMLMu4maqhb (slug
  f6bdf4db-3fa2-4def-b310-2d1b7792dcba). It still shows trial 3, which used the wrong day alignment
  (see below). Before pushing new results to it, run the Auditor over the new text.

## Runs (all in `data/processed/soil_state_enkf/`, gitignored)

| Run | Window | Notes |
|---|---|---|
| `trial3_nosmap`, `trial3_smap` | 2025-09-01 to 2026-01-10 | Day offset 1 (wrong); no parameter spread. Superseded. |
| `cal2025_nosmap_offset1` | 2025-01-01 to 2026-06-30 | Panel fixes in; day offset 1 (wrong). Kept for comparison. |
| `cal2025_nosmap` | 2025-01-01 to 2026-06-30 | **Current.** Offset 0, 16 members, no SMAP, rescaling fitted on 2026-01-01 to 06-30, scores on 2025 only. Checkpoints on the ACE2 start dates. |

Outputs in `cal2025_nosmap/`:

- the filter run: `summary.json`, `scores_heldout.csv`, `site_series.parquet`, `site_members.parquet`,
  `assimilation_diagnostics.parquet`, `state_daily.zarr`, `checkpoints/`;
- `checks.json`, from `scripts/check_day_alignment.py`;
- `landlab_export/`, storm days 8–12 December 2025, from `scripts/export_flood_state.py`;
- `viz/`, the mechanics, from `scripts/run_near_surface_mechanics.py`.

What the current run shows:

- **Day alignment.** The lag test peaks at offset 0 at all three corridor stations.
- **Held-out score.** No measurable effect. Station 942 is out of reach of the assimilated station
  (taper weight 0); Paradise (679) has weight 0.07. Paradise ubRMSE was 0.0237 in the open loop and
  0.0241 with assimilation.
- **Spread at Paradise** is about right (RMSE/spread 0.93).
- **Spread at 942** is off: its observations sit above every member on 55% of days. That is a level
  offset, probably from fitting the rescaling on a different season.
- **Innovation ratio** is 0.31 at the assimilated station: spread plus observation error is larger
  than the misfit.

## Results of 2026-12-04 (details in `docs/soil_state_reanalysis.md`, Section 4)

- **Wells against the starting water table** (`scripts/well_baseline_corridor.py`, output in
  `data/processed/well_baseline_corridor/`). 1,917 corridor wells ≤ 30 m deep (proxy for water-table
  wells): observed median 7.0 m; the terrain-rule start is 2.9 m too shallow in the median, RMSE
  6.65 m, Spearman 0.17. The 2025 filter mean is no better (−2.6 m, ρ 0.28).
- **Baseline map from those wells**: `data/processed/baseline_wt_corridor_90m.zarr`
  (`python -m src.models.baseline_wt_domain --wells data/processed/well_baseline_corridor/sites_shallow_for_baseline.parquet --out data/processed/baseline_wt_corridor_90m.zarr`).
  Block-CV RMSE 5.11 m (a constant: 5.59 m). Not used by the filter: it would raise the cells with
  no outlet (HAND ≤ wt0) from 9.1% to 11.6%. Decision for the user, or wait for MODFLOW.
- **Gauges** (`scripts/score_gauge_budget.py --run .../cal2025_nosmap`, output in
  `cal2025_nosmap/gauge_budget/`; basins in `data/processed/gauge_basins_corridor.gpkg`; discharge
  in `data/processed/usgs_discharge_daily_corridor_2025-01_2026-06.parquet`). 8 gauges scored. The
  model's water-table outflow has no recession (Jul–Sep recession constant 0.99–1.00 against 0.92–0.98
  observed; Aug–Sep flow 2.57 vs 0.32 mm/day at South Prairie, 1.52 vs 0.39 at Newaukum), and
  December flow is about half the observed at every gauge. Annual totals −23% to +34%.
- **#295 thin cells** (`docs/usgs_sepuget_benchmark.md`, Check 3): thin cells (< 1 ft) as
  pass-through cut the last head change from 2.3 to 0.33 ft but no variant converged, and heads moved
  away from the archive (corridor 95th pct 5.0 → 36 ft).
- **#295 MODFLOW-NWT rerun (user approved the download):** built from source into `.local/bin/mfnwt`
  (prebuilt binaries need glibc 2.34; host has 2.28); `scripts/run_sepuget_nwt.sh`. Converges in 23
  iterations, 92 s; reproduces the archived heads (95th pct 0.007 ft, max 1.9 ft). This is now the
  lowland groundwater reference.
- **Gauges from sed2hydro**: `gaia-hazlab/seis-hydro-2-sed` (`config/transect_puyallup.yaml`) has the
  Puyallup gauge set, and 15-minute discharge for December 2025 committed under `notebooks/data/`
  (useful for the hourly step).
- NWIS writes −999999 on days without a valid value; `fetch_usgs_discharge` now masks negatives.

**Model choice discussed with the user (2026-12-04):** keep MODFLOW 6 for the lowland valley fill;
slopes get 1-D Richards columns at hourly or finer steps; ParFlow only as a check (one source basin,
December 2025 storm) of whether vertical columns get slope pore pressure right. The two zones link
one way through measured river discharge at the mountain front (SFR inflow), with no two-way coupling
unless that check fails. Not yet confirmed by the user as a plan.

**User direction later on 2026-12-04:** mudflows will be modelled with LandLab and maybe AvaFrame. Do
not run ParFlow; reimplement its methods so the unsaturated hydrodynamics and hydromechanics are
physically right for landslides, liquefaction and floods. Proposed order (awaiting the user's reply
on AvaFrame's release-area format): (1) 1-D mixed-form Richards solver, van Genuchten–Mualem,
adaptive implicit steps, ponding top boundary, verified against Celia 1990 and Srivastava–Yeh;
(2) suction stress (Lu & Likos) and depth-dependent infinite-slope factor of safety (Lu & Godt);
(3) hourly runs on steep corridor cells for December 2025 with Stage IV; (4) hillslope 2-D/3-D
version verified on the Kollet–Maxwell tilted-V benchmark; (5) LandLab component and AvaFrame
release areas.

## Slope hydromechanics, started 2026-12-04 (details in `docs/slope_hydromechanics.md`)

- `src/models/richards1d.py`: 1-D mixed-form Richards solver, van Genuchten–Mualem or Gardner,
  Newton with Picard fallback, per-column adaptive steps, ponding/runoff and evaporation limits,
  free-drainage/fixed-head/no-flow base. NumPy reference engine and a numba engine (default,
  parallel over columns) that agree to 1e-9 m. 10 tests in `tests/test_richards1d.py`, including
  two exact solutions and Celia 1990.
- `src/models/root_uptake.py` (2026-12-04, from the Cristea & Burges manuscript the user sent):
  ET sinks for the columns. Kristensen & Jensen (LAI, root profile, C1–C3, soil evaporation
  over 0.2 m), Feddes, and MODFLOW EVT/ETS1. `run(..., et=ETModel(...), pet=...)`; both engines;
  8 new test functions (18 cases) in `tests/test_root_uptake.py`. `graded_faces` builds a 2 cm-surface grid.
  `scripts/et_structure_drydown.py` runs the manuscript's four ET structures on its soil
  profile. Five issues in the manuscript (Eq. 2, units, the linear root profile going negative
  inside L_r, a 0.005-wide stress window from β = 5.01, layer depths) are listed in
  `docs/slope_hydromechanics.md` for the user to pass on.
- `src/models/slope_stability.py`: Lu & Likos suction stress, Lu & Godt infinite-slope FS with the
  overburden from the water content; min FS and its depth above the bedrock contact. 5 tests.
- Cost: about 8–10 ms per column-day (3 m, 2 cm cells, hourly rain) on the shared login node.
  December 2025 on the 182,768 corridor cells steeper than 25° is about 12 h per ensemble member.
- First storm run (2026-12-04): `scripts/fetch_stage4_hourly.py` (Stage IV hourly, 30 Nov–15 Dec
  2025 in `data/raw/stage4/`), `src/models/slope_columns.py` (van Genuchten fitted to the twin's
  Saxton–Rawls soils; soil over assumed bedrock; start from the filter), `scripts/run_storm_fs.py`
  (output `data/processed/storm_fs/<tag>/hourly.zarr`). On every 200th steep cell the share
  dropping below FS = 1 is 48%, 22% or 4.5% for bedrock Ksat 1e-7, 1e-6 or 1e-5 m/s: the 1-D answer
  is set by an unmeasured parameter. Next: lateral saturated flow along the soil–bedrock contact
  between columns, verified on a tilted plane, on one source basin first; and a landslide
  inventory for December 2025 to score against.
- Lateral flow (2026-12-04): `src/models/lateral_flow.py` (DHSVM-style Dupuit flow on the
  contact, D8, hourly exchange; tests against the kinematic steady state), driver
  `scripts/run_storm_lateral.py --box ... [--no-lateral]`, comparison
  `scripts/compare_storm_lateral.py`.
- **Landslide inventory** (user pointed to the GAIA dashboard): WA DNR "Recently Reported
  Landslides", the dashboard layer "WA DNR landslides WY2025"; `scripts/fetch_wadnr_landslides.py`.
  1,014 reports in WY2025–26, 840 in December; 45 in the corridor, 31 dated 1–19 Dec 2025, most on
  DNR forest roads in the upper Green River (Howard Hanson). Imagery-based records carry the mapping
  date, not the event date. `scripts/score_storm_inventory.py` gives the AUC of storm-minimum FS at
  report cells against the box, with slope as the baseline to beat.
- Runs in progress at the end of 2026-12-04: `box_{lateral,1d}_rock1e-07` (box NW of Rainier, no
  reports) and `green_{lateral,1d}_rock1e-07` (Green River box -1947000 2955000 -1932000 2970000).
  Box NW result: FS < 1 in 82% (1-D) and 83% (lateral) of steep cells; matrix lateral drainage is
  ~12 mm/day against 94 mm in the wettest day, so lateral flow cannot matter at matrix Ksat.
  Green River box, scored against 14 DNR storm reports: AUC 0.61 (1-D, lateral, leaky bedrock)
  and 0.66 (lateral ×30) against 0.63 for slope alone; intervals overlap, so no demonstrated skill.
  Only lateral ×30 makes hollows wetter than spurs. 94–96% of steep cells below FS 1 except with
  leaky bedrock (10%). Table in docs/slope_hydromechanics.md. Next: a box over the imagery-mapped
  December slides (Sentinel-2 / WGS clearinghouse flights) for a larger test set; strength
  parameters; anisotropy sweep (10, 100).
- Next: ET parameters for conifer forest on the flanks (LAI, root depth, interception), PET
  from the forcing; Lu & Godt worked examples as a test; corridor soil parameters
  (SOLUS texture to van Genuchten) and regolith depth; Stage IV hourly rain for December 2025;
  the hillslope version (tilted-V benchmark); AvaFrame release areas (format still to confirm with
  the user).

## Background jobs started 2026-12-03 evening (all finished by 2026-12-04 morning)

Logs are in a session scratch folder that may not survive:
`/tmp/claude-39101/s/193295294491/scratchpad/logs/`. The outputs are durable. To check whether a job
still runs, use `pgrep -af "[d]ownload_nwis_domain|[f]etch_usgs_discharge|[r]un_near_surface"`. The
bracket stops pgrep from matching its own shell.

| Job | Output when done | Notes |
|---|---|---|
| Corridor wells, field visits 1980 to 2026-06 | `data/processed/nwis_dtw_corridor_1980-01-01_2026-06-30_bbox_fv.parquet` | Done: 18,032 readings at 4,513 wells, 1980 to 2025-08. 5,635 sites in the lat/lon query box, clipped to the exact corridor at the end. Waits 20 s before each request. Resumable: per-request cache in `data/raw/nwis_domain/window_1980-01-01_2026-06-30_bbox_fv/`. Rerun the same command to resume. |
| Corridor wells, 2025 to 2026-06 | `data/processed/nwis_dtw_corridor_2025-01-01_2026-06-30_bbox.parquet` | Done: **one** well, one reading, in the corridor. |
| River discharge, 8 gauges, daily | `data/processed/usgs_discharge_daily_2025-01_2026-06.parquet` | Retries up to 6 times, 5 minutes apart. The first try failed on an SSL timeout. |
| Mechanics on `cal2025_nosmap` | `cal2025_nosmap/viz/` | Done. Class-mean ΔVs30 over 2025: unconsolidated −1.0 to +1.0% (spread 0.9–1.0%), fractured bedrock −1.7 to +0.8% (0.2–0.6%), young volcanic −0.4 to +0.5% (0.3–0.4%). The panel's caveats on the anchor and the spread still apply. |

The commands, for a restart:

```bash
B="-2000000 2900000 -1925000 2985000"
pixi run python -m src.data.download_nwis_domain --window 1980-01-01 2026-06-30 --bbox-5070 $B --field-visits-only --pause 20
pixi run python -m src.data.fetch_usgs_discharge --start 2025-01-01 --end 2026-06-30 --out data/processed/usgs_discharge_daily_2025-01_2026-06.parquet
pixi run python scripts/run_near_surface_mechanics.py data/processed/soil_state_enkf/cal2025_nosmap --every 3
```

## What the panel said, in one paragraph

The root-zone theta run can go ahead, but the water table is not a result. On hill cells the
reservoir drains a fixed 3 mm/day whatever the head, so it adds up rain. Valley-floor cells (HAND ≤
starting depth) have no outlet. One specific yield of 0.30 applies everywhere, more than the rock
porosity. The theta spread collapsed between storms (fixed now with per-member parameters), and
theta observations moved the water table through noise (fixed now: S-only updates). The held-out
score tests almost nothing. The forecast "water-table skill" is a precipitation score. Vs30 class
changes are artifacts of a binned slope proxy that sits on NEHRP boundaries. Details and file:line
evidence are in the reports.

Fixed on 2026-12-03 (commits ff4a526, a002a45):

- per-member field capacity, drainage time and specific yield;
- S-only updates from theta observations;
- the exact-Kalman test;
- one observation-error convention, with the effective σ written per site;
- a rescaling window kept separate from the scored period;
- `max_taper` on held-out scores;
- member values at sites;
- the ACE2 NaN sum;
- day offset 0.

Still open:

- mask or relabel the water table outside unconsolidated deposits on the dashboard (the export
  already masks it);
- the Vs30 anchor: continuous Wald–Allen, or SVM / geology-based, instead of lower-edge bins (this
  changes the shared `src/data/fetch_vs30.py`, so show the user first);
- rewording the forecast and Vs30 claims;
- the SMAP superobbing (about 6 independent footprints, not 87);
- the forecast precipitation pattern: use PRISM normals, not the run-window mean.

Known cost of the fixes: in the synthetic twin, per-member field capacity with S-only theta updates
makes the water-table error worse (0.43 → 0.53 m) while theta improves (0.039 → 0.027).

## Plan

1. **Friday 4 December.**
   - Done: water budget scored against 8 gauges; baseline from corridor field visits built.
   - Still to do: Ecology well reports (lithology logs plus static levels; EIM needs a manual export).
   - Decide the hourly forcing: Stage IV (leaning, because the ACE2 downscaling was trained on it)
     or HRRR.
   - Settle what the mudflow run reads; the stock LandLab `LandslideProbability` does not read
     `water_table__depth`.
2. **MODFLOW, started 2026-12-03 night.** The plan already exists: `docs/reviews/2026-10-18-modflow-groundwater-core/plan.md`,
   epic #274, issues #275–#295 (only #275, the toolchain, is done). Its pilot (Newaukum Creek, Enumclaw
   plateau) lies inside our corridor, as do Orting and the Puyallup valley fill. So MODFLOW goes on the
   lowland part of the corridor first; the Rainier flanks stay bedrock with heads labelled
   unconstrained. First step running: #295, ingest the USGS SE Puget Sound model (SIR 2024-5026),
   check its footprint against the corridor, convert it to MF6 and rerun it. A background agent is doing
   it and commits locally.
   **Result (2026-12-03, commits d368573, d483fea; details in `docs/usgs_sepuget_benchmark.md`):**
   - Download: 0.81 GB, checksums match. The 10.6 GB `output.zip` was not downloaded.
   - Coverage: the model's active area covers 30.8% of the corridor box, including Tacoma, Orting,
     Enumclaw and gauge 12108500. Paradise and the summit are outside.
   - Conversion: FloPy converted it to MF6, steady state only. The transient run uses ICALC = 1
     streams, which the converter refuses.
   - At the archived heads, recharge, drain and GHB terms match the published budget within 0.005%.
     Stream gain is 2.7% of inflow lower, from a verified NWT-vs-MF6 rule difference.
   - The MF6 steady-state solve did NOT converge in 500 outer iterations. Suspected cause, not
     tested: 28% of active cells are under 1 ft thick, and the two codes compute horizontal
     conductance differently.
   Next on #295: get the steady state to converge (Newton with under-relaxation, thin cells as
   pass-through, solver settings), then the transient run. Then #276 framework, #278 SFR, #281 pilot builder, #280 exchange, #282
   transient.
3. **Week of 7 December.**
   - A MODFLOW 6 corridor model (aquifer units from DNR geology, UZF, SFR rivers, recharge from the
     root zone).
   - A 1-D Richards slope column at sub-hourly steps for the debris-flow source areas.
4. **Then.** dv/v assimilation, once each band's depth kernel is set (`data/processed/dvv_summary.json`
   has sensitivity peaks from 45 m to 2.5 km). Wells go in as absolute depth, split into confined
   and unconfined.
5. **After the subsurface plan.** SMAP L4 brightness-temperature assimilation; a root-zone benchmark
   against SMAP L4 (SPL4SMGP).

## Needs the user

- **GitHub token.** Line 8 of `~/.bashrc` exports a PAT that cannot open, comment on or merge PRs.
  With the user's go-ahead, `env -u GH_TOKEN gh ...` uses the saved login for one command.
- **Ecology EIM.** It blocks scripts (HTTP 403), so the well data needs a manual export.
- **USGS API key.** Optional; it makes the well fetches fast.
- **Hourly forcing.** Choose Stage IV or HRRR.
- **Mudflow model.** Say which model it is and which inputs it reads. This decides whether slope
  pore pressure (columns or ParFlow) is on the critical path.
- **HydroFrame PIN** for ParFlow-CONUS2 output over the corridor (MF-20).
- **Baseline water table in the filter**: switch wt0 to the well-based map or not (see above).

## Rules that bit this session

- Never create, read or print `~/.netrc` or other credentials. Never send the user's email to an
  external service.
- Prose goes through the plain-voice skill. AI assistance is disclosed in every record.
- `pkill -f`/`pgrep -f` with an unbracketed pattern matches the calling shell and kills it.
- The USGS OGC API rate-limits anonymous use with 429s, with waits up to half an hour. Use small
  boxes, `--pause`, and the per-request cache.
- `pkill -f` in a command line that also names the script kills that shell too; run the kill alone.
- Check a time-alignment argument with data (`scripts/check_day_alignment.py`) before trusting it.
