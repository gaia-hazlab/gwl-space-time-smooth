# Talk movies and figures

Movies and figures for the AGU talk on the soil-state twin (10 December 2026). They are copies of
files in `data/processed/talk/`, which is not tracked.

To download a file, open its raw link, for example
<https://github.com/gaia-hazlab/gwl-space-time-smooth/raw/main/docs/assets/talk/twin_movie_4k_24fps.mp4>.

## Movies

The three movies were drawn on 2026-12-10 on a white background, at 3840 × 2160 for a full 16:9
slide. Each frame is 13.3334 × 7.5 in at 288 dpi, so a font size in the scripts is the size the
text has on the slide, and no text is under 14 pt (13.33 in would truncate to an odd pixel count,
which the H.264 encoder rejects). They are H.264, high profile, CRF 18. The black-background
1920 × 1080 versions of 2026-12-07 were removed from this folder on 2026-12-10; they remain in the
git history, and `make_storm_movie.py --theme dark --dpi 144` redraws the storm one.

| File | Length | What it shows |
|---|---|---|
| `twin_movie_4k_24fps.mp4` | 23 s | The soil-state twin of the Rainier–Tacoma corridor, one frame per day from 1 January 2025 to 30 June 2026. Maps: ensemble mean and spread (SD) of root-zone soil water θ and of depth to the water table, on 3DEP hillshade. Below: PRISM rain over the zone, the held-out Paradise probe against the ensemble's 90 % range, and the zone-mean depth to water. The run is `cal2025_nosmap`, the one on the soil-state reanalysis dashboard: 16 members, 90 m, daily, assimilating the Cayuse Pass probe and a single well reading. With the same settings the 90 % range held 20 % of 719 held-out wells (PR #376), so the spread is too small. |
| `storm_movie_light_4k_12fps.mp4` | 30 s | The December 2025 storm, one frame per hour from 1 to 16 December. Left: Stage IV hourly rain on the 3DEP terrain of the Rainier-Tacoma corridor. Right: a ridge-to-channel section through the WA DNR landslide report of 11 December 2025 (Green River box), with saturation, pore-water pressure and factor of safety in the Richards columns. Bottom: rain at the slide, Puyallup River discharge at Electron (USGS 12092000) and 2-8 Hz seismic power at CC.PR03. The version to use in a talk. |
| `da_movie_light_4k.mp4` | 15 s | Ensemble Kalman data assimilation correcting the water table in the synthetic twin experiment of `tests/test_soil_state_enkf.py`: truth, open-loop mean and assimilated mean, 24 members at a cell with no sensor, and the RMSE at cells without a sensor. No real data. |

Scripts: `scripts/talk/make_twin_movie.py` (reads `data/processed/soil_state_enkf/cal2025_nosmap/`),
`scripts/talk/make_storm_movie.py` (run `talk_green_lat30`, from
`scripts/run_storm_lateral.py --profile-through`), `scripts/talk/make_da_movie.py` and
`scripts/talk/prep_rain_dem.py`. The twin movie shows model output only; the probe dots on the
Paradise strip are rescaled to the model's climate before they are compared.

**Limits of the storm movie.** It is one storm in one box, with placeholder strength: 92 % of the
steep cells in the box fall below FS 1 at some hour, so the slide cell failing in the model says
little by itself, and against the 14 reports in the box the run does not rank better than slope
alone within its uncertainty. The discharge and seismic panels come from a basin about 40 km away.
The full list, each limit with the check that would settle it, is the section "Open checks for the
December 2025 storm movie" in `docs/slope_hydromechanics.md`.

## dv/v figures

Four figures of the December 2025 drop in seismic velocity (dv/v) at Mount Rainier, in `dvv/`.
Each comes in a light and a dark version (`_light`, `_dark`), as a 300 dpi PNG with a transparent
background and as a vector PDF. Each is drawn at the size it should take on a 16:9 slide (12 in
wide; the map 6.4 in), so the text is 16–20 pt when the file is placed at 100 %.

| File | What it shows |
|---|---|
| `1_gtwy_storm` | Rain + snowmelt at GTWY and daily 2–4 Hz dv/v at GTWY, with Köpfli's model and its water-storage term. The 9–19 Dec mean is −2.4 %. |
| `2_six_stations` | dv/v at six stations as small multiples, each with its 9–19 Dec mean against 15–30 Nov. The other five stations are drawn in grey behind each panel. |
| `3_noise_lag` | GTWY: the 2–5 Hz noise peaks on 10 Dec at 12 times the November level; dv/v reaches its lowest value, −3.4 %, ten days later. |
| `4_station_map` | The six seismometers, the Puyallup gauge at Electron, the 11 Dec landslide and Mount Rainier on 3DEP terrain. |

The dv/v series, forcing and model fits are Manuela Köpfli's (UW; Köpfli & Denolle, submitted) and
are shown with her permission. Her data and the script that draws the figures are not in this
repository.

## Slides: the soil-moisture plan and its uncertainty

Twenty slides in `slides/`: the three state variables, the seven sensors and the depth each one
sees, the first sketch of the plan with its corrections, the proposed design (one model state, one
observation operator per sensor), how uncertainty-aware assimilation works, how poorly the
twin's uncertainty is calibrated today, a synthetic network design that adds the sensor networks
one at a time over the DA test zone and maps the variance each removes (GMT maps, slides 8–16), the
chain from a weather forecast through water and strength to a probability of failure, which
variables are Gaussian, a sketch of where a slope's memory lives after fires and earthquakes, and
what comes next. `slides/index.html` is the source; `slides/png/` holds 3840 × 2160 PNGs for
PowerPoint. Sources of every number are in `slides/README.md`. Once on `main`, the slides are also
served at <https://gaia-hazlab.github.io/gwl-space-time-smooth/talk/slides/>.

Produced with AI assistance (Claude Code).
