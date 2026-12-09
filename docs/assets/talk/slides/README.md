# Slides for the AGU talk: the soil-moisture plan and its uncertainty

Ten slides, drawn in `index.html` at 1920 × 1080 (a 16:9 slide of 13.333 × 7.5 in, so 2 px in the
file is 1 pt on the slide; no text is under 14 pt). The PNGs in `png/` are 3840 × 2160, to drop
into PowerPoint at full slide size.

- View: open `index.html` in a browser; arrow keys or a click move between slides.
- Re-render after an edit: `bash docs/assets/talk/slides/render.sh` (headless Firefox).
- Online, once merged to `main`: <https://gaia-hazlab.github.io/gwl-space-time-smooth/talk/slides/>
  (the Pages workflow copies this folder to `talk/slides/`). A link in the corner of each slide
  downloads its PNG.

| Slide | Title |
|---|---|
| 1 | Three state variables, one subsurface |
| 2 | Seven sensors, seven different views |
| 3 | Most sensors see the top 5 cm. Slopes fail at 0.5–3 m. |
| 4 | From raw data to one model state (the first sketch, corrected) |
| 5 | Predict what each sensor sees, from one state |
| 6 | Uncertainty-aware assimilation (sketch) |
| 7 | Our uncertainties are poorly estimated |
| 8 | From a weather forecast to a probability of failure |
| 9 | Soil water is not always Gaussian |
| 10 | Next |

## Where the numbers come from

**Slide 7, coverage.** Water-table depth at 719 held-out wells in 10 spatial blocks, calendar 2025,
from the 2 × 2 ablation of PR #376 (`wells_i.csv` and `wells_iv.csv` in that run's ablation
folder). "Reference run" is the `cal2025_nosmap` configuration; "well-map start" is run (iv), the
well-based starting map plus the linear drainage law. The 90 % range is the ensemble mean ± 1.645 ×
ensemble spread, which assumes a Gaussian ensemble. It contains the observed depth at 20 % of wells
in the reference run and 30 % in run (iv). Adding a 2.64 m representativeness error in quadrature
raises that to 60 % and 65 %. Median spread 0.87 m and 0.91 m; median absolute error 3.22 m and
2.90 m; RMSE 6.59 m and 5.64 m. For 90 % coverage the spread of run (iv) would have to be 10.9
times larger. At these wells the filter and the open loop score the same: every held-out well is
in a block away from the assimilated wells, beyond the 5 km localization radius. Computed on
2026-12-09 from the PR #376 outputs.

**Slide 7, soil-moisture probes.** `docs/soil_state_reanalysis.md`, the probe calibration results:
Paradise (held out) RMSE/spread 0.93; station 942 (held out) observation above every member on 55 %
of days, a level offset; station 1085 (assimilated) E[d²]/(var_y + R) = 0.31, so the spread may be
too large there.

**Slides 6, 8 and 9, sketches.** The ensemble on slide 6, the strength curves on slide 8 and the
three distributions on slide 9 are drawn by the page from synthetic numbers (a seeded generator, so
every render is the same), and each says so on the slide. The 6 of 20 members on slide 6 follows
from where the threshold is drawn. The slide-6 update is the perturbed-observation ensemble Kalman
update; the twin itself uses a serial square-root update and then clips θ to [wilting point,
saturation] (`src/models/soil_state_enkf.py`), which is the fact slide 9's last line states.

**Slide 8, strength.** The one number is from `docs/slope_hydromechanics.md`: in the north-east
corridor runs of the December 2025 storm with lateral flow ×100, the nine strength sets (φ′ 35, 38,
41° × root cohesion 4, 10, 20 kPa) move the share of steep cells below FS 1 from 62 % to 40 %, while
the AUC against the WA DNR reports moves by 0.02 or less. The ACE2 box describes the plan: today the
forecast uses one ACE2 series at Paradise spread by the PRISM pattern, and forecast results are
held back pending a panel review (`docs/twin/use-cases.qmd`). Post-fire root decay and regrowth,
and log-time recovery after earthquakes, are drawn as shapes only; no time scale is claimed.

**Slide 9, methods.** The particle filter for thresholds, hysteresis and damage–healing follows
Phase 4 of `docs/probabilistic-nowcast-forecast-roadmap.md` (#190, after #198); hysteresis is
`src/models/hysteresis.py`.

**Slide 3, depths.** Probes: the six SNOTEL depths, 5–81 cm. Wells: the median observed depth to
water at the 719 held-out wells is 7.6 m.

dv/v: `scripts/dvv_operator_sensitivity.py` in PR #375 (Section 4b of `docs/dvv_operator.md`
there), run on 2026-12-09. It computes the operator's fundamental-mode phase-velocity kernels,
dln c / dln Vs per layer, for Rayleigh and Love waves on five 1-D profiles, at 12 frequencies from
1.1 to 14.3 Hz (three per band, 1-2 to 8-16 Hz). One profile is the stiff reference of the twin's
dv/v operator (Vs30 487 m/s, 294 m/s at 0.5 m). The other four are soft: 100 or 150 m/s at the
surface with a (1 + z)^0.3 gradient (Vs30 209 and 313 m/s), Vs ∝ z^(1/6) with 150 m/s at 1 m (Vs30
221 m/s), and 2 m of 120 m/s soil over 400 m/s (Vs30 383 m/s). On slide 3 the pale band spans the
5 % to 95 % depths of the kernel and the dark band the median depth, each the range over all five
profiles and both wave types, at each frequency.

| Band | Top 1 m, Rayleigh | Top 1 m, Love | Top 5 m, both | 5–95 % depths | Median depth |
|---|---|---|---|---|---|
| 2–4 Hz | 0.0–0.5 % | 0.1–1.6 % | 0.6–13 % | 1.8–248 m | 15–92 m |
| 4–8 Hz | 0.3–2.1 % | 0.7–6.5 % | 1.4–43 % | 0.6–108 m | 6–41 m |
| 8–16 Hz | 1.7–5.4 % | 3.8–20.8 % | 4.9–84 % | 0.2–49 m | 2.4–18 m |

An earlier version of these slides said that at most 0.6 % of the sensitivity lies above 1 m. That
number is the operator's stiff profile, Rayleigh waves only, at 4–8 Hz. It is too low for soft soil
and for Love waves above 4 Hz. At 2–4 Hz, the band of the Rainier dv/v in this talk, the top metre
holds under 2 % on every profile here; at 8–16 Hz the soft profiles hold 3–21 % of it. In the
operator, a +0.1 change in root-zone θ moves 8–16 Hz dv/v by −0.04 to −2.1 %, negative under every
stress exponent and cut-off tried, while below 4 Hz the response stays under 0.08 % with a sign the
modelling choices flip. Limits: fundamental mode only, no body waves in the coda (which deepen the
sensitivity; Obermann et al. 2013), 1-D profiles, the Vs kernel only, and nothing checks that an
8–16 Hz coda is coherent at these stations. Which wave type dominates depends on the components
correlated.

**Slide 4, what the hazards need.** The product box fills in the "resolution Xm, depth Xcm" of the
first sketch from the requirements already in the repository: `docs/twin/index.qmd` (debris flows:
pore pressure and suction at 0.5–3 m, single slopes, hourly; liquefaction: seasonal-high depth to
water, 0–10 m; shaking: Vs to 30 m), `docs/soil_state_handoff.md` (water table to within 1 m;
hourly matters for floods), `docs/twin/use-cases.qmd` (hollows 10–50 m wide, generation scale
1–10 m), and the resolution-requirements page at commit b30dcf2
(`docs/twin/07b-resolution-requirements.qmd`: floods and liquefaction screening at 90 m–1 km). The
twin today runs at 90 m with a daily filter and hourly storm columns, so the 1–10 m slope
requirement is the gap.

**Slides 2, 3 and 4, sensors.** See the sensor notes below. Slide 4 redraws the first sketch of
the plan (raw data, processing, what each pathway delivers) with the corrections listed in its
speaker notes, and wells and stream gauges added. Its bottom box is the model state, θ(z), water
table and Vs(z), from which each sensor's measurement is predicted.

## Sensor notes

Checked on 2026-12-09 against product pages, algorithm documents and papers (a literature
search run with AI assistance; the main sources are listed here).

- **Soil probes.** SNOTEL dielectric probes at 5, 10, 20, 51, 61 and 81 cm
  (`data/processed/insitu_sm_daily_per_depth.parquet`). The three quality-controlled corridor
  stations are all high-elevation SNOTEL sites. With the factory calibration, test errors span
  ±0.033–0.102 m³/m³ (NCSMMN Soil Moisture Data Quality Guidance, ch. 6, 2024).
- **SMAP.** An L-band radiometer: it measures brightness temperature, and L2/L3 retrieve θ over
  about the top 5 cm. The 9 km product is a grid; the radiometer footprint is about 40 km (SMAP
  L2_SM_P ATBD; Chan et al. 2018). Revisit 2–3 days. The SMAP radar failed in July 2015, so there
  is no SMAP backscatter. L4_SM is a land-model analysis that already assimilates SMAP brightness
  temperature, so it is model output, not an observation. Over the corridor every retrieval
  carries the "not recommended" flag because of the conifer forest (`docs/twin/sensors.qmd`); the
  reference run goes without SMAP.
- **GNSS-IR.** The phase of the interference between direct and ground-reflected GPS signals, top
  about 5 cm, a footprint of about 1,000 m², once a day (Larson 2016, WIREs Water). The method
  assumes vegetation water content under 1.5 kg/m². No operational producer was found in 2025–2026
  (gnssrefl documentation). Of 9 EarthScope stations with 2026 data near the corridor, 7 are high on
  or near Rainier.
- **NISAR.** L-band radar, launched 30 July 2025. The soil-moisture product (SME2) is at 200 m,
  about every 6 days using both pass directions (12-day repeat per geometry). It is provisional; a
  validated release is planned for 2027. No retrieval over urban areas or snow; dense forest is
  flagged (NISAR L3_SME2 ATBD; ASF NISAR data user guide). Sensing depth is not stated in the
  algorithm document; "top few cm" on the slide is by analogy with SMAP.
- **Seismic dv/v.** A kernel-weighted average of the velocity change around and between stations
  (Obermann et al. 2013). At 2–4 Hz it senses metres to hundreds of metres; above 8 Hz on soft
  soil most of the Love-wave sensitivity, and 10–43 % of the Rayleigh, is in the top 5 m (slide 3;
  Denolle et al. 2025, C. R. Géoscience). "dv/v-hydro" on slide 4 is dv/v after the thermoelastic
  and tectonic terms are removed. The error of those fitted terms, correlated in time, belongs in
  the dv/v observation error; temperature and water storage move together over a Pacific
  Northwest season, so the split is itself uncertain. A fitted rain or water-storage term is not
  removed, because the model predicts that part.

Produced with AI assistance (Claude Code).
