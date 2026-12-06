**Forcing and forecast review (AI-generated, Claude; read-only, nothing run).** The product is a daily antecedent state. It has no routing, so it is not a flood or debris-flow forecast, and section 6 should say so.

Files: `/home/mdenolle/gwl-space-time-smooth/scripts/run_ace2_forecast.py`, `/home/mdenolle/gwl-space-time-smooth/docs/soil_state_reanalysis.md` §6, `/home/mdenolle/gwl-space-time-smooth/data/processed/soil_state_enkf/trial3_nosmap/forecast/{series,precip}.csv`.

**1. Verification is model against model, on a variable that barely moves. Fix before sharing.**
- Wrong (labelling): the reanalysis at Paradise is close to a PRISM open loop (held-out ubRMSE 0.01574 to 0.01568).
- Paradise water table moves 6.51 to 6.28 m through the storm, against a spread of 0.85 m. The 0.121 m MAE is half the event signal.
- Eleven consecutive daily inits verify one storm, so n = 1 event.
- Fix: call it a model-world score and add persistence and climatology baselines. Verify precipitation directly as weekly totals. Score theta and SWE at SNOTEL 679, which is held out.

**2. Observed temperature breaks the precipitation–temperature link. Fix before sharing.**
- Phase is a 0–4 °C ramp on daily mean temperature (`src/models/forecast.py:59-60`).
- The 11-27 init puts 62–63 mm on Dec 12–13; PRISM has 3.8 mm on Dec 13. ACE2's storm gets another day's freezing level.
- Untested: I did not read PRISM tmean for those days.
- Test: write rain fraction and SWE per source at Paradise. Rerun with lapse-adjusted ACE2 2 m temperature and with climatological temperature. Compare with 679 SWE.

**3. The pattern fails on a storm day, and Paradise scores cannot see it. Fix before sharing; change the pattern before 2025 forecasts.**
- Wrong: on 12-06 the PRISM control corridor theta is 0.2412 against 0.2341 in the analysis. The downscaled forecast (0.2316) is closer.
- On 12-09 the control water-table error is 0.030 m for the corridor and 0.004 m at Paradise, where the pattern is 1 by construction.
- Wrong: the pattern is averaged over the run window, which includes the verification days (line 116). An annual mean for 2025 would also blend summer and winter patterns.
- Fix: use PRISM monthly normals and report corridor and lowland control scores.
- Test: map P(x,t)/P(box,t) divided by the pattern on days with box > 50 mm.

**4. The raw series has a support mismatch. Fix before sharing.**
- The 1° cell spans 45.87–46.87°N, 122–121°W. Paradise sits about 6 km from its north edge and half the cell is lee side.
- The factor of two (4.1 vs 8.4 mm/day) is areal averaging. The raw MAE (0.051 / 0.226 m) mostly measures that.
- Test: score raw against PRISM averaged over the same cell, or quantile-map it first.

**5. Aggregations: raw is right; downscaled has two defects. Fix before the 2025 run (small).**
- Raw: line 79 maps 18Z(D−1)..12Z(D) to D and requires four values. Correct if `valid_time` labels the interval end.
- Downscaled, line 65: `sum` skips NaN while the denominator keeps full weight. An all-NaN day becomes 0, and `dropna` (line 69) does not catch it. Use `skipna=False`.
- Duplicate inits: raw keeps the first (line 74), downscaled keeps the last.
- Untested: whether downscaled `valid_time` marks the window end. Test: correlate with PRISM at lags −1, 0, +1 for leads 1–3.

**6. The Kerns ensemble needs an explicit design. Later, but decide now.**
- With 10-day inits, each valid day has one member per band. Only Dec 8–17 gets about 10.
- The run stopped at lead 20 (`forecast_meta.json`), so the 20–29 band does not exist yet.
- The 16-member spread is PRISM-style ±30% noise (`soil_state_enkf.py:196`), not ACE2 uncertainty.
- Implement as a lagged ensemble per valid week. Variables: 7-day precipitation total and 7-day water-table change. Report the bands separately before pooling, because members are not exchangeable.
- Score with fair CRPS (Ferro 2014), and CRPSS against a PRISM same-week climatological ensemble. Add Brier score for weekly total above the climatological 90th percentile.
- Pool reliability and rank histograms over all 2025 weeks with a block bootstrap. Bias-correct first, or CRPS measures bias.

**7. PRISM is the right daily reanalysis forcing. Taste, plus one untested confound.**
- From domain knowledge, not checked here: Stage IV in this RFC area is a 6-hourly gauge analysis shaped by PRISM climatology, with radar blocked.
- The U-Net was trained on Stage IV, so downscaled-versus-PRISM error includes the Stage IV–PRISM difference.
- Peak day: PRISM 155.8 mm on 12-09; the largest downscaled value in that init is 63.4 mm. Test: Stage IV versus PRISM box on days > 50 mm.

**8. PET. Later.**
- Hargreaves–Samani is harmless in December. For summer inits, observed PET is future information.
- Hargreaves–Samani runs high in humid maritime air; say so.

**Verdict:** fit to proceed to the calendar-2025 reanalysis after the line-65 NaN fix. The forecast results should not be shared until findings 1–4 are addressed.
