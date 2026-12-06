**Geostatistician review: the ensemble as a prior (AI-generated, Claude Code; read-only, nothing was run)**

Numbers come from `trial3_*/summary.json`, `scores_heldout.csv` and `viz/*.csv`. I could not open the parquet diagnostics, so innovation statistics are untested here.

**1. WRONG — theta spread collapses to zero between storms. Blocks the 2025 run.**
- Evidence: `viz/site_series.csv`, 2026-01-10. Spread at 1085 is 0.00017 against an error of 0.011. At held-out 679 it is 0.0006 against 0.025, about 40 sigma.
- Domain-mean spread runs 0.0004 to 0.014, while held-out ubRMSE is 0.0157.
- Cause: S starts with no spread (`soil_state_enkf.py:182`), forcing is the only error source, and the bucket drains to field capacity in about two days. RTPS relaxes toward a prior that is itself near zero.
- With σ_o = 0.03 the gain is at most about 0.07 on a typical day, so the filter ignores the data.
- Fix: perturb field capacity, drainage time and specific yield per member with fields shorter than 25 km, and give S an initial spread.
- Decisive test: rank histogram and spread-skill ratio at held-out sites, split wet and dry. This needs member values at sites, which `site_series` does not store.

**2. WRONG — the water-table "prior" is one domain-wide offset per member. Blocks (cheap).**
- Evidence: `soil_state_enkf.py:183` draws `(n,1,1)`. Spread goes 0.878 to 0.825 m over 131 days, so it is the initial draw.
- It is a rank-1 spread in level, but observations are rescaled anomalies that carry no level information. That is the absolute-versus-residual confusion.
- With 16 members a spurious theta–h correlation has sd about 0.26, and it is applied coherently over 30 km.
- Fix now: `update_vars` for in-situ and SMAP set to `("S",)`. Before wells: perturb wt0 with a spatial field.
- Decisive test: twin run with a level offset in truth and rescaled observations; the analysis level must not move. Repeat at 64 members and compare h increments.

**3. WRONG — the held-out score cannot detect anything. Fix before sharing.**
- Evidence: site 942 has identical OL and DA scores to 16 digits. It sits 36.6 km from 1085, beyond the 30 km taper edge.
- Site 679 is at 19.0 km, where the Gaspari–Cohn weight is about 0.07 (my hand calculation).
- "0.01574 → 0.01568" is therefore one site, one seed, at 7% weight. Report it as no measurable effect.
- Decisive test: leave-one-station-out rotation over several seeds with a block-bootstrap interval. Validate the covariance on the full domain, where more stations exist.

**4. WRONG — the mechanics spread answers a different question. Fix before sharing.**
- Evidence: `run_near_surface_mechanics.py:168-170`; `mech_by_class.csv`, unconsolidated class, three dates sampled. "Spread" is 0.91–0.97% and nearly constant, against a signal of −0.86 to +0.38%.
- It is the sensitivity to the arbitrary 1 m offset, which mostly cancels in a change from each member's own reference.
- It is also one-sided, evaluated at the ensemble mean, and it drops a theta–water-table covariance whose sign makes quadrature an underestimate.
- Cheapest correct alternative: write per-cell cov(theta, wt_depth) to the state zarr and use central differences, var = J C Jᵀ, at five evaluations instead of three. Better: push the 16 members through at checkpoint dates and take the sd of each member's dVs30.
- Either way, label it state-only. Rock-physics parameters are not in it.

**5. WRONG — SMAP variance budget. Fix before sharing; the main run excludes SMAP.**
- Evidence: 87 pixels, 7,883 observations, diagonal R (`run_soil_state_enkf.py:90`). Held-out r fell at both sites (0.668 → 0.623, 0.831 → 0.812).
- SPL3SMP_E is posted at 9 km, but its native resolution is about 33 km (from the literature, not checked in this repo). The corridor then holds roughly 6 independent footprints, not 87.
- The 9 km block mean is the wrong support, and the 5 cm versus 1 m error is persistent in time, not white.
- Decisive test: innovation correlation between pixels against distance, plus Desroziers statistics. Fix: superob to about 36 km or use the true kernel.

**6. UNTESTED — localization against the prior scale. Later.**
- In-situ taper (zero at 30 km) is shorter than the 25 km forcing correlation, so the taper sets the reach, not the ensemble.
- Wells at 5 km contradict a prior with correlation 1 everywhere.
- The SMAP taper weights the pixel's own corners at about 0.5.
- There is no vertical localization: Paradise can update valley cells.
- Sixteen members is adequate for the forcing-only covariance locally, but not for cross-variable terms.
- Decisive test: single-observation increment maps, and held-out skill against radius.

**7. TASTE — "25 km" is not 25 km. Later.**
- `cshape` gives 5 × 4 nodes, so spacing is 21.3 km north-south and 25.0 km east-west, and it changes with the bbox.
- Hat interpolation with row renormalization is nonstationary. State the convention or use a spectral field.

**Verdict:** Not fit as it stands. Before the calendar-2025 run, turn off S→h cross-updates, add parameter and initial-S perturbations, and save member values at sites so rank histograms and innovation consistency come out of the run. Share neither the spread maps nor the SMAP run until then.

Files: `/home/mdenolle/gwl-space-time-smooth/src/models/soil_state_enkf.py`, `/home/mdenolle/gwl-space-time-smooth/scripts/run_soil_state_enkf.py`, `/home/mdenolle/gwl-space-time-smooth/scripts/run_near_surface_mechanics.py`, `/home/mdenolle/gwl-space-time-smooth/data/processed/soil_state_enkf/trial3_nosmap/viz/site_series.csv`
