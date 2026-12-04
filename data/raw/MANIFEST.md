# Data Manifest

Record of all downloaded datasets with provenance. Update after each download.

## USGS NWIS Groundwater Levels

| Field | Value |
|-------|-------|
| Source | USGS NWIS Web Services via `dataretrieval` Python package |
| URL | `https://waterservices.usgs.gov/nwis/gwlevels/` |
| Query | All CONUS states, site type GW, 2000-01-01 to present |
| Download date | _pending_ |
| Script | `src/data/download_nwis.py` |
| Raw location | `data/raw/nwis/` |
| Checksum | See `data/raw/nwis/download_log.json` |
| Notes | State-by-state download with checkpointing |

## Comparison / Physics Prior Datasets

### Ma 2025 — HydroGEN Ensemble WTD

| Field | Value |
|-------|-------|
| Source | Princeton HydroGEN via `hf_hydrodata` Python package |
| Reference | Ma et al. (2025), *ERL* |
| URL | `https://hydrogen.princeton.edu` |
| Dataset name | `ma_2025` |
| Variables | `water_table_depth` (median, 50th pct.), `wtd_uncertainty` (ensemble spread) |
| Native grid | CONUS2, LCC 24.14 m, delivered as WGS84 mosaic |
| Raw files | `data/comparison/WT2-ma_wtd_50.tif`, `data/comparison/wtd_uncertainty_mosaic_wgs84.tif` |
| Retrieval script | `1-HydroGEN Retrieval.ipynb` (in notebooks/; uses `hf_hydrodata`) |
| Alignment script | `src/features/align_hydrogen.py` — reprojects to EPSG:5070, 1 km |
| Aligned outputs | `data/processed/hydrogen_wtd_prior_1km.tif`, `data/processed/hydrogen_wtd_uncertainty_1km.tif` |
| Role in model | Physics prior WTE(x,y) for EDK baseline; σ_physics uncertainty layer |
| Notes | DTW sign: positive = below surface. WTE_prior = DEM − Ma2025_DTW. Uncertainty is ensemble spread (confirm IQR vs σ in notebooks/02_hydrogen_eda.ipynb) |

## Terrain

### 3DEP 10 m DEM

| Field | Value |
|-------|-------|
| Source | USGS 3D Elevation Program (3DEP) via OpenTopography API |
| API | `py3dep.get_map("DEM", geometry, resolution=10)` |
| Coverage | PNW pilot: WA + OR bbox (WGS84: -124.9, 42.0, -116.5, 49.0) |
| Native CRS | EPSG:4269 (NAD83 geographic) |
| Download script | `src/data/download_3dep.py` |
| Raw output | `data/raw/dem/3dep_10m_5070.tif` — 10 m EPSG:5070 |
| Derived output | `data/raw/dem/3dep_1km_5070.tif` — resampled 1 km |
| Terrain products | `data/processed/terrain_{hand,twi,slope,contrib_area}_1km.tif` |
| Compute script | `src/features/compute_terrain.py` |
| Notes | Replaces MERIT Hydro. HAND=0 in valley floors; critical for liquefaction-model inputs. |

## Soil Properties

### SOLUS100

| Field | Value |
|-------|-------|
| Source | USDA/NRCS SOLUS100 — 100m EPSG:5070 soil properties |
| Variables | clay_0_5cm_mean, ksat_0_5cm_mean, phh2o_0_5cm_mean, bdod_0_5cm_mean |
| Access | Anonymous read from s3://cresst via odc.stac + pystac_client |
| STAC catalog | gaia-hazlab/solus-stac |
| Coverage | PNW pilot bbox (loaded on demand; no local raw copy) |
| Fetch script | `src/data/fetch_gaia.py solus` |
| Processed output | `data/processed/solus100_pnw.zarr` (clay_pct, ksat_cm_hr, ph, bulk_density) |

## Climate Indices

### PRISM Monthly Precipitation

| Field | Value |
|-------|-------|
| Source | PRISM Climate Group via prism-stac (s3://cresst/prism-stac) |
| Variables | ppt (mm/month) |
| Period | 2000-01-01 to present |
| Native resolution | 4 km |
| Fetch script | `src/data/fetch_gaia.py prism` |
| Processed outputs | `data/processed/prism_monthly_pnw.zarr`, `prism_mean_annual_ppt_pnw.tif` |

### PDO Index (Pacific Decadal Oscillation)

| Field | Value |
|-------|-------|
| Source | NOAA PSL (Physical Sciences Laboratory) |
| URL | https://psl.noaa.gov/data/timeseries/monthly/PDO/ |
| Format | CSV (~10 kB), monthly 1900-present |
| Fetch script | `src/data/fetch_climate.py pdo` |
| Output | `data/raw/climate/pdo_monthly.csv` |

### SNODAS Snow Water Equivalent

| Field | Value |
|-------|-------|
| Source | NSIDC SNODAS G02158 |
| Variables | Monthly mean SWE (mm) |
| Period | 2003-10-01 to present |
| Coverage | PNW pilot bbox |
| Fetch script | `src/data/fetch_climate.py swe` |
| Output | `data/raw/climate/snodas_swe_monthly_pnw.zarr` |

### SPI-3 (3-month Standardized Precipitation Index)

| Field | Value |
|-------|-------|
| Source | Derived from PRISM monthly ppt |
| Method | 3-month rolling sum → per-cell empirical CDF → norm.ppf() standardization |
| Compute script | `src/data/fetch_climate.py spi3` |
| Output | `data/processed/spi3_monthly_pnw.zarr` — (time, y, x) 1 km EPSG:5070 |

## Geology

### WA DNR 1:100,000 surface geology (lithology layer)

| Field | Value |
|-------|-------|
| Source | Washington Geological Survey (WA DNR), 1:100,000 surface geology, GeMS-style geodatabase `WGS_100K_SURFACE_GEOLOGY.gdb` |
| URL | `https://fortress.wa.gov/dnr/geologydata/publications/data_download/ger_portal_surface_geology_100k.zip` |
| Download date | 2026-12-03 (server Last-Modified 2026-02-19, 68,833,022 bytes) |
| Checksum | sha256 `ec94811c50d80e8bba70a50564e98f023503065f72eaa18d4c21ed477e10a8a7` (zip) |
| Raw location | `data/raw/geology/ger_portal_surface_geology_100k.zip`, unpacked in `data/raw/geology/extracted/` |
| Layers used | `SURFACE_100K_MAP_UNIT` (polygons, EPSG:2927) joined to `SURFACE_100K_DMU` on `MAP_UNIT_100K_QUAD_UNIT` = `DMU_FEATURE_QUAD_UNIT`. `superceded_100k_2025.gdb` is not used. |
| Prep script | `src/data/prepare_dnr_geology.py` writes `data/raw/geology/wa_dnr_geol.gpkg` (domain bbox + 2 km, EPSG:5070; 9,546 polygons, 448 unit codes; sha256 `a92ab5b2...6d095689`) |
| Crosswalk | `data/processed/lithology_crosswalk.json`, keyed on `MAP_UNIT_100K`. Rule-based and provisional; needs a geologist's review. |
| Rasterize | `python -m src.data.rasterize_geology --geology data/raw/geology/wa_dnr_geol.gpkg --crosswalk data/processed/lithology_crosswalk.json --like data/processed/domain_grid_90m.tif --output data/processed/lithology_domain_90m.tif` (pixel-centre rule) |
| Output | `data/processed/lithology_domain_90m.tif`, uint8, classes 0 unconsolidated / 1 fractured_bedrock / 2 young_volcanic / 3 crbg, nodata 255, grid western-cascades-v0.4 |
| Notes | This release has no `LITHOLOGY` field, so the starter crosswalk did not apply. The legend text `MAP_UNIT_100K_SYMBOL` is wrong for some units (457 of 478 `Qgo` outwash polygons in the domain read "Mesozoic metavolcanic rocks"); the crosswalk ignores it. Water (`wtr`) and glacier ice (`ice`) stay nodata on purpose: 8.07% of the grid. One Port Townsend polygon (`Qc(o)?`) has no DMU row. The GAIA lithology STAC catalog returned HTTP 404 on 2026-12-03. Downloaded, staged and documented with AI assistance (Claude, acting as the gaia Data Engineer agent). |

## Soil-state filter inputs, daily, 2025-01-01 to 2026-06-30

The time-varying inputs were first staged for 2025-09-01..2026-06-30 and extended back to 2025-01-01 on 2026-12-03 to cover the 2025 floods. Each backfill was fetched as its own window and joined with `src/data/merge_time_windows.py`, which refuses mismatched coordinates, variables or columns. Product details, counts and known problems live in `data/processed/soil_state_inputs.json` (regenerate with `src/data/soil_state_manifest.py`). Staged with AI assistance (Claude, acting as the gaia Data Engineer agent).

| Product | Source | Windows fetched (2026-12-03) | Joined file | Notes |
|---------|--------|------------------------------|-------------|-------|
| PRISM daily ppt/tmean/tmax/tmin + Hargreaves-Samani PET | PRISM web service, `https://services.nacse.org/prism/data/get/us/4km/{elem}/{yyyymmdd}`; daily grids cached in `data/raw/prism_daily/` | 2025-01-01..2025-08-31 (`prism_daily_2025-01_2025-08.zarr`) + 2025-09-01..2026-06-30 | `data/processed/prism_daily_2025-01_2026-06.zarr`, 546 days, none missing | 25 no-data cells per day; recent months can still be revised by PRISM |
| In-situ soil moisture per depth | USDA NRCS AWDB REST (SNOTEL); no USCRN or SCAN station in the domain | refetched in one pass, 2025-01-01..2026-06-30 | `data/processed/insitu_sm_daily_per_depth.parquet`, 11,466 rows, 5 stations, 21 station-depths | 3 stations have QC-ok data; AWDB no longer returns 2 values present in the earlier fetch |
| NWIS depth to water | USGS Water Data OGC API (`api.waterdata.usgs.gov/ogcapi/v0`), anonymous, rate-limited (429) | 2025-01-01..2025-08-31 + 2025-09-01..2026-06-30, request cache in `data/raw/nwis_domain/window_*` | `data/processed/nwis_dtw_domain_2025-01-01_2026-06-30.parquet`, 21,312 rows, 129 sites | 121 of 129 wells are in south Seattle to Kent; one well lies in the Rainier-Tacoma corridor |
| SMAP L3E daily | NASA NSIDC SPL3SMP_E v006 via earthaccess (Earthdata login from `~/.netrc`) | 2025-01-01..2025-08-31 (`smap_l3e_daily_2025-01_2025-08.zarr`) + 2025-09-01..2026-06-30 | `data/processed/smap_l3e_daily_2025-01_2026-06.zarr`, 546 days, 545 granules | No granule for 2025-03-18; no recommended-quality retrieval over the Rainier-Tacoma corridor on any day |

## Covariates (deferred)

| Dataset | Source | Resolution | Status | Notes |
|---------|--------|-----------|--------|-------|
| Stage IV radar-gauge precip | NWS / CPC | 4 km hourly | Deferred | AR event capture; pending intercomparison |
| PANGA GPS VLM | geodesy.unr.edu | ~40 PNW stations | Deferred | Coastal boundary condition (Stage 4) |
| GRACE-FO TWSA | JPL PO.DAAC | 0.5° monthly | Deferred | Long-term storage trends (Priority 3) |
| NHDPlus streams | USGS | Vector | Deferred | Stream network for HAND validation |
