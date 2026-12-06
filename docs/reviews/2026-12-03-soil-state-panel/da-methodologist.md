**Estimator review: soil-state EnKF, trial 3.** AI-generated review (Claude, data-assimilation methodologist role). Read-only; nothing was run, and I could not open the parquet diagnostics, so numbers come from the CSV/JSON outputs.

**Implemented as claimed (by reading the code, not by test):** the Whitaker-Hamill gain and reduced-gain factor, per-observation recomputation of H(x), the Gaspari-Cohn taper, RTPS against the pre-update spread, and the signs of the point, block-mean and `wt0 - h` operators (`src/models/soil_state_enkf.py:247-299`).

## Findings, ranked

**1. Wrong — the held-out score tests almost nothing. Fix before results are shared.**
- Station 942 is 36.6 km from 1085, beyond the 30 km taper cutoff. Its open-loop and analysis scores are identical to 16 digits (`trial3_nosmap/scores_heldout.csv`).
- Paradise (679) is 19.0 km away, where the taper weight is about 0.07. Analysis minus open loop there is 1e-4 to 1e-3, against errors of 0.02 to 0.06.
- The "0.01574 -> 0.01568" median is therefore one site at 7% weight averaged with an exact zero.
- Fix: report it as "no measurable test". Use leave-one-out over the three stations and add stations outside the box.

**2. Wrong — the ensemble is under-dispersed roughly fivefold or more, so B is asserted. Blocks the 2025 run.**
- At 1085 on 2025-09-07..12, |open loop − obs| is 0.021 to 0.030 while spread is about 0.004 (`viz/site_series.csv`).
- Multiplicative precipitation noise gives zero spread on dry days, and S starts with zero spread at field capacity (`soil_state_enkf.py:182`).
- The gain is a few percent per day and R carries the innovation budget.
- Decisive test: innovation mean, E[d²]/(var_y + R) and a rank histogram from `assimilation_diagnostics.parquet`. Add parameter or model-error spread until the ratio is near 1.

**3. Wrong — σ is scaled twice relative to the documentation. Fix before sharing.**
- The docs and `SIGMA` say 0.03 "after rescaling", but the driver uses `SIGMA[kind] * r.scale` (`scripts/run_soil_state_enkf.py:90,94`).
- Fix: choose one convention and write the effective R per site into `summary.json`.

**4. Wrong for scoring, leaky for a nowcast — the rescaling. Fix before sharing.**
- Mean and std come from the whole window, future included, over 131 days of autumn wet-up. The "anomalies" are the seasonal cycle.
- Held-out observations are matched to the open loop, so `rmse_ol == ubrmse_ol` by construction. RMSE and ubRMSE favour the open loop, and innovation bias is invisible.
- The shared seed is fine: it makes the open-loop/analysis comparison paired.
- Fix: score with r against raw observations. Estimate rescaling parameters on a period disjoint from the one scored.

**5. Untested — theta observations move the water table through a 16-member covariance. Blocks the 2025 run.**
- The initial h spread is one scalar per member, uniform over the domain (`soil_state_enkf.py:183`), so it is rank one.
- A spurious S-h correlation of about 0.26 gives centimetre-per-day drift in h within 30 km. That is the size of the 0.025 m forecast MAE at Paradise, and no well exists to check it.
- Decisive test: rerun with `update_vars` for insitu and smap set to `("S",)` and difference `wt_depth_mean` at Paradise. Until wells exist, default to S-only.

**6. Untested — the day offset. Fix before sharing.**
- The docstring calls the state the instant at 12Z, then justifies D+1 with window centres (`scripts/soil_state_inputs.py:16-22`).
- Instant to instant, state D is 8 h before the observation centre and state D+1 is 16 h after.
- SMAP AM passes at about 06:00 local are 2 h from state D and 22 h from D+1. AM and PM are averaged.
- Decisive test: lagged correlation of daily increments, open loop against observations, at offsets 0, 1 and 2 per kind. Assimilate AM and PM separately.

**7. Untested — no analytic limiting case. Blocks the 2025 run; it is cheap.**
- The twin test shares the model and perturbation statistics, and exercises neither the block operator, the rescaling nor the offset.
- Decisive test: one scalar observation with localization, RTPS and clipping off. The posterior mean and variance must equal the Kalman values to machine precision. Repeat with a block-mean H.

**8. Sound with caveats — checkpoint restarts. Later.**
- A fresh seed is statistically fine, and the shared seed across sources pairs them. The AR(1) noise state is not saved, so day-1 spread restarts.
- The 30% precipitation perturbation is analysis error, not forecast error, so forecast spread is not forecast uncertainty.
- The 11 daily inits with 20-day leads overlap heavily and resolve one or two storms.
- The PRISM control (0.010 / 0.028 m) is the noise floor to quote.

**Also worth knowing:** in the SMAP run, r falls at both held-out sites (0.668 -> 0.623 and 0.831 -> 0.812). The ubRMSE median hides that. The gross-error check never fired (`rejected: {}`).

**Verdict:** not fit to proceed as is. Before the calendar-2025 run: run the analytic test (7), fix the spread and diagnose innovations (2), restrict theta observations to S (5), and settle σ and the day offset (3, 6). Scoring fixes (1, 4) must land before any number is shared.

Files:
- /home/mdenolle/gwl-space-time-smooth/src/models/soil_state_enkf.py
- /home/mdenolle/gwl-space-time-smooth/scripts/run_soil_state_enkf.py
- /home/mdenolle/gwl-space-time-smooth/scripts/soil_state_inputs.py
- /home/mdenolle/gwl-space-time-smooth/scripts/soil_state_smap.py
- /home/mdenolle/gwl-space-time-smooth/scripts/run_ace2_forecast.py
- /home/mdenolle/gwl-space-time-smooth/tests/test_soil_state_enkf.py
- /home/mdenolle/gwl-space-time-smooth/data/processed/soil_state_enkf/trial3_nosmap/scores_heldout.csv
- /home/mdenolle/gwl-space-time-smooth/data/processed/soil_state_enkf/trial3_nosmap/viz/site_series.csv
- /home/mdenolle/gwl-space-time-smooth/data/processed/soil_state_enkf/trial3_smap/scores_heldout.csv
