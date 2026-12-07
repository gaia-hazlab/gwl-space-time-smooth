# dv/v data feasibility: Rainier-Tacoma corridor, Sept 2025 to Jun 2026

Written 2026-12-06 with AI assistance (Claude, acting as a workflow subagent). Nothing was committed and no tracked file was edited. No credential file was read. Every network check used a public, unauthenticated request.

Tags: **[checked]** means measured or queried in this session. **[assumed]** means an estimate or an inference I did not test.

## Bottom line

1. **The data are open.** UW and CC waveforms for December 2025 come from the public EarthScope FDSN dataselect service without credentials [checked]. The `s3_auth` route for UW in `src/data/fetch_seismic.py` is not needed for this demo. The UW Q-sites and most GS/NP strong-motion sites return 404 [checked].
2. **In the box plus 10 km, 83 stations have open data on at least 2 of 3 probe dates** (2025-09-15, 2025-12-10, 2026-03-15, one hour each) [checked]. 51 have velocity sensors: CC 32, UW 18, PB 1. 32 are accelerometers (UW 30, NP 2).
3. **December 2025 is already partly on disk.** `~/seis-hydro-2-sed/notebooks/data/fdsn_cache/` holds 3-component BH data for 29 CC stations plus UW.BHW (HH), daily files from 2025-12-01 to 2025-12-23, 9.3 GB in total [checked]. That covers the 8-12 Dec storm but leaves too little pre-storm time for a stable reference.
4. **Compute is small and download is not.** The full window for the velocity set costs about 43 CPU-hours, roughly 1 h of wall time on this machine, but means about 290 GB of miniSEED. `/home` has only 36 GB free (98 % full) [checked]. The pipeline has to stream: download a day, correlate it, keep the correlations, delete the raw data. Or it can stage on `/` (139 GB free).
5. **The seismic stations and the wells sit in different places.** The Rainier CC stations lie 52-96 km from the nearest well with a continuous 2025-26 record. All 59 continuous wells are in the Tukwila-Renton-Seattle lowland, at the north edge of the buffer [checked]. Only lowland accelerometers sit within 10 km of them: UW.WILA 1.1 km, UW.MPL 3.9 km, NP.7030 4.9 km, UW.NMDY 7.6 km, UW.KNEL 9.7 km, UW.HICC 9.8 km. Some unprobed buffer stations sit even closer (see table 1c).
6. **The old dataset `~/FORECASTING_DV/DVV-90-DAY-2.0-4.0/` cannot serve the corridor.** Its northernmost station is at 44.0° N. It can serve a Los Angeles basin second demo, with a limit on the wells (section 4).
7. **`data/processed/dvv_summary.json` is synthetic** [checked]. `old/notebooks/make_dvv_figures.py` writes it: panel 1 uses the real station inventory, and panels 2-4 run on "a controlled synthetic with a known imposed dv/v". `docs/twin/sensors.qmd` lists dv/v as "synthetic and closed-loop only". The 74 stations are a real inventory count. The dv/v values are not measurements.

## 1. Stations

Source: EarthScope fdsnws-station, `level=channel`, channels `BH?,HH?,EH?,EN?,HN?`, lat 46.24-47.84, lon -123.14 to -120.92, epochs overlapping 2025-09-01 to 2026-01-31 [checked]. The query returned 1,049 channel rows. Each station's distance to the corridor box was computed in EPSG:5070, and stations more than 30 km out were dropped. The full 202-station table was a scratch file and is not in the repo. To rebuild it, rerun this query, project the stations to EPSG:5070, keep those within 30 km of the box, and add the well and gauge distances defined below.

| Network | In box | Buffer (0-30 km) |
|---|---|---|
| CC | 33 (+ C0.PALI, a duplicate code for CC.PALI) | 0 |
| UW | 44 | 95 |
| NP | 4 | 11 |
| GS | 1 | 12 |
| PB | 1 (B941, borehole) | 0 |

Distances (km):
- `well_shallow` is the nearest well in `data/processed/well_baseline_corridor/wells.parquet` flagged `shallow` (1,917 wells no deeper than 30 m). Most have one reading.
- `well_cont` is the nearest of the 59 wells with `continuous_daily_mean` records in `nwis_dtw_domain_2025-09-01_2026-06-30.parquet`.
- `gauge` is the nearest of the 11 USGS discharge gauges in `usgs_discharge_daily_corridor_2025-01_2026-06.parquet`. Coordinates came from the NWIS site service.

`open` counts how many of the three one-hour dataselect probes returned data.

### 1a. Velocity sensors, in box or within 10 km, open data

| Station | Lat | Lon | Channels | sps | open | well_shallow | well_cont | gauge (site) |
|---|---|---|---|---|---|---|---|---|
| CC.ARAT | 46.79 | -121.85 | BHENZ | 50 | 2/3 | 5.2 | 80.7 | 18.2 (12082500) |
| CC.CARB | 46.99 | -122.01 | BHENZ | 50 | 3/3 | 3.6 | 56.0 | 4.9 (12094000) |
| CC.COPP | 46.80 | -121.83 | BHENZ | 50 | 3/3 | 5.4 | 80.5 | 19.7 (12092000) |
| CC.CRBN | 46.99 | -121.96 | BHENZ | 50 | 2/3 | 5.7 | 57.2 | 7.0 (12094000) |
| CC.CRYS | 46.93 | -121.50 | HHENZ | 100 | 3/3 | 25.0 | 81.5 | 36.2 (12097850) |
| CC.ELBE | 46.77 | -122.19 | BHENZ | 50 | 3/3 | 1.5 | 77.7 | 8.5 (12082500) |
| CC.GNOB | 46.79 | -121.91 | BHENZ | 50 | 3/3 | 4.9 | 78.6 | 13.8 (12082500) |
| CC.GRWR | 47.11 | -121.61 | HHENZ | 100 | 3/3 | 3.4 | 61.5 | 19.1 (12097850) |
| CC.GTWY | 46.74 | -121.92 | BHENZ | 50 | 3/3 | 1.7 | 84.2 | 12.9 (12082500) |
| CC.KAUT | 46.73 | -121.86 | BHENZ | 50 | 3/3 | 3.8 | 86.7 | 17.5 (12082500) |
| CC.KAVK | 46.76 | -122.04 | BHENZ | 50 | 3/3 | 1.1 | 79.8 | 3.6 (12082500) |
| CC.LONR | 47.01 | -121.67 | BHENZ | 50 | 2/3 | 10.4 | 66.4 | 20.8 (12097850) |
| CC.MILD | 46.81 | -121.78 | BHENZ | 50 | 3/3 | 7.2 | 81.1 | 22.5 (12092000) |
| CC.OBSR | 46.90 | -121.82 | BHENZ | 50 | 3/3 | 11.9 | 70.7 | 16.8 (12092000) |
| CC.OPCH | 46.73 | -121.57 | BHENZ | 50 | 2/3 | 18.8 | 96.1 | 39.4 (12082500) |
| CC.PALI | 47.08 | -121.71 | BHENZ | 50 | 2/3 | 9.2 | 58.9 | 13.8 (12097850) |
| CC.PANH | 46.86 | -121.64 | BHENZ | 50 | 2/3 | 18.0 | 81.2 | 30.5 (12092000) |
| CC.PARA | 46.79 | -121.74 | BHENZ | 50 | 3/3 | 7.0 | 84.4 | 25.9 (12092000) |
| CC.PR01 | 46.91 | -122.04 | BHENZ | 50 | 3/3 | 12.2 | 63.6 | **0.7** (12092000) |
| CC.PR02 | 46.92 | -122.05 | BHENZ | 50 | 3/3 | 11.4 | 62.6 | 1.9 (12092000) |
| CC.PR03 | 46.90 | -122.03 | BHENZ | 50 | 3/3 | 12.9 | 64.5 | **0.2** (12092000) |
| CC.PR04 | 46.93 | -121.99 | BHENZ | 50 | 3/3 | 10.2 | 62.6 | 4.6 (12092000) |
| CC.PR05 | 46.84 | -121.95 | BHENZ | 50 | 3/3 | 9.6 | 72.8 | 9.5 (12092000) |
| CC.RUSH | 46.90 | -121.94 | BHENZ | 50 | 3/3 | 14.1 | 66.4 | 6.9 (12092000) |
| CC.SIFT | 46.87 | -121.95 | BHENZ | 50 | 3/3 | 12.2 | 70.0 | 7.5 (12092000) |
| CC.STYX | 46.96 | -122.08 | BHENZ | 50 | 3/3 | 7.7 | 57.1 | 7.5 (12092000) |
| CC.SUNT | 47.04 | -121.60 | BHENZ, HHENZ | 50/100 | 3/3 | 11.5 | 67.9 | 23.3 (12097850) |
| CC.TABR | 46.80 | -121.85 | BHENZ | 50 | 3/3 | 6.6 | 79.2 | 18.0 (12092000) |
| CC.TAVI | 46.80 | -121.88 | BHENZ | 50 | 3/3 | 6.1 | 79.2 | 16.0 (12082500) |
| CC.TRON | 47.00 | -122.17 | BHENZ | 50 | 3/3 | 1.4 | 52.3 | 5.3 (12093500) |
| CC.VOIT | 46.97 | -121.98 | BHENZ | 50 | 3/3 | 6.5 | 58.8 | 7.8 (12094000) |
| CC.WOW | 46.78 | -121.89 | BHENZ | 50 | 2/3 | 4.7 | 80.8 | 15.5 (12082500) |
| PB.B941 | 46.99 | -122.22 | EH12Z | 100 | 3/3 | 0.8 | 53.3 | 5.9 (12093500) |
| UW.FMW | 46.94 | -121.67 | HHENZ | 100 | 3/3 | 12.8 | 72.4 | 26.9 (12097850) |
| UW.GSM | 47.20 | -121.80 | EHZ, ENENZ | 100 | 3/3 | 4.6 | 44.5 | 8.0 (12097850) |
| UW.LACKA | 46.85 | -122.49 | ENENZ, HHENZ | 100 | 3/3 | 2.3 | 70.7 | 29.7 (12093500) |
| UW.LO2 | 46.75 | -121.81 | EHZ | 100 | 3/3 | 0.5 | 85.9 | 21.0 (12082500) |
| UW.LON | 46.75 | -121.81 | ENENZ, HHENZ | 100 | 3/3 | 0.5 | 85.9 | 21.0 (12082500) |
| UW.MAPLE | 47.29 | -122.67 | ENENZ, HHENZ | 100 | 2/3 (Dec 10 had a gap) | 2.5 | 36.3 | 27.0 (12102078) |
| UW.MEW | 47.20 | -122.65 | ENENZ, HHENZ | 100 | 3/3 | 6.1 | 42.6 | 23.3 (12102078) |
| UW.MNRL | 46.65 | -122.33 | ENENZ, HHENZ | 100 | 3/3 | 14.5 | 90.6 | 22.0 (12082500) |
| UW.PCFR | 46.99 | -122.44 | EHZ, ENENZ | 100 | 3/3 | 0.2 | 55.0 | 18.7 (12093500) |
| UW.RATT | 47.43 | -121.80 | ENENZ, HHENZ | 100 | 3/3 | 4.8 | 33.2 | 25.6 (12108500) |
| UW.RCM | 46.84 | -121.73 | HHENZ | 100 | 3/3 | 11.5 | 79.9 | 24.3 (12092000) |
| UW.RCS | 46.87 | -121.73 | EHZ | 100 | 3/3 | 14.9 | 76.5 | 23.5 (12092000) |
| UW.RER | 46.82 | -121.84 | HHENZ | 100 | 3/3 | 7.9 | 78.0 | 17.5 (12092000) |
| UW.STAR | 46.85 | -121.79 | EHENZ | 100 | 3/3 | 11.4 | 76.3 | 19.4 (12092000) |
| UW.STOR | 47.19 | -121.99 | ENENZ, HHENZ | 100 | 3/3 | 1.2 | 36.3 | 9.6 (12095000) |
| UW.VVHS | 47.42 | -122.46 | EHZ, ENENZ | 100 | 3/3 | 12.7 | 14.4 | 25.0 (12100490) |
| UW.WATCH | 46.57 | -121.99 | ENENZ, HHENZ | 100 | 3/3 | 20.5 | 101.2 | 21.5 (12082500) |
| UW.YELM | 46.94 | -122.59 | ENENZ, HHENZ | 100 | 3/3 | 7.5 | 64.2 | 31.3 (12093500) |

UW.GSM, LO2, PCFR, RCS and VVHS have only a vertical short-period channel. Their colocated EN accelerometers could supply horizontals. CC.LONR appears to have replaced CC.LONE: LONE returned data only on 2025-09-15, and LONR from 2025-10-02 onward.

Six Rainier stations have channel epochs that start in September or October 2025: CRYS 09-11, GRWR 09-09, SUNT 09-10, LONE 09-09, LONR 10-02, PALI 09-17. This query cannot tell whether these are new sites or re-epoched ones. In either case, a pre-window reference period may not be available for them [assumed].

### 1b. Accelerometers (HN/EN), in box or within 10 km, open data

UW.BLDG (0.9 km from gauge 12100490), BRAV, BRPT, CDMR, COOM, CUBS, DUPO, ELW (EN), GHW (EN), HAWK, HICC, HOMA, KNEL (EN), LION, MAC, MPL (EN), NBND, NMDY, PAYL, PEAT, PURDY, QDNP (2/3), RAW (EN), SACA, SPFR, TAPPS, TEHA, UPL, UPS, WILA; NP.7030, NP.7044. HN is 200 sps and EN is 100 sps, three components.

**Not open (404 on all three dates):** UW.QCMM, QDLP, QHRH, QJEA, QKEV, QKSO, QMAC, QMAP, QMLO, QNPB, QSKT, QTKM, QTNB; NP.2130, 2164, 2189, 7046; GS.TFD; and C0.PALI under the C0 code. UW.TBPA returned data on 1 of 3 dates.

### 1c. Stations closest to the continuous 2025-26 wells

| Station | Type | Distance to continuous well (km) | Probed? |
|---|---|---|---|
| UW.BNG | HN | 0.21 | no (buffer, 14.9 km out) |
| UW.KCAM | HN | 0.23 | no |
| GS.SOC3 | HN | 0.24 | no (GS mostly 404) |
| UW.SLA | HN | 0.51 | no |
| UW.GTWN | EN | 0.54 | no |
| UW.BSFP | EN | 0.72 | no |
| UW.WILA | HN | 1.07 | yes, 3/3 |
| UW.MPL | EN | 3.88 | yes, 3/3 |
| NP.7030 | HN | 4.94 | yes, 3/3 |
| UW.SP2 | HH + EN | 4.53 | no |
| UW.NMDY | HN | 7.64 | yes, 3/3 |

If the AGU figure needs wells next to dv/v, it has to be a Duwamish/Renton lowland panel built on accelerometers (plus UW.SP2 HH), separate from the Rainier/Puyallup panel. Accelerometer self-noise at 2-8 Hz in an urban setting may be acceptable for coda dv/v, but I did not test that [assumed].

## 2. Waveform access without credentials

EarthScope FDSN dataselect, 2025-12-10 00:00-01:00 UTC [checked]:

| Request | HTTP | Bytes | Time | Decoded |
|---|---|---|---|---|
| UW.LON..HHZ | 200 | 459,264 | 2.2 s | 360,001 samples at 100 Hz, Steim2 |
| UW.STOR..HHZ | 200 | 400,896 | 1.1 s | 360,001 samples at 100 Hz |
| CC.PR03..BHZ | 200 | 269,824 | 2.2 s | 180,001 samples at 50 Hz |
| CC.CRBN..BHZ | 200 | 201,728 | 1.0 s | 180,001 samples at 50 Hz |
| UW.QKEV HNZ | 404 | 360 | 0.7 s | none |

Full day, three components, 2025-12-10 [checked]:

| Request | Size | Time | Rate |
|---|---|---|---|
| CC.PR03 BH? | 26.2 MB | 1.8 s | 14.5 MB/s |
| UW.LON HH? | 52.4 MB | 4.1 s | 12.8 MB/s |
| UW.WILA HN? | 79.7 MB | 3.5 s | 22.6 MB/s |

Mean size per channel-hour over the probes [checked]: BH 179 KB, HH 397 KB, EH 658 KB, EN 400 KB, HN 1,006 KB.

The fdsnws-availability service returned "This service has been retired" [checked], so continuity over the full window is known only from three one-hour samples per station. A per-day pass will be needed to map gaps.

## 3. Compute and download

### Benchmark [checked]

The benchmark ran on one core with the repo's own `src/models/dvv.py` (`preprocess`, `stretching_dvv`) plus NoisePy-style 30-min windowed FFT correlation. Input was the real UW.LON HHZ hour, tiled to one day at 100 sps and decimated to 50 sps. Per station-day with 3 components:

| Step | Time |
|---|---|
| miniSEED decode (obspy) | 0.30 s |
| `dvv.preprocess` (detrend, bandpass 1-10 Hz, running-abs-mean, whitening) | 5.63 s |
| 6 correlations (3 auto + 3 cross-component), 48 windows | 0.92 s |
| stretching, 2 bands × 6 correlations | 0.15 s |
| **total** | **about 7 s** |

Preprocessing dominates. I scaled by sampling rate: BH at 50 sps is cheaper, and HN at 200 sps is taken as about 14 s [assumed]. An inter-station pair-day reuses the spectra and is taken as about 1 s [assumed, scaled from the correlation step]. 4-8 Hz needs at least 20 sps after decimation, which every channel above supports.

Pairs among the 51 open velocity stations [checked]: 7 within 2 km, 41 within 5 km, 151 within 10 km, 375 within 20 km. For all 83 open stations: 203 within 10 km.

Machine [checked]: 48 cores, 376 GB RAM; `/home` 36 GB free of 1.6 TB, `/` 139 GB free.

### Scenarios

Download sizes use the measured per-channel rates. Wall time assumes 40 worker cores and a download that runs at either one stream (15 MB/s, measured) or 4-8 parallel streams (60 MB/s, assumed; EarthScope rate limits were not tested).

| Scenario | Stations | Days | Download | CPU-h | Compute wall | Download wall (15 / 60 MB/s) |
|---|---|---|---|---|---|---|
| S0: December demo from the seis-hydro-2-sed cache | 29 CC + UW.BHW | 23 (Dec 1-23) | 0 | about 1.3 + pairs | minutes | 0 |
| S1: storm, velocity set, single-station + pairs ≤10 km | 51 | 92 (Nov 1 - Jan 31) | about 88 GB (minus 9 GB cached) | about 13 | under 30 min | 1.6 h / 0.4 h |
| S2: full filter window, velocity set | 51 | 303 (Sep 1 - Jun 30) | about 289 GB | about 43 | about 1-1.5 h | 5.3 h / 1.3 h |
| S3: S2 plus accelerometers | 83 | 303 | about 910 GB | about 85 | about 2-3 h | 17 h / 4.2 h |
| S4: S2 plus a reference year (Sep 2024 - Aug 2025) | 51 | 668 | about 580 GB | about 86 | about 2-3 h | 11 h / 2.7 h |

Daily stacks hold 6 correlations × 3,001 lags (±30 s at 50 sps) in float32, about 72 KB per station-day, or 1.1 GB for S2. Hourly substacks for the storm cost 24 times that, about 26 GB for S2. Disk, not CPU, sets the design: with 36 GB free on `/home`, raw data must be streamed and deleted, or staged on `/`.

### Software

- **NoisePy** [checked]: conda env `~/miniconda3/envs/noisepy1` (Python 3.8.16) has `noisepy-seis` 0.5.13, installed editable from `~/NoisePy` (HEAD `1184c96`). `noisepy.seis` imports and exposes `noise_module`, `cross_correlate`, `stack`, `stores` and `scedc_s3store`. `~/NoisePy` requires Python 3.8-3.10, so it will not go into the repo's pixi env as is [checked from `pyproject.toml`]. I did not run an end-to-end NoisePy job, check its FDSN store against EarthScope, or check its single-station cross-component option.
- **Repo `dvv.py`** [checked]: it runs in pixi (obspy 1.5.0, seisfetch 0.2.0 present). `cross_correlate` correlates a whole trace in one `fftconvolve`, with no windowing or stacking, and `DEFAULT_BANDS` stops at 2-4 Hz. A real run needs windowed stacking and a 4-8 Hz band added [checked by reading the code].

## 4. Existing data

### `~/seis-hydro-2-sed` [checked]

- `notebooks/data/fdsn_cache/`, 9.3 GB: `CC.<sta>.STAR.BHQ.<yyyymmdd>.pad600s.mseed` (BHQ = BH?, three components, each file one day plus 600 s padding at both ends). There are 29 CC stations (ARAT, CARB, COPP, CRBN, ELBE, GNOB, GTWY, KAUT, KAVK, LONR, MILD, OBSR, OPCH, PALI, PANH, PARA, PR01-PR05, RUSH, SIFT, STYX, TABR, TAVI, TRON, VOIT, WOW) plus UW.BHW (HH?), 2025-12-01 to 2025-12-23. Most stations have 23 files. KAUT has 14, and PR02 ends on 12-21. 2025-12-11 is missing for some stations (ARAT, CRBN).
- `notebooks/data/results/`: per-station band-limited seismic power ("river proxy") time series at 5-min sampling with gauge discharge, e.g. `CC.PR03_2.0-8.0Hz_timeseries.csv`, 6,624 rows from 2025-12-01, plus `fit_parameters.csv`. These are not correlations.
- No cross-correlations or dv/v are stored there.

The 2-8 Hz river power at PR01-PR05 matters for dv/v. River noise during the 8-12 Dec floods changes the noise source in the same band we would read as vadose dv/v. That is the source-change confounder of #248, and these power series are a ready covariate or QC mask [assumed as to their effect size].

### `~/FORECASTING_DV/DVV-90-DAY-2.0-4.0/` [checked]

674 CSVs with columns `DATE,DVV,CC`, daily samples of 90-day stacks at 2-4 Hz, 94 MB. Values such as -0.396 suggest DVV is in percent [assumed]. Coordinates came from fdsnws-station. 4 CI stations (COO, CPP, DRC, JRC) did not resolve.

| Network | Stations | First | Last | Median days |
|---|---|---|---|---|
| CI | 288 | 1999-07-20 | 2021-02-18 | 4,610 |
| TA | 56 | 2004-05-10 | 2018-11-02 | 583 |
| XE | 51 | 2005-05-22 | 2007-09-23 | 411 |
| BK | 47 | 2000-09-03 | 2021-01-01 | 3,722 |
| TO | 44 | 2013-12-12 | 2015-10-12 | 615 |
| NN | 30 | 2000-08-18 | 2021-01-01 | 1,675 |
| NC | 27 | 2000-01-01 | 2021-01-01 | 4,190 |
| AZ | 20 | 2000-01-01 | 2020-12-14 | 3,603 |
| YN | 20 | 2011-11-08 | 2020-12-14 | 1,751 |
| XD, XQ | 15 each | 2007-2013 | | |
| PY 14, YU 13, 8E 11, NP 8, BC 5, IM 3, SB 2, G/II/SN/US/YB 1 each | | | | |

Station span: latitude 31.9-44.0° N, longitude -124.5 to -114.1. There are no WA stations and no UW or CC stations. Stations with data, by year: 93 in 1999, 278 in 2005, 410 in 2015 (the peak), 253 in 2021.

**LA basin (lat 33.6-34.3, lon -118.7 to -117.6):** 43 CI stations, 40 of them with at least 2,000 days. Most run 1999/2000 to 2021-02-18, for example RPV, STS, USC, RUS, LCG, WLT, OLI, LAF, LGB, LTP, DLA, BRE, SMF2 and WTT/WTT2. These probably include the basin stations of Clements & Denolle (2018, GRL, doi:10.1029/2018GL077706), which is in `docs/references.bib` as `clements2018tracking`. Which stations that paper used was not checked against the paper.

**Wells for an LA fallback [checked against NWIS, partial]:** USGS daily-value groundwater-level series in that box number only 5 site IDs. They form one nested well at Santa Monica (34.028, -118.468), 2020-01-09 to 2022-01-23, about 2 km from CI.SMF2. That overlaps the dv/v record only from 2020-01 to 2021-02. NWIS has 22 field-visit wells with at least 40 readings over their whole record. I did not check where the 2018 paper's well data came from; it may have used non-USGS water-district records [assumed]. The 90-day stacking smooths out storm-scale signals, so this dataset suits a multi-year groundwater demo, not a storm one.

## Recommendation for the AGU demo

1. Start from S0. Correlate the cached 29 CC stations for December, then backfill 2025-11-01 to 11-30 and 2025-12-24 to 2026-01-31 for the same stations from open FDSN (about 30 GB for CC BH). Use single-station cross-component correlations at 2-4 and 4-8 Hz, with the 7 pairs within 2 km as a check. Compute takes well under an hour.
2. In parallel, run S1 on the six lowland accelerometers near the continuous wells (WILA, MPL, NP.7030, NMDY, KNEL, HICC) plus unprobed BNG, KCAM, GTWN, BSFP and SP2. This is the only place where dv/v and a measured water table overlap in 2025-26. Download is about 2.4 GB per station-month for HN [checked rate].
3. Mask or regress out the river-power covariate at PR01-PR05 before reading storm dv/v as soil moisture.
4. Treat FORECASTING_DV LA basin data as a separate multi-year panel, not as part of the corridor filter.

## Files

These working files stayed in the authoring session's scratch folder and were not committed. Sections 1-4 give the queries and steps to rebuild them.

- `stations_corridor.csv`: all 202 stations, box plus 30 km (section 1)
- `probe.txt`: dataselect probe results (the `open` column of section 1)
- `forecasting_dv_coverage.csv`: old dataset coverage with coordinates (section 4)
- scripts `stations.py`, `probe.sh`, `bench.py` and `fdv.py`
