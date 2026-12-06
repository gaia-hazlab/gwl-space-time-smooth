# Panel review brief: soil-state reanalysis, mechanics and ACE2 forecasts (trial 3), 2026-12-03

Repo: /home/mdenolle/gwl-space-time-smooth, branch soil-state-enkf (commits 1fef778..d3c4f53).
Goal of the work: a daily 90 m nowcast of root-zone soil moisture and water-table depth over the
Mount Rainier summit to Tacoma debris-flow corridor (EPSG:5070 box -2000000 2900000 -1925000 2985000),
assimilating in-situ soil moisture, SMAP and wells; translating it into Vs30/Vp30/rho30; and forecasting
with ACE2 precipitation (raw 1 deg and U-Net-downscaled ~4 km, B. Kerns, UW). Next planned step: a
calendar-2025 run (inputs now staged 2025-01-01..2026-06-30), then dv/v assimilation later.

Read first:
- docs/soil_state_reanalysis.md (methods, written for geophysicists/hydrologists/atmospheric scientists)
- docs/twin/04-assimilation.qmd, section "Sensors that never sample the same place at the same time"
- code: src/models/soil_state_enkf.py, src/models/water_budget.py (water_budget_step, budget_constants),
  src/models/near_surface_mechanics.py, scripts/run_soil_state_enkf.py, scripts/soil_state_inputs.py,
  scripts/soil_state_smap.py, scripts/run_near_surface_mechanics.py, scripts/run_ace2_forecast.py
- tests: tests/test_soil_state_enkf.py, tests/test_near_surface_mechanics.py, tests/test_soil_state_inputs.py
- inputs manifest: data/processed/soil_state_inputs.json

Trial 3 results (Sep 1 2025 - Jan 10 2026, 16 members, 945 x 833 cells):
- data/processed/soil_state_enkf/trial3_nosmap/ (main run) and trial3_smap/ (flagged SMAP, sigma 0.08):
  summary.json, scores_heldout.csv, site_series.parquet, assimilation_diagnostics.parquet,
  viz/domain_daily.csv, viz/mech_by_class.csv, viz/mech_sites.csv, viz/mech_meta.json,
  forecast/series.csv, forecast/precip.csv, forecast/forecast_meta.json (main run only)
- Key facts: 3 SNOTEL stations in the corridor (679 Paradise, 942, 1085); 1 assimilated (1085), 2 held
  out. No wells with 2025 data in the corridor (one Buckley field visit 2025-08-18 since staged). Every
  SMAP retrieval over the corridor carries the not-recommended flag. Starting water table: TOPMODEL
  fallback from TWI around a 5 m mean (baseline map not yet built). Observation calendar day D is
  assimilated after PRISM day D+1. Held-out medians: ubRMSE 0.01574 -> 0.01568 (in-situ only),
  -> 0.01578 (with SMAP). Forecast (Paradise water table vs reanalysis, inits 2025-11-27..12-07, 20 d):
  downscaled ACE2 MAE 0.025 m (1-10 d) / 0.121 m (11-20 d); raw 0.051 / 0.226; PRISM control 0.010 /
  0.028. Mechanics: class-mean dVs30 within about +-1%.
- Dashboard (for context): https://claude.ai/artifact/XUBty3imW3oxMLMu4maqhb

Rules: read-only. Disclose that your review is AI-generated. Separate what is wrong from what is
untested from what is a matter of taste. For each finding give: severity (blocks the 2025 run /
fix before results are shared / later), the evidence (file:line or number), and the decisive test or
the concrete fix. At most 8 findings, ranked. Under 700 words. End with a one-line verdict: is the
design fit to proceed to the calendar-2025 run, and what must change first.
