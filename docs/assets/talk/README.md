# Talk movies

Movies for the AGU talk on the soil-state twin (10 December 2026). They are copies of files in
`data/processed/talk/`, which is not tracked.

Every frame is drawn at slide size: 13.33 × 7.5 in at 144 dpi, which is 1920 × 1080. A font size in
the scripts is therefore the size the text has on a 16:9 slide, and no text is under 14 pt. The
files were redrawn on 2026-12-07 with this rule; the content is that of the 2026-12-05 versions.

To download a file, open its raw link, for example
<https://github.com/gaia-hazlab/gwl-space-time-smooth/raw/main/docs/assets/talk/storm_movie_12fps.mp4>.

| File | Length | What it shows |
|---|---|---|
| `storm_movie_12fps.mp4` | 30 s | The December 2025 storm, one frame per hour from 1 to 16 December. Left: Stage IV hourly rain on the 3DEP terrain of the Rainier-Tacoma corridor. Right: a ridge-to-channel section through the WA DNR landslide report of 11 December 2025 (Green River box), with saturation, pore-water pressure and factor of safety in the Richards columns. Bottom: rain at the slide, Puyallup River discharge at Electron (USGS 12092000) and 2-8 Hz seismic power at CC.PR03. The version to use in a talk. |
| `storm_movie.mp4` | 15 s | The same movie at 24 frames per second. |
| `da_movie.mp4` | 15 s | The ensemble Kalman filter correcting the water table in the synthetic twin experiment of `tests/test_soil_state_enkf.py`: truth, open-loop mean and filter mean, 24 members at a cell with no sensor, and the RMSE at cells without a sensor. No real data. |

Scripts: `scripts/talk/make_storm_movie.py` (run `talk_green_lat30`, from
`scripts/run_storm_lateral.py --profile-through`), `scripts/talk/make_da_movie.py` and
`scripts/talk/prep_rain_dem.py`. The storm movie is one storm in one box; the limits of that run
are in `docs/slope_hydromechanics.md`.

Produced with AI assistance (Claude Code).
