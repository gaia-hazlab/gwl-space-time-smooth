**Hydrogeology review, trial 3 (AI-generated, Claude; read-only, nothing run).**

Verdict up front: the root-zone run can proceed. The water-table layer cannot be shared as a result yet.

**1. WRONG. The upland water table is a precipitation integrator, not a reservoir. Fix before results are shared.**
- `gw_recess = (R_ref/S_y)/(HAND − wt0)` (`src/models/water_budget.py:261-264`). With wt0 near 5 m and HAND of hundreds of metres, discharge is a constant 3 mm/day whatever the head.
- Trial 3 shows it: the Paradise table falls 6.447 → 6.504 m over six dry days (`forecast/series.csv`), which is 0.0095 m/day = R_ref/S_y.
- Recharge above 3 mm/day ratchets the table up; below it, the table drifts down. That drift is roughly 1-2 m/yr by my estimate.
- Decisive test: in the 2025 open loop, regress each cell's h trend on (mean recharge − 3 mm/day)/S_y. A slope near 1 means the annual "signal" is equilibrium drift.

**2. WRONG. Cells with HAND ≤ wt0 have no groundwater sink. Fix before sharing.**
- `gw_recess = 0` there (`water_budget.py:255, 263`), and `f_lat = 0` on flat ground, so all drainage recharges.
- The table climbs until it outcrops. The code comment says the opposite ("cannot rise at all", line 340).
- These are the Puyallup, Carbon and White valley floors, the cells the hazard cares about.
- Decisive test: count cells with HAND ≤ wt0, and cells with wt_depth < 0.25 m at the end of the run, by lithology class (standing concern 10).

**3. WRONG. One S_y = 0.30 everywhere, with no domain mask. Blocks any water-table map, not the theta run.**
- `SPECIFIC_YIELD = 0.30` (`water_budget.py:62`) exceeds the mechanics module's own porosity for fractured bedrock (0.05) and young volcanics (0.12) (`docs/soil_state_reanalysis.md` §5.3).
- It was fitted to well amplitude pooled over 26,816 observations with no confined/unconfined split (concerns 2, 9).
- `src/features/hydrogeologic_domains.py:22-24` declares volcanic_deep out of domain and "masked downstream". Neither `soil_state_enkf.py` nor `run_soil_state_enkf.py` reads lithology or domains.
- Fix: report wt_depth only in domains 0, 1 and 5. Carry classes 1-3 as a storage anomaly in mm, not a depth.

**4. WRONG as a claim. The forecast "water table" score is cumulative-precipitation verification, model against model. Fix the wording before sharing.**
- From finding 1, Δwt ≈ Σ(recharge − 3 mm/day)/0.3. The MAEs of 0.025 and 0.121 m are precipitation errors rescaled.
- They sit inside an ensemble spread of 0.85 m (`wt_paradise_sd`). The whole December storm moved the reanalysis table only about 0.3 m.
- Untested: whether the Paradise box is class 2, which would make it out of domain under finding 3.
- Fix: score cumulative liquid input and theta. Drop "water table deeper than reanalysis" until a real head exists there.

**5. WRONG. The water-table spread is one scalar offset per member across 75 × 85 km. Fix before wells are assimilated.**
- `soil_state_enkf.py:183` draws `standard_normal((n,1,1))`.
- The corridor spread goes 0.878 → 0.825 m in four months (`viz/domain_daily.csv`). It is the prior draw, unchanged.
- It claims equal confidence at the summit and on the floodplain. The true wt0 error is tens of metres in bedrock.
- SNOTEL theta also updates h (`update_vars`) through 16-member sampling covariance (concern 4). Fix: update S only from theta, and give wt0 a domain-dependent, spatially decorrelated error.

**6. WRONG in design. Wells, when they arrive, cannot fix wt0. Fix before sharing.**
- Rescaling to the open-loop mean and standard deviation (§4 of the methods doc) discards absolute depth and forces the model's amplitude onto the data. Neither the 5 m level nor S_y is observable.
- `_wells` (`scripts/soil_state_inputs.py:155-172`) filters on `qc_ok` only, with no `measurement_target`.
- Wells screened beneath the Osceola and Electron mudflows in the Orting-Sumner valley are confined and some flow. They do not observe the water table.
- Fix: build the baseline from absolute data:
  - Ecology well-report static levels and EIM, filtered by screened unit;
  - the USGS Puyallup watershed framework and water-level map (SIR 2015-5068, citation from memory);
  - Tacoma Water and Tacoma-Pierce County monitoring wells;
  - zero-depth anchors at perennial streams, lakes and wetlands (NHD, NWI).
- Assimilate unconfined wells as absolute depth with bias-aware error.

**7. UNTESTED. Storm partitioning at daily steps. Later, but required before any debris-flow use.**
- Saturated-area runoff needs rain > S_y × wt_depth, which is 1500 mm at 5 m (`water_budget.py:307`). It fires only where TOPMODEL put wt0 near zero.
- Interflow is a fixed slope fraction that leaves the grid and is never received downslope (`water_budget.py:325`).
- There is no perched saturation on till or bedrock, which is the triggering state.
- Decisive test: December 2025 event volume and Q/P at the Puyallup and Carbon gauges against modelled runoff + interflow + baseflow.

**8. TASTE.** The 30 mm/month capillary cap and 1 m fringe are immaterial at 5 m.

**Verdict:** fit to proceed to calendar 2025 as a root-zone theta reanalysis only. First mask or relabel the water table outside unconsolidated domains, add the diagnostics in findings 1 and 2 to the run, and withdraw the Paradise water-table forecast claim.
