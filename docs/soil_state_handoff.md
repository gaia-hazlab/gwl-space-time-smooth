# Soil-state twin: handoff for the next session

Living document. Last updated 2026-12-03 21:10 PST. Read it before touching the soil-state work,
and update it before ending a session. It was written by Claude Code (Opus 5.5) with the user, and
it records AI-assisted work throughout.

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
- **Twin doc on assimilation:** `docs/twin/04-assimilation.qmd`. It includes the sections on sensors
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

## Background jobs started 2026-12-03 evening

Logs are in a session scratch folder that may not survive:
`/tmp/claude-39101/s/193295294491/scratchpad/logs/`. The outputs are durable. To check whether a job
still runs, use `pgrep -af "[d]ownload_nwis_domain|[f]etch_usgs_discharge|[r]un_near_surface"`. The
bracket stops pgrep from matching its own shell.

| Job | Output when done | Notes |
|---|---|---|
| Corridor wells, field visits 1980 to 2026-06 | `data/processed/nwis_dtw_corridor_1980-01-01_2026-06-30_bbox_fv.parquet` | 5,635 sites in the lat/lon query box, clipped to the exact corridor at the end. Waits 20 s before each request. Resumable: per-request cache in `data/raw/nwis_domain/window_1980-01-01_2026-06-30_bbox_fv/`. Rerun the same command to resume. |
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
   - Score the 2025 water budget against baseflow at the Puyallup, Carbon and White gauges.
   - Build an absolute water-level baseline from the corridor field visits and the Ecology well
     reports (lithology logs plus static levels).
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

- **GitHub token.** Comment out line 8 of `~/.bashrc` (`export GH_TOKEN=…`). That PAT cannot comment,
  merge or (probably) open issues; the saved `gh` login can. Then open the MODFLOW issue.
- **Ecology EIM.** It blocks scripts (HTTP 403), so the well data needs a manual export.
- **USGS API key.** Optional; it makes the well fetches fast.
- **Hourly forcing.** Choose Stage IV or HRRR.
- **Mudflow model.** Say which model it is and which inputs it reads.

## Rules that bit this session

- Never create, read or print `~/.netrc` or other credentials. Never send the user's email to an
  external service.
- Prose goes through the plain-voice skill. AI assistance is disclosed in every record.
- `pkill -f`/`pgrep -f` with an unbracketed pattern matches the calling shell and kills it.
- The USGS OGC API rate-limits anonymous use with 429s, with waits up to half an hour. Use small
  boxes, `--pause`, and the per-request cache.
- Check a time-alignment argument with data (`scripts/check_day_alignment.py`) before trusting it.
