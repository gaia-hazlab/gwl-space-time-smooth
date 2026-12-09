# Slides for the AGU talk: the soil-moisture plan and its uncertainty

Six slides, drawn in `index.html` at 1920 × 1080 (a 16:9 slide of 13.333 × 7.5 in, so 2 px in the
file is 1 pt on the slide; no text is under 14 pt). The PNGs in `png/` are 3840 × 2160, to drop
into PowerPoint at full slide size.

- View: open `index.html` in a browser; arrow keys or a click move between slides.
- Re-render after an edit: `bash docs/assets/talk/slides/render.sh` (headless Firefox).

| Slide | Title |
|---|---|
| 1 | Three state variables, one subsurface |
| 2 | Seven sensors, seven different views |
| 3 | Most sensors see the top 5 cm. Slopes fail at 0.5–3 m. |
| 4 | Predict what each sensor sees, from one state |
| 5 | Our uncertainties are poorly estimated |
| 6 | Next |

## Where the numbers come from

**Slide 5, coverage.** Water-table depth at 719 held-out wells in 10 spatial blocks, calendar 2025,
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

**Slide 5, soil-moisture probes.** `docs/soil_state_reanalysis.md`, the probe calibration results:
Paradise (held out) RMSE/spread 0.93; station 942 (held out) observation above every member on 55 %
of days, a level offset; station 1085 (assimilated) E[d²]/(var_y + R) = 0.31, so the spread may be
too large there.

**Slide 3, depths.** Probes: the six SNOTEL depths, 5–81 cm. Seismic: fundamental-mode Rayleigh phase kernels of the twin's dv/v operator,
1–8 Hz (PR #375, its operator response table): kernel peaks at 33–145 m in unconsolidated sediment
(47–312 m in rock), and at most 0.6 % of the sensitivity above 1 m. Wells: the median observed depth
to water at the 719 held-out wells is 7.6 m.

**Slides 2 and 3, sensors.** See the sensor notes below.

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
  (Obermann et al. 2013). At 1–8 Hz it senses metres to hundreds of metres, not the top 10 cm
  (slide 3; Denolle et al. 2025, C. R. Géoscience).

Produced with AI assistance (Claude Code).
