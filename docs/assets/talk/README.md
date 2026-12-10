# Talk movies and figures

Movies and figures for the AGU talk on the soil-state twin (10 December 2026). They are copies of
files in `data/processed/talk/`, which is not tracked.

To download a file, open its raw link, for example
<https://github.com/gaia-hazlab/gwl-space-time-smooth/raw/main/docs/assets/talk/storm_movie_12fps.mp4>.

## Movies

Every frame is drawn at slide size: 13.3334 × 7.5 in at 144 dpi, which is 1920 × 1080 (13.33 in
would truncate to an odd 1919 px, which the H.264 encoder rejects). A font size in the scripts is
therefore the size the text has on a 16:9 slide, and no text is under 14 pt. The
files were redrawn on 2026-12-07 with this rule; the content is that of the 2026-12-05 versions.

| File | Length | What it shows |
|---|---|---|
| `storm_movie_12fps.mp4` | 30 s | The December 2025 storm, one frame per hour from 1 to 16 December. Left: Stage IV hourly rain on the 3DEP terrain of the Rainier-Tacoma corridor. Right: a ridge-to-channel section through the WA DNR landslide report of 11 December 2025 (Green River box), with saturation, pore-water pressure and factor of safety in the Richards columns. Bottom: rain at the slide, Puyallup River discharge at Electron (USGS 12092000) and 2-8 Hz seismic power at CC.PR03. The version to use in a talk. |
| `storm_movie.mp4` | 15 s | The same movie at 24 frames per second. |
| `da_movie.mp4` | 15 s | The ensemble Kalman filter correcting the water table in the synthetic twin experiment of `tests/test_soil_state_enkf.py`: truth, open-loop mean and filter mean, 24 members at a cell with no sensor, and the RMSE at cells without a sensor. No real data. |

Scripts: `scripts/talk/make_storm_movie.py` (run `talk_green_lat30`, from
`scripts/run_storm_lateral.py --profile-through`), `scripts/talk/make_da_movie.py` and
`scripts/talk/prep_rain_dem.py`. The storm movie is one storm in one box; the limits of that run
are in `docs/slope_hydromechanics.md`.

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
filter's uncertainty is calibrated today, a synthetic network design that adds the sensor networks
one at a time over the DA test zone and maps the variance each removes (GMT maps, slides 8–16), the
chain from a weather forecast through water and strength to a probability of failure, which
variables are Gaussian, a sketch of where a slope's memory lives after fires and earthquakes, and
what comes next. `slides/index.html` is the source; `slides/png/` holds 3840 × 2160 PNGs for
PowerPoint. Sources of every number are in `slides/README.md`. Once on `main`, the slides are also
served at <https://gaia-hazlab.github.io/gwl-space-time-smooth/talk/slides/>.

Produced with AI assistance (Claude Code).
