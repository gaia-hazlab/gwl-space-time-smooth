# Soil-state twin: handoff for the next session

Living document. Last updated 2026-12-07 late evening PST, by the unattended overnight hand-off
session. Read it before touching the soil-state work, and update it before ending a session. It was
written by Claude Code (Opus 5.5) with the user, and it records AI-assisted work throughout.

## State on 2026-12-08, morning (start here)

Four unattended Claude Code sessions (Opus 5.5; some subagents on Fable 5.2) worked on cascadia from
14:14 PST on 2026-12-07, each on its own branch and worktree under
`/var/tmp/gwl-overnight-2026-12-07/wt/<T>`. All four finished on their own: C at 17:09, D at 17:01,
A at 18:07 and B at 22:07. A fifth session (task Z, which wrote this section) then checked their
claims, reran their tests and tried the merges. The tasks' five PRs (#373–#377) are open and
nothing is merged; this section came in #378. Each task's report is `/var/tmp/gwl-overnight-2026-12-07/logs/<T>/REPORT.md`; its outputs are under
`/data/wsd01/gwl_overnight_2026-12-07/<T>/` (`$OUT_<T>` below). The one-screen summary is
`/var/tmp/gwl-overnight-2026-12-07/MORNING.md`.

### Results

**A, #376: start the filter from the well map, and a linear drainage law.** Both stay behind
flags (`--wt0-zarr`, `--drainage linear`) and the defaults are unchanged. The old law reproduces
29ab772 bit for bit in a debugger probe; the test that guards it allows about 1e-7 relative. The
2 × 2 ablation on `cal2025_nosmap`, scored on 719 held-out corridor wells (10 km blocks, calendar
2025, `$OUT_A/ablation/ablation.json`):

- RMSE (i) current 6.59 m, (ii) well map 5.79, (iii) linear law 6.62, (iv) both 5.64. (iv) − (i)
  is −0.95 m [−1.19, −0.69], almost all of it level: the centred RMSE changes by +0.02 m
  [−0.15, +0.12]. The gain is the map's: (ii) − (i) is −0.80 m [−1.06, −0.53].
- Leave-one-block-out over 42 blocks (1,914 wells): the map (5.55 m) cannot be told from a constant
  depth (median constant 5.62 m, mean constant 5.50 m). The map's own random forest scores 5.17 m;
  its blend with the TOPMODEL prior costs 0.37 m [0.11, 0.60].
- Bias by well depth in (iv): +1.25 m at wells up to 10 m deep (70 wells), −0.05 m at 10–20 m
  (265), −4.16 m at 20–30 m (384).
- Gauges, open loop: the linear law raises December flow from 0.495–0.585 of observed to
  0.64–0.77 at six gauges, but August–September flow collapses (South Prairie 0.063 mm/day against
  0.32 observed) and daily correlation falls at 8 of 8 gauges. At the two rain-fed gauges model
  recharge is zero from June to September.
- The old law mines the table: in 2025 basin baseflow exceeds basin recharge by 107.5–345.4 mm at
  7 of 8 gauges, about 1.1 m of head a year at South Prairie.
- Neither change passed the rule for a new default: (iv) loses on late-summer flow and daily
  correlation, (ii) on December flow.
- τ = 28.7 d (member log-SD 0.29), from rain-screened recessions of two rain-fed gauges,
  January–June 2026.

**B, #377 and #373: the corridor groundwater model in MODFLOW 6.**

- Step 1: segment 471 now drains to 472, so the stream graph has no cycle. In the three-month
  transient smoke test NWT converged every month; MODFLOW 6 did not converge in month 1 (largest
  head change 104.8 ft after 500 outer iterations).
- Step 2, the native corridor model (base5, `$OUT_B/corridor/base.json`): 550,526 active cells,
  thin cells merged at 1 ft, GHBs at the cut. It converges in 366 outer iterations with a 0.00%
  budget error. Seven other configurations did not converge. Against the 3,719 table 1.7 wells it
  fits worse than the archive model rerun in NWT: RMSE 45.4 ft against 39.4.
- Step 3, Levenberg–Marquardt recalibration of 11 log multipliers on 2,808 calibration wells,
  scored on 911 validation wells (`$OUT_B/calib.json`). It stopped at iteration 4 by the
  validation rule (calibration RMSE 42.556 → 40.720 ft, validation 42.455 → 42.647 ft) and kept
  iteration 3, run 43. All table wells: 45.4 → 42.5 ft (NWT 39.4). Unit B 57.2 → 49.9 (NWT 38.6),
  bedrock 113.7 → 100.1 (NWT 80.9); AL2 got worse, 10.0 → 11.6. At the 834 water-table wells the
  RMSE is 39.5 ft (12.0 m) and 46.5 ft (14.2 m) at the 150 validation ones, against the hydrogeology
  reviewer's estimate of about 1 m needed. At the 44 NWIS wells run 43 and NWT cannot be
  told apart (−2.7 ft, 95% −9.2 to +3.5).
- Step 4 (#373, part of #289): an ensemble runner and storage ledger over the MODFLOW 6 API, 10 toy
  tests. The land-surface half (#280), the reconciled update (#304), UZF (#303) and the rest of #289
  are not done.

**C, #375: the dv/v observation operator, the filter hook and a synthetic OSSE.** codameter is
pinned to 0.4.0 (the sign fix). The operator runs state → effective stress → δln Vs(z) to 30 m →
band dv/v through Rayleigh phase kernels at 1–2, 2–4 and 4–8 Hz. With the water table at 5 m it
gives −0.058 / −0.117 / −0.298 % per metre of water-table rise in unconsolidated sediment and
−0.007 / −0.015 / −0.034 % in fractured bedrock.

- **The pre-registered OSSE claim fails.** At the 60 qualifying points wells + dv/v (E3) is worse
  than wells alone (E2): mean CRPS 0.872 against 0.620 m, a relative reduction of −40.7% (point
  bootstrap [−58.1%, −24.1%]; the station-cluster interval, 6 clusters, is [−90.1%, +24.2%]). Over
  all 1,503 withheld points E3 is 4.0% worse. Everything here is synthetic; no real station dv/v
  was used, and Manuela Köpfli's dv/v was neither read nor used.
- All five reviewers named the same main problem: the data are dv/v relative to a September stack,
  the filter predicted dv/v relative to the operator's fixed reference state. C's reading, which
  the exploratory runs are consistent with but do not prove, is that this mismatch accounts for
  nearly all of the level damage. With the prediction
  referenced to each member's own September window (E3r, exploratory, one change from E3) it
  scores the same as wells alone on the level (+0.1% [−3.6%, +3.5%]) and 13.2% better on the
  change since September (point bootstrap [2.1%, 22.8%]; station-cluster bootstrap
  [−6.5%, +46.1%]). Its innovation statistics are off (4–8 Hz NIV 2.72, lag-1 autocorrelation
  0.47), so E3r is not finished.
- Letting Vp and density change at the water table, as `column_properties` says, reverses the sign
  of the 4–8 Hz response in rock at 5–10 m and in sediment at 10 m (`$OUT_C/vp_check/vp_check.csv`).
  The operator is still Vs-only. This is the largest known error in it.

**D, #374: hourly step.** The filter's step is now a parameter (24 h or 1 h). The daily path
reproduces `cal2025_nosmap` bit for bit over 1–15 January 2025 (0 of 1,920 member values differ;
needs `PROJ_NETWORK=ON`).
December 2025 runs with Stage IV hourly precipitation:

- Going from a 24 h to a 1 h step makes station θ wetter by +0.0033 to +0.0072 and the water
  table 0.6–1.8 cm deeper at the probes and the well (at most 7.8 cm). Switching PRISM to Stage IV
  moves the water table by up to 44 cm.
- Basin runoff falls 16% (5.36 → 4.52 mm, eight-basin mean); with a second noise seed it falls
  10%. Same sign at every site with both seeds.
- The scheme is first order. After one storm day the 24 h step is 13.32 mm of root-zone storage
  away from the 15 min result, the 1 h step 0.46 mm.
- Negative: saturation-excess runoff is not step-consistent (a 60 mm storm day on a 5 mm deficit
  gives 55.0 mm of runoff at a 24 h step and 0 at 1 h). The cosine day fits SNOTEL hourly
  temperature worse than the flat daily mean.
- At held-out station 942, reading the model at 20 UTC instead of 12 UTC raises r by 0.068; the
  daily run interpolated to 20 UTC gains 0.057 of that, so the gain is in the sampling hour, not
  the step.
  On discharge, a 2-day linear reservoir of the same rain beats the hourly model's best lagged
  correlation at four of eight gauges.
- Cost: an hourly month takes 1,026–1,244 s free at 6 threads. The report's 45–55 s for a daily
  month was measured with up to 16 threads; daily months at 6 threads took 56.5–84.9 s free.

### What the hand-off session checked

**Tests**, rerun at each PR head (B's in its worktree, leaving out the untracked copy of the #373
test file; logs in `$OUT_Z/tests/`, `$OUT_Z` =
`/data/wsd01/gwl_overnight_2026-12-07/Z`). For A, B (#377), C and D the count equals the one
the task reported; for #373 see the last point under "Claims".

| Tree | Result |
|---|---|
| #376 (A), worktree A | 560 passed, 1 skipped, 2 xfailed |
| #377 (B), worktree B | 553 passed, 1 skipped, 2 xfailed |
| #373 (B), exported branch | 539 passed, 1 skipped, 2 xfailed |
| #375 (C), C's own pixi environment (codameter 0.4.0) | 557 passed, 1 skipped, 2 xfailed |
| #374 (D), worktree D | 552 passed, 1 skipped, 2 xfailed |
| #373 + #377 + #375 + #376 merged | 622 passed, 1 skipped, 2 xfailed |
| #373 + #377 + #375 + #374 merged | 614 passed, 1 skipped, 2 xfailed |
| all five merged, with the trial resolution below | 645 passed, 1 skipped, 2 xfailed |
| main (29ab772), for reference | 529 passed, 1 skipped, 2 xfailed |

The merged trees ran in C's environment, since #375 changes the lock. Each merged count is main's
529 plus the tests each branch adds (A 31, B 24 and 10, C 28, D 23), so no test was lost in a
merge. The skip and the two xfails are the ones already on main.

**Claims.** Four agents, one per task, checked each report against its output files, branch and
PR: about 160 statements for B, 145 for A (with the doc), 130 for C and 70 for D. The numbers
match their files, with these exceptions:

- **D, run time.** "6 threads" is true of the hourly runs only. The daily runs that gave 45–55 s
  (`runs/daily-prism`, `runs/daily-stage4`) left `SOIL_STATE_THREADS` unset, so the code default
  min(16, os.cpu_count()) gave 16 member threads on cascadia (OMP 12). Daily months at 6 threads
  took 56.5 s (`runs_seed1/daily-stage4`) and 84.9 s (`runs/daily-prism-continue`) free. The doc
  (`docs/hourly_step.md`) repeats this, so its "about 20 times" cost ratio mixes thread counts. The
  doc also gives the PRISM → Stage IV innovation shift with the wrong sign (−0.0019;
  `compare/innovations_paired.csv` gives PRISM minus Stage IV, so it is +0.0019).
- **D and A, the `run()` conflict.** D's report says A's agent confirmed A does not touch D's step
  code. That holds for `src/models/soil_state_enkf.py`, not for `run()` in
  `scripts/run_soil_state_enkf.py`, where the two conflict (below). Neither D's report nor #374
  mentions it.
- **A.** "Pinned bit for bit to 29ab772": a debugger probe shows bit-identical output, but the test
  itself allows about 1e-7 relative. "Recharge is zero from June to September" holds at the two
  rain-fed gauges only (the doc says so; the report drops it). "29 drawn above ground at the start"
  exists only in the agent's transcript, not in a saved file.
- **B.** The 286 ft "corridor maximum with the HNOFLO cells masked" is the converged MODFLOW 6 run's
  value (`mf6/ss_comparison.json`), not that of the run Check 4 describes; the report already calls
  it unverified. "231,051 cells merged" is the regional total; in the corridor it is 208,132.
- **C.** "`reference_state` keeps main's behaviour bit for bit" does not apply, since main has no
  dv/v. What is tested is that the filter with dv/v off reproduces main bit for bit. The
  pre-registration commit (fcd606d, 14:35) predates every OSSE output, and each exploratory run was
  logged before it ran. Two caveats: a scratch script counted qualifying points for candidate X and
  Y values a minute before fcd606d (geometry only, no outcome), and 10-day smoke runs of E3r and
  E3c, with no scoring days, finished two minutes before their log commit.
- **Provisional labels.** B, C and D each say their provisional defaults are labelled where they
  sit. A's are (`src/models/water_budget.py`, `docs/soil_state_reanalysis.md`). Missing in B:
  segment 471 → 472, the HNOFLO cells, the fixed flux on 21 faces, the NWIS window and 100 ft rule,
  finite-difference steps and warm starts, the Kv rule, the validation blocks, the unweighted
  objective, the stopping rule. Missing in C: the Vs-only operator, RTPS on g and o, n_s in rock
  (labelled only in the PR body). Missing in D: the PROJ network choice (nowhere) and the rescaling
  reuse (in code, not in the doc).
- **Evidence kept only in transcripts:** D's full-suite count has no log file, and neither has the
  "558 passed" in #373's body, which was run in B's worktree with the corridor work present. The
  reruns above cover both: the #373 branch alone gives 539.
- **Smaller slips:** B's Kv ×3 runs went to
  277 and 75 iterations, not 260 and 64; B's NWT budget errors −0.26 / −0.01 / −0.00% are per-step
  rates (cumulative −0.26 / −0.17 / −0.12%); D's "80–99%" joins the mean ratio (84–99%) and the
  largest-value ratio (80–96%); D's "about 40 minutes per month per pass" is 17–24 min per pass
  (39–45 min for both passes); D's runs hold `site_steps.parquet`, not `site_series.parquet`; A's
  doc gives "median 0.014 m" for the 130 wells, which the checker could not reproduce (0.0115 m).

### Merge order

`git merge-tree` on every pair and on all five together: the only conflict is between #376 (A)
and #374 (D), in `scripts/run_soil_state_enkf.py`: four hunks, the imports and three in `run()`.
Both rewrote its
signature, how it builds the budget constants and what it returns (A adds `wt_cfg`, the
well-window scoring and a fourth return value; D adds the clock, `init_state` and the noise
options). D's `scripts/check_step_repro.py`, `scripts/run_hourly_step.py` and
`tests/test_hourly_step.py` unpack three return values, so they break after the merge even where
git does not flag them. `src/models/soil_state_enkf.py` (A, C, D), `scripts/soil_state_inputs.py`
and `docs/soil_state_reanalysis.md` (A, D) merge without conflict but are touched by more than one
branch.

Suggested order:

1. **#373** (B, ensemble runner): two new files, touches nothing else.
2. **#377** (B, corridor model): MODFLOW files and docs only.
3. **#375** (C, dv/v): changes `pixi.toml` and `pixi.lock` (codameter 0.4.0). Merging it early
   means A and D are tested once in the final environment.
4. **#376** (A, water table): behind flags, defaults unchanged.
5. **#374** (D, hourly step) last, after the conflict with #376 is resolved on D's branch (merge
   `main` into it; no force-push). D's report already asks for the hourly runs and the
   convergence study to be redone with A's drainage law once both are in.

A trial resolution exists as a patch, committed nowhere:
`$OUT_Z/trees/ad_resolution.patch` (267 lines, five files). It keeps D's clock and signature, adds
A's `wt_cfg` and well windows, builds the constants with
`make_constants(inp, wt_cfg, dt_days=clock.dt_days)`, keeps A's four return values and updates
D's three callers. It also makes `scripts/run_hourly_step.py` and `scripts/step_convergence.py`
load the reference run's wt0 map and stop on a linear-law reference; without that, an hourly
restart from a #376 run would silently use the old law and the manifest's wt0. On the tree with
all five branches and this patch the full suite gives 645 passed, 1 skipped, 2 xfailed. Under an
hourly clock A's well windows average over hourly steps and close at 00:00 UTC on their end date.

C's dv/v hook expects to be called once per day (history buffer, offset random walk). Nothing in
the hourly driver calls it yet; whoever joins dv/v to hourly steps has to call it at day ends only.

### What failed or was not done

- **dv/v OSSE:** the pre-registered claim failed (above). Not done: real station dv/v (on purpose),
  Vp and density in the operator, multi-seed reruns (the OSSE is one realisation), a nature run
  built differently from the filter.
- **MODFLOW 6:** the transient model does not converge in month 1; smaller steps, adaptive
  stepping and other relaxation were not tried. The recalibrated corridor model is still worse
  than the archive model (42.5 against 39.4 ft). Restarting base5 from its heads +1 ft did not
  converge, so whether base5 is the only solution is not known. No water-table, pore-pressure or Vs
  product came out of the groundwater model.
- **Water table:** no slow store, no τ sweep, no year other than 2025; the late-summer deficit is
  unexplained. Well assimilation under the linear law is refused by the runner (h_eq is not in the
  state). `run_ace2_forecast.py` cannot restart linear-law runs.
- **Hourly step:** not rerun with A's drainage law; no time-averaged observation operator;
  rescaling not refitted; a 1–4 h lag of model soil moisture behind the stations is unexplained.

### Needs the user

Merged from the four reports. Items marked † are defaults the task's report calls provisional.
Not all of them carry the label in the code or doc yet (see the checks above).

*Merging*

- Merge the five PRs (order above) and resolve the #376/#374 conflict. The tasks merged nothing.

*Water table and drainage (#376)*

- † Drainage base anchored to each member's long-term level rather than to HAND. With the gauge τ a
  HAND base would drain the median hill cell at 0.55 m/day.
- † τ from two rain-fed gauges, January–June 2026. Observed 2025 recessions were looked at first,
  so 2025 counts as a development year.
- † S_y = 0.30 and R_ref = 3 mm/day kept from the old law; not recalibrated.
- Should the well map under the old law, (ii), become the default? It improves the wells but fails
  the rule on December flow (+0.022 [+0.004, +0.047]); the hydrogeology review wants flooded cells
  counted first.
- The well-map builder (yours): its blend with the TOPMODEL prior costs 0.37 m at held-out wells.
- Should the 20–30 m wells (bias −4.16 m) score the water table at all without screen depths?
- Next piece of work: the slow store the hydrogeology review proposes, fitted outside 2025?
- Well assimilation under the linear law needs a spatial prior for the offset (now one number per
  member) and h_eq in the state. `run_ace2_forecast.py` cannot restart linear-law runs either: the
  checkpoints lack h_eq and τ.
- Pre-existing, found by A: the old law loses about 1.1 m of head a year at South Prairie and
  `_clip` drops capped water without counting it; `run_ace2_forecast.py` rebuilds the filter with
  `seed + 1000`, so the forecast's parameter fields differ from the nowcast's; the 9.1%/11.6%
  no-outlet shares quoted on 2026-12-04 do not match a recount (12.8%/17.2%).

*Hourly step (#374)*

- † PROJ network grids: pin the NAD83 → WGS84 transformation in `soil_state_inputs` (changes
  PRISM-forced runs by about 1e-5 relative) or keep relying on `PROJ_NETWORK=ON`.
- † Observation hour 20 UTC. Alternatives: 12 UTC, or a time-averaged operator; D's held-out results
  suggest the operator may matter more than the step.
- † Forcing noise drawn once per PRISM day and held for 24 steps (alternative `--noise-step
  hourly`).
- † `--subdaily` defaults to `stage4` (Stage IV hours, daily-mean temperature, flat PET).
- † Rescaling reused from the daily run. A refit needs an hourly run outside the scored window
  (17–24 min per month per pass, 39–45 min with both passes).
- Saturation-excess runoff is not step-consistent. Replacing it is a model decision, best made after
  #376.
- HRRR or RTMA hourly temperature: neither is on disk; the download was not started.
- After #376 and #374 are both in: rerun the hourly runs and the convergence study.

*dv/v (#375)*

- Re-register the OSSE on the water-table change since September, since relative dv/v cannot
  inform the absolute level? And make `DvvConfig.reference="member_window"` the default? (†
  The default stays `"reference_state"`, the setting of the pre-registered runs.)
- † The operator is Vs-only. Add Vp and density? Is the Gassmann–Brie Vp jump at the water table in
  `column_properties` the right size?
- † X = 10 km, Y = 3 km, Z = 10%, every `DvvConfig` default, n_s in rock, the 30 m cut-off, the deep
  profile, the dv/v error model (white R, no thermal term) and RTPS on g and o. Is the 5–30 m
  column hydraulically connected to the water table the filter estimates?
- RTPS round-off in main's filter (far cells change by 6.7e-16 m after an analysis): keep, or fix
  and change main's results.
- `scripts/splice_lock.py --replace NAME` is a new option; report the #247 kernel defects upstream
  to codameter?
- The OSSE starts from the TOPMODEL water table because the inputs manifest does not stage the
  well-based baseline.
- Station metadata before any real data: UW.LON and UW.LO2 share coordinates; PB.B941 is a
  borehole sensor; LONR starts 2025-10-02 and CRYS, GRWR, PALI, SUNT on 8–11 September 2025; 15
  stations sit above 1500 m.
- What the AGU dv/v slide (Thursday 2026-12-10) says about this negative synthetic result.

*Groundwater model (#377, #373)*

- † Model construction: segment 471 → 472; 1 ft merge threshold; confined stacks with horizontal K
  weighted by the regional saturated thickness (the brief said thickness-weighted; 5,071 thick
  convertible hosts carry a merged K more than 10 times their own); 60 placeholder-only columns
  removed (0.08% of recharge); the 53 HNOFLO cells inactive; NWT heads at the cut; a fixed flux on
  21 cut faces; NWIS scoring choices (NGVD 29 + 3.5 ft, 2005–15, sites within 100 ft of a table 1.7
  well dropped).
- † Calibration setup: parameter groups and bounds, finite-difference steps, warm starts, the
  Kv of layers 6, 8 and 10 joining by a rule fixed beforehand, 32-cell validation blocks.
- † The objective is unweighted: bedrock wells carry 26–30% of the calibration sum of squares,
  layers 2–4 0.3%. A unit-balanced or water-table-weighted objective may give other multipliers.
- † The stopping rule as briefed (any validation rise stops) ended the fit on a 0.19 ft rise, inside
  the 42.41–42.59 ft spread of neighbouring runs. Keep run 43, adopt run 57 (42.076 / 42.395 ft,
  lower on both), or continue from run 57? The last two make the validation wells a selection set.
- MODFLOW 6 transient: try smaller steps, adaptive stepping or other relaxation?
- Check 4's 992 ft maximum in `docs/usgs_sepuget_benchmark.md` is likely the HNOFLO (999 ft)
  artefact; not verified against the Check 4 script. The 286 ft B quotes for the masked maximum
  belongs to another run (see the checks above).
- #289's acceptance bullet 2 cannot hold as worded; #373 proposes a rewording.
- Step 4 went on a second branch, `overnight/b-mf6-ensemble`, which the brief did not name.

*Clean-up, after merging*

- Remove the block marked "overnight run 2026-12-07" from `.git/info/exclude`, then
  `git worktree remove` the five worktrees under `/var/tmp/gwl-overnight-2026-12-07/wt/`. B's
  worktree holds untracked copies of the two #373 files.
- Deletable: `/tmp/gwl-C-scratch/` (7.8 MB); D's superseded outputs (`runs_seed1_redrawn_params`,
  `convergence_1d`, `convergence_10d`, `compare_preview`, `compare_daily_only`, `compare_dailyonly`,
  `smoke_hourly*`, `repro_pre*`, `repro_post*`); A's `ablation_wells_only/` and
  `ablation_partial*/`; C's `osse/old_kernels_run1/`.

## State on 2026-12-06, evening

- **Merged since 12-05:** #364 (docs, four pages) and #365 (NE corridor storm runs). **Open:**
  #366 (use cases: the lateral x300 row), #362 (MODFLOW design record for #265; the auditor gate
  blocked it on two count errors in the closure record, "nine" A-v rows where the table has 15,
  and 54 rather than 51 light-checked issues). Branch `gaia/pr-body-markers` holds two queue bug
  fixes (PR bodies, loops losing their lists to `claude -p`); pushed, no PR yet.
- **The user's decisions on 2026-12-06:** Stage IV hourly forcing for December 2025; the mudflow
  run is LandLab, so the twin exports what LandLab reads; the well-based baseline water table is
  "probably okay" to use in the filter.
- **Talk movies** are on branch `talk-movies` in `docs/assets/talk/` (README there), with raw links:
  `https://github.com/gaia-hazlab/gwl-space-time-smooth/raw/talk-movies/docs/assets/talk/storm_movie_12fps.mp4`
  (30 s, the one for the talk),
  `https://github.com/gaia-hazlab/gwl-space-time-smooth/raw/talk-movies/docs/assets/talk/storm_movie.mp4`
  (15 s) and
  `https://github.com/gaia-hazlab/gwl-space-time-smooth/raw/talk-movies/docs/assets/talk/da_movie.mp4`
  (15 s).
- **Running on 2026-12-06** (Claude Code workflows, session 34f9087d). The reports are committed at
  the paths below. The working files behind them (MF6 trial runs, dv/v station tables and probe
  scripts) stayed in that session's local scratch folder, which may not survive a reboot:
  - MODFLOW convergence (#295), **done**: solver settings alone make the converted model
    converge (delta-bar-delta theta 0.9, kappa 5e-3, gamma 0.5, momentum 1e-3: 300 outer
    iterations, budget error 0.00%). The converged heads are further from NWT than the old
    unconverged run (corridor p95 9.45 ft against 4.98 ft); the gap comes from the thin-cell
    conductance rule, which MODFLOW 6 cannot match at both hot spots. Branch `mf6-295-convergence`
    has the converter change, Check 5 in `docs/usgs_sepuget_benchmark.md` and the trial reports
    in `docs/reviews/2026-12-06-mf6-convergence/`. The transient run is blocked by an SFR reach
    loop (segment 471 drains into itself). Which benchmark to adopt is a modelling decision.
  - dv/v design, **done**: the plan to assimilate band dv/v in the EnKF for AGU. The observation is
    dv/v in each frequency band, not Vs(t). Vs0(z) stays inside the operator, which runs state, then
    effective stress, then δln Vs(z) from physical models, then dv/v through surface-wave depth
    kernels from codameter, with codameter's probabilistic error assessment (decided 2026-12-07).
    The plan, its code audit, data check, method review and a draft `twin-seismologist` reviewer
    agent are in `docs/reviews/2026-12-06-dvv-assimilation-design/`. Its Section 5 lists the decisions. The old dv/v dataset
    (`~/FORECASTING_DV/DVV-90-DAY-2.0-4.0/`, 674 stations, 2-4 Hz, 1998-2021) has no UW or CC
    station, so it does not cover the corridor.
  Copy anything worth keeping into the repo before the scratch folder goes.
- **Disk:** `/home` is 98% full (36 GB free on 2026-12-06). Large run folders go on `/`.

## State on 2026-12-05, late evening

- **Merged:** PR #363 (`soil-state-enkf`, merge 27810a3). **Open:** PR #364, the docs rewrite
  (four pages; Copilot recommends approval), and the NE-results PR from branch
  `storm-ne-results`. Both need the user's ruleset bypass to merge; Claude Code's auto mode
  refuses `gh pr merge --admin`. `gh` works for PRs as `env -u GH_TOKEN gh ...`.
- **Headline result.** NE corridor box, 31 storm reports, 22 clusters at 1 km. Storm-minimum FS
  ranks the reports better than slope alone at lateral conductivity x30 (AUC +0.049
  [+0.013, +0.082]), x100 (+0.080 [+0.044, +0.117]) and x300 (+0.087 [+0.047, +0.129]);
  vertical only and x10 do not. Paired
  cluster bootstrap: `scripts/paired_auc_storm.py`. Spurs drain and hollows stay wet at x100.
  One storm, one box; the gain levels off between x100 and x300. Details and limits: `docs/slope_hydromechanics.md`.
- **Solver changes on 2026-12-05:** Ippisch air entry (h_e = -0.02 m in the storm script), net
  lateral placement, a logged fallback that switches off a failing column's exchange, and the
  Newton guard at h_e in both directions (76cc496). The guard fixed the profile run's failure
  and the stall that had slowed the first NE runs to a crawl. No run since has switched off a
  column.
- **Runs** (`data/processed/storm_fs/`, gitignored): `ne_1d_rock1e-07`, `ne_lat10_rock1e-07`,
  `ne_lat30_rock1e-07`, `ne_lat100_rock1e-07`, `ne_lat300_rock1e-07` (each with nine strength sets) and
  `talk_green_lat30` (profile run). Tables in `compare/storm_runs.csv` and
  `compare/storm_strength.csv`. The Green River runs on the dashboard predate both solver
  changes; rerun before quoting them.
- **Strength.** The nine sets change the share of steep cells below FS 1 (x100: 62% to 40%) but
  not the ranking (AUC within 0.02); none has a steep cell below FS 1 before the storm.
- **Talk:** `data/processed/talk/storm_movie_12fps.mp4` (30 s) and `da_movie.mp4`, sent to the
  user. Scripts in `scripts/talk/`.
- **Dashboard** ("Soil-state reanalysis: EnKF runs", claude.ai, slug
  f6bdf4db-3fa2-4def-b310-2d1b7792dcba) still shows the Green River storm table, not the NE
  results.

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

- **Branch:** work from `main`. `soil-state-enkf` was merged in #363; later work went through
  #364-#366. Pushes go over SSH and work. `gh` commands that write (PRs, comments, merges) need
  `env -u GH_TOKEN gh ...` (see the token note below). Push before working from another machine.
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
   - Decided 2026-12-06: Stage IV hourly forcing for December 2025.
   - Decided 2026-12-06: the mudflow run is LandLab. Still to settle: which LandLab component and
     the fields it reads; the stock `LandslideProbability` does not read `water_table__depth`.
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
   Done on 2026-12-04 (Checks 3 and 4 in `docs/usgs_sepuget_benchmark.md`): thin cells as
   pass-through cut the last head change from 2.3 to 0.33 ft but did not converge and moved the
   corridor heads (95th percentile 36 ft); the archive reruns in MODFLOW-NWT (23 outer iterations,
   p95 0.007 ft from the archived heads), which is now the reference.
   Next on #295: get the MF6 steady state to converge, faithfully. The 2026-12-06 trials (above)
   test six fix families against the NWT reference; then the transient run. Then #276 framework, #278 SFR, #281 pilot builder, #280 exchange, #282
   transient.
3. **Week of 7 December.**
   - A MODFLOW 6 corridor model (aquifer units from DNR geology, UZF, SFR rivers, recharge from the
     root zone).
   - A 1-D Richards slope column at sub-hourly steps for the debris-flow source areas.
4. **Then, and for AGU.** dv/v assimilation (the user asked on 2026-12-06 to show it as integrated
   data assimilation at AGU; plan in progress, see above), once each band's depth kernel is set (`data/processed/dvv_summary.json`
   has sensitivity peaks from 45 m to 2.5 km). Wells go in as absolute depth, split into confined
   and unconfined.
5. **After the subsurface plan.** SMAP L4 brightness-temperature assimilation; a root-zone benchmark
   against SMAP L4 (SPL4SMGP).

## Needs the user

- **GitHub token.** Line 8 of `~/.bashrc` exports a PAT that cannot open, comment on or merge PRs.
  With the user's go-ahead, `env -u GH_TOKEN gh ...` uses the saved login for one command.
- **Ecology well data.** The Washington State Department of Ecology keeps driller well reports
  (lithology logs, static water level at drilling) and EIM monitoring-well levels. Scripts get
  HTTP 403, so it needs a manual export. The lithology logs feed the MODFLOW layer framework (#276)
  and the confined/unconfined split of the wells.
- **USGS API key.** Optional; it makes the well fetches fast.
- **Mudflow model.** LandLab (decided 2026-12-06). Still needed: the component and the inputs it reads.
- **dv/v for AGU.** The AGU date and deliverable, and the choices the dv/v plan lists.
  *Partly done:* the user set the date (Thursday 2026-12-10) and the deliverable (a feasibility
  slide) on 2026-12-07, and chose the operator (physical models plus codameter kernels). The
  operator and a synthetic OSSE are in #375; its open choices are in the 2026-12-08 list above.
- **HydroFrame PIN** for ParFlow-CONUS2 output over the corridor (MF-20).
- **Baseline water table in the filter**: the user said on 2026-12-06 that the well-based map is
  "probably okay". Switch wt0 to it and compare against the current run before relying on it.
  *Done overnight 2026-12-07 (#376, not merged):* the comparison ran (2 × 2 ablation, 719 held-out
  wells). The map lowers the well RMSE by 0.80 m, almost all of it level, and in a block check it
  cannot be told from a constant depth. It stays behind `--wt0-zarr`; whether to make it the
  default is in the 2026-12-08 list above.

## Rules that bit this session

- Never create, read or print `~/.netrc` or other credentials. Never send the user's email to an
  external service.
- Prose goes through the plain-voice skill. AI assistance is disclosed in every record.
- `pkill -f`/`pgrep -f` with an unbracketed pattern matches the calling shell and kills it.
- The USGS OGC API rate-limits anonymous use with 429s, with waits up to half an hour. Use small
  boxes, `--pause`, and the per-request cache.
- `pkill -f` in a command line that also names the script kills that shell too; run the kill alone.
- Check a time-alignment argument with data (`scripts/check_day_alignment.py`) before trusting it.
