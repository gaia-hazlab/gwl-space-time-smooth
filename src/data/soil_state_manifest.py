"""Manifest of the daily soil-state filter inputs, 2025-01-01..2026-06-30, on DOMAIN (v0.4).

Every number in the manifest is COMPUTED from the staged file when this runs (counts, spans, finite
fractions); only the source, known problems and rerun commands are written by hand. Missing products
are listed with status "pending" and the command that produces them -- never silently omitted.

Time-varying products were staged in two windows (2025-09-01..2026-06-30 first, then the
2025-01-01..2025-08-31 backfill) and joined with ``src.data.merge_time_windows``; each entry points at
the joined file when it exists and otherwise at the newest single-window file.

    pixi run python -m src.data.soil_state_manifest        # -> data/processed/soil_state_inputs.json
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

PROC = Path("data/processed")
OUT = PROC / "soil_state_inputs.json"
WINDOW = ("2025-01-01", "2026-06-30")
BACKFILL = ("2025-01-01", "2025-08-31")
FIRST = ("2025-09-01", "2026-06-30")
STATIC_TIFS = {
    "terrain_hand": ("terrain_hand_domain_90m.tif", "hand_m", "m", "pixi run 3dep-domain && pixi run terrain-domain"),
    "terrain_slope": ("terrain_slope_domain_90m.tif", "slope_deg", "degree", "pixi run terrain-domain"),
    "terrain_twi": ("terrain_twi_domain_90m.tif", "twi", "ln(m)", "pixi run terrain-domain"),
    "terrain_contrib_area": ("terrain_contrib_area_domain_90m.tif", "contrib_area", "m2", "pixi run terrain-domain"),
}


def _pick(*names):
    """First of ``names`` (under PROC) that exists, else the first one (reported as pending)."""
    for n in names:
        if (PROC / n).exists():
            return PROC / n
    return PROC / names[0]


def _raster(path):
    import rioxarray as rxr

    from src.config.domain import which_grid

    da = rxr.open_rasterio(path, masked=True).squeeze("band", drop=True)
    return {"grid": which_grid(da), "shape": list(da.shape), "crs": str(da.rio.crs),
            "finite_fraction": round(float(np.isfinite(da.values).mean()), 4)}


def _entry(path, **kw):
    p = Path(path)
    e = {"path": str(p), "status": "staged" if p.exists() else "pending"}
    if p.exists():
        e["size_mb"] = round(sum(f.stat().st_size for f in p.rglob("*")) / 1e6 if p.is_dir()
                             else p.stat().st_size / 1e6, 2)
    e.update(kw)
    return e


def build():
    import xarray as xr

    from src.config.domain import DOMAIN

    m = {"window": list(WINDOW), "grid": {"name": DOMAIN.name, "crs": DOMAIN.crs, "res_m": DOMAIN.res_m,
                                         "shape_rows_cols": list(DOMAIN.shape()),
                                         "bounds_5070": [float(v) for v in DOMAIN.bounds()],
                                         "bbox_4326": list(DOMAIN.bbox_4326)},
         "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
         "generated_by": "src/data/soil_state_manifest.py (staging done with AI assistance: Claude, "
                         "acting as the gaia Data Engineer agent)",
         "products": {}}
    P = m["products"]

    # --- grid + static -------------------------------------------------------------------------
    g = PROC / "domain_grid_90m.tif"
    P["domain_grid"] = _entry(g, variables=["domain (all-NaN template)"], source="src.config.domain.DOMAIN",
                              rerun="pixi run domain-grid", **(_raster(g) if g.exists() else {}))
    for k, (f, var, units, cmd) in STATIC_TIFS.items():
        p = PROC / f
        P[k] = _entry(p, variables=[var], units=units, rerun=cmd,
                      source="USGS 3DEP 10 m (py3dep.get_dem) -> global D8 routing at 10 m -> 90 m",
                      **(_raster(p) if p.exists() else {}))
    if (PROC / STATIC_TIFS["terrain_hand"][0]).exists():
        P["terrain_hand"]["problems"] = [
            "NaN where the D8 path ends in a pit rather than a stream (by design, not filled).",
            "HAND/slope are finite over open water (Puget Sound, lakes: DEM ~0 m, HAND 0, slope 0); "
            "a finite-HAND mask is NOT a land mask -- use the soil layers (NaN over water) for that."]
    s = PROC / "soil_domain_90m.zarr"
    if s.exists():
        ds = xr.open_zarr(s)
        wp, fc, sat = (ds[k].values for k in ("theta_wp", "theta_fc", "theta_sat"))
        ok = np.isfinite(wp) & np.isfinite(fc) & np.isfinite(sat)
        P["soil"] = _entry(
            s, variables=sorted(ds.data_vars),
            units={"theta_wp": "m3/m3", "theta_fc": "m3/m3", "theta_sat": "m3/m3", "ksat": "mm/h",
                   "root_depth_m": "m", "clay_pct": "%", "sand_pct": "%", "silt_pct": "%",
                   "om_pct": "%", "soc_pct": "%", "bulk_density_g_cm3": "g/cm3",
                   "soil_thickness_cm": "cm", "lithic_depth_cm": "cm"},
            shape=[int(ds.sizes["y"]), int(ds.sizes["x"])],
            finite_fraction=round(float(ok.mean()), 4),
            envelope_order_violations=int((~((wp < fc) & (fc < sat)))[ok].sum()),
            source="USDA-NRCS SOLUS100 COGs (storage.googleapis.com/solus100pub), 0-100 cm trapezoid "
                   "mean, Saxton & Rawls (2006) with OM = 1.724 x SOC",
            rerun="pixi run solus-domain",
            problems=["Zarr variables carry no units attrs; units listed here are from "
                      "src/models/soil_moisture.saxton_rawls_envelope.",
                      "NaN on ~8% of cells: mostly open water (62% of the NaN cells with finite HAND "
                      "lie below 150 m with slope 0) and glacier/rock above 1800 m (12%).",
                      "root_depth_m is clipped to [0.10, 2.0] m; where SOLUS thickness is missing it "
                      "falls back to 2.0 m (nan -> 200 cm before the min)."])
    else:
        P["soil"] = _entry(s, rerun="pixi run solus-domain")
    b = PROC / "baseline_wt_domain_90m.zarr"
    P["baseline_water_table"] = _entry(
        b, rerun="pixi run baseline-wt-domain",
        problems=[] if b.exists() else [
            "NOT built: its input data/processed/nwis_sites_clean.parquet does not exist. That file "
            "comes from the CONUS chain `pixi run data && pixi run qc` (or `python -m "
            "src.data.download_nwis --states WA` then `python -m src.data.qc_nwis --states WA`), "
            "which pulls per-site field measurements statewide from api.waterdata.usgs.gov. "
            "Anonymous access was rate-limited (429, Retry-After 1963 s) after ~110 requests on "
            "2026-12-03; set USGS_API_KEY first. The last CONUS log records 77 WA level records "
            "over 76,060 WA sites, so that pull should be checked before it is trusted."])

    # --- forcing ---------------------------------------------------------------------------------
    f = _pick("prism_daily_2025-01_2026-06.zarr", "prism_daily_2025-09_2026-06.zarr")
    cmd_f = ("pixi run python -m src.data.fetch_prism_daily --start 2025-01-01 --end 2025-08-31 "
             "--out data/processed/prism_daily_2025-01_2025-08.zarr && pixi run python -m "
             "src.data.merge_time_windows zarr data/processed/prism_daily_2025-01_2025-08.zarr "
             "data/processed/prism_daily_2025-09_2026-06.zarr "
             "--out data/processed/prism_daily_2025-01_2026-06.zarr   (the second input comes from "
             "`... fetch_prism_daily --start 2025-09-01 --end 2026-06-30 "
             "--out data/processed/prism_daily_2025-09_2026-06.zarr`)")
    if f.exists():
        ds = xr.open_zarr(f)
        t = pd.DatetimeIndex(ds.time.values)
        nan_day = int(np.isnan(ds.precip_mm.isel(time=0).values).sum())
        P["forcing_prism_daily"] = _entry(
            f, variables=sorted(ds.data_vars),
            units={k: ds[k].attrs.get("units", {"tmax_c": "degC", "tmin_c": "degC"}.get(k))
                   for k in ds.data_vars},
            time_span=[str(t[0].date()), str(t[-1].date())], n_days=len(t),
            n_missing_days=int(len(pd.date_range(*WINDOW)) - len(t)),
            grid=f"native PRISM 2.5 arc-min (~4 km), NAD83 lon/lat, {ds.sizes['y']} x {ds.sizes['x']}",
            source=ds.attrs.get("source"),
            rerun=cmd_f,
            problems=[
                f"{nan_day} PRISM no-data cells per day (fixed mask, same every day).",
                "PET is Hargreaves-Samani (FAO-56 Eq. 52) from tmax/tmin/tmean, NOT Hamon: no Hamon "
                "implementation exists in src/ or old/; the repo replaced Hamon with HS "
                "(src/data/fetch_prism_monthly.py docstring) and the twin consumes this pet_mm.",
                "NOT regridded to 90 m: consumers call reproject_match on the 4 km field (as "
                "notebooks/make_twin_gif.py does). A 90 m daily cube is "
                f"{len(t)} x 1890 x 1567 float32 = {len(t) * 1890 * 1567 * 4 / 1e9:.1f} GB per variable, "
                "over the 15 GB per-product limit for 5 variables.",
                "Recent months may still be PRISM provisional and can be revised (spring 2026 files "
                "show release numbers 7-8)."])
    else:
        P["forcing_prism_daily"] = _entry(f, rerun=cmd_f)

    # --- in-situ soil moisture ------------------------------------------------------------------
    i = PROC / "insitu_sm_daily_per_depth.parquet"
    if i.exists():
        d = pd.read_parquet(i)
        ok = d[d.qc_ok]
        per = ok.groupby("station").size()
        P["insitu_soil_moisture_daily"] = _entry(
            i, variables=list(d.columns),
            units={"theta_m3m3": "m3/m3", "theta_inst_m3m3": "m3/m3", "depth_m": "m (positive down)",
                   "depth_in": "inch (negative down, AWDB convention)", "soil_temp_c": "degC",
                   "x_5070": "m EPSG:5070", "y_5070": "m EPSG:5070", "elev_m": "m"},
            time_span=[str(d.date.min().date()), str(d.date.max().date())],
            n_rows=len(d), n_stations=int(d.station.nunique()),
            n_stations_with_qc_ok_data=int(len(per)),
            n_station_depths=int(d.groupby(["station", "depth_m"]).ngroups),
            n_qc_ok_station_depth_days=int(len(ok)),
            networks=d.groupby("network").station.nunique().to_dict(),
            qc_flag_counts=d.qc_flag.value_counts().to_dict(),
            per_station_qc_ok_days=per.to_dict(),
            source="USDA NRCS AWDB REST (SMV daily mean; SMS instantaneous fallback; STV soil temp) "
                   "+ NOAA USCRN CRND0103",
            rerun="pixi run python -m src.data.fetch_insitu_sm --per-depth --start 2025-01-01 "
                  "--end 2026-06-30   (one fetch over the whole window, so the flatline run test is "
                  "not cut at a window boundary)",
            problems=[
                "No SCAN or SNOWLITE station with soil moisture lies in DOMAIN.bbox_4326; only SNOTEL.",
                "No USCRN station lies in the bbox (nearest: Darrington 21 NNE at 48.54 N, north of "
                "the 48.321 N edge).",
                "Meadows Pass (897:WA:SNTL) has soil-moisture data only from 2026-07-28, after the "
                "window; Sasse Ridge (734:WA:SNTL) returned no SMS/SMV values in 2025-2026.",
                "QC is flagged, not applied: use qc_ok. frozen = daily mean soil temperature <= 0 C at "
                "that depth; flatline = >= 14 identical consecutive daily values.",
                "AWDB returns soil temperature in degF regardless of unitSystem; converted here. "
                "src/data/fetch_snotel.py compares STO to 0.0 as if degC, so its frozen mask fires "
                "only below about -18 C (not fixed there; monthly path not used by this staging).",
                "fetch_snotel.CANDIDATE_DEPTHS_IN misses real sensors (-24 in Sasse Ridge, -32 in "
                "Cayuse Pass); the per-depth path reads depths from station metadata instead.",
                "Point sensors at 1,268-1,603 m elevation; none in the lowland."])
    else:
        P["insitu_soil_moisture_daily"] = _entry(i)

    # --- wells ---------------------------------------------------------------------------------
    w = _pick(f"nwis_dtw_domain_{WINDOW[0]}_{WINDOW[1]}.parquet",
              f"nwis_dtw_domain_{FIRST[0]}_{FIRST[1]}.parquet")
    cmd_w = ("pixi run python -m src.data.download_nwis_domain --window 2025-09-01 2026-06-30 && "
             "pixi run python -m src.data.download_nwis_domain --window 2025-01-01 2025-08-31 && "
             "pixi run python -m src.data.merge_time_windows parquet "
             "data/processed/nwis_dtw_domain_2025-01-01_2025-08-31.parquet "
             "data/processed/nwis_dtw_domain_2025-09-01_2026-06-30.parquet "
             "--out data/processed/nwis_dtw_domain_2025-01-01_2026-06-30.parquet "
             "--dedupe-on monitoring_location_id datetime parameter_code obs_type")
    if w.exists():
        d = pd.read_parquet(w)
        bt = d.groupby("obs_type").agg(sites=("site_no", "nunique"), rows=("dtw_m", "size"))
        P["wells_dtw"] = _entry(
            w, variables=list(d.columns),
            units={"dtw_m": "m below land surface, positive down", "x_5070": "m EPSG:5070",
                   "well_depth_m": "m", "land_surface_alt_m": "m NAVD88", "alt_accuracy_m": "m"},
            time_span=[str(d.datetime.min()), str(d.datetime.max())],
            n_rows=len(d), n_sites=int(d.site_no.nunique()),
            by_obs_type={k: {"sites": int(v.sites), "rows": int(v.rows)} for k, v in bt.iterrows()},
            n_sites_both_types=int((d.groupby("site_no").obs_type.nunique() > 1).sum()),
            n_sites_with_well_depth=int(d.groupby("site_no").well_depth_m.first().notna().sum()),
            qc_flag_counts=d.qc_flag.value_counts().to_dict(),
            approval_status_counts=d.approval_status.fillna("none").value_counts().to_dict(),
            source="USGS Water Data OGC API (api.waterdata.usgs.gov/ogcapi/v0): field-measurements "
                   "72019/62611 + continuous 62611 (15-min -> daily mean) + monitoring-locations",
            rerun=cmd_w,
            problems=[
                "Continuous recorders report 62611 (level above NAVD88); dtw = NAVD88 land-surface "
                "altitude - level. The altitude error (alt_accuracy_m) is a per-site BIAS in dtw, "
                "not random noise; treat it as such in R.",
                "Continuous rows are daily means of 15-min data, with the day in fixed UTC-8 and the "
                "timestamp set to 12:00 PST; n_raw, dtw_min_m and dtw_max_m are kept.",
                "Most continuous values in the window are USGS Provisional (see approval_status).",
                "Disturbed field readings (pumping, recently pumped, ...) are kept with qc_flag "
                "disturbed_qualifier, not dropped."])
    else:
        P["wells_dtw"] = _entry(w, rerun=cmd_w)

    # --- SMAP -----------------------------------------------------------------------------------
    sm = _pick("smap_l3e_daily_2025-01_2026-06.zarr", "smap_l3e_daily_2025-09_2026-06.zarr")
    cmd_s = ("pixi run python -m src.data.fetch_smap --daily --start 2025-09-01 --end 2026-06-30 "
             "--output data/processed/smap_l3e_daily_2025-09_2026-06.zarr && "
             "pixi run python -m src.data.fetch_smap --daily --start 2025-01-01 --end 2025-08-31 "
             "--output data/processed/smap_l3e_daily_2025-01_2025-08.zarr && "
             "pixi run python -m src.data.merge_time_windows zarr "
             "data/processed/smap_l3e_daily_2025-01_2025-08.zarr "
             "data/processed/smap_l3e_daily_2025-09_2026-06.zarr "
             "--out data/processed/smap_l3e_daily_2025-01_2026-06.zarr")
    if sm.exists():
        ds = xr.open_zarr(sm)
        q = lambda t, f: np.isfinite(ds[t].values) & ((np.nan_to_num(ds[f].values).astype(int) & 1) == 0)  # noqa
        P["smap_l3e_daily"] = _entry(
            sm, variables=sorted(ds.data_vars),
            units={"theta_am": "m3/m3", "theta_pm": "m3/m3", "theta_error_am": "m3/m3",
                   "theta_error_pm": "m3/m3"},
            time_span=[str(pd.Timestamp(ds.time.values[0]).date()),
                       str(pd.Timestamp(ds.time.values[-1]).date())],
            n_days=int(ds.sizes["time"]), n_granules_read=int(ds.granule_read.values.sum()),
            grid=ds.attrs.get("grid"), shape=[int(ds.sizes["y"]), int(ds.sizes["x"])],
            recommended_quality_cell_days={"am": int(q("theta_am", "qual_flag_am").sum()),
                                           "pm": int(q("theta_pm", "qual_flag_pm").sum())},
            source=ds.attrs.get("source"), rerun=cmd_s,
            problems=["Native 9 km EASE-Grid 2.0; the observation operator must average the 90 m "
                      "state over each footprint. Not regridded on purpose."])
    else:
        P["smap_l3e_daily"] = _entry(
            sm, rerun=cmd_s, source="NASA NSIDC SPL3SMP_E v006 via earthaccess",
            problems=["NOT fetched: ~/.netrc exists but has no 'machine urs.earthdata.nasa.gov' "
                      "entry (checked by src.data.preconditions.require_netrc on 2026-12-03). Code is "
                      "ready; a credential-free CMR dry run found 303 granules covering 303/303 days "
                      "(`... fetch_smap --daily --dry-run --start 2025-09-01 --end 2026-06-30`)."])

    # --- lithology (static) -------------------------------------------------------------------
    lt = PROC / "lithology_domain_90m.tif"
    cmd_l = ("pixi run python -m src.data.prepare_dnr_geology --gdb "
             "data/raw/geology/extracted/WGS_100K_SURFACE_GEOLOGY.gdb --output "
             "data/raw/geology/wa_dnr_geol.gpkg && pixi run python -m src.data.rasterize_geology "
             "--geology data/raw/geology/wa_dnr_geol.gpkg --crosswalk "
             "data/processed/lithology_crosswalk.json --like data/processed/domain_grid_90m.tif "
             "--output data/processed/lithology_domain_90m.tif")
    lsrc = ("WA DNR 1:100,000 surface geology (ger_portal_surface_geology_100k.zip, Last-Modified "
            "2026-02-19, sha256 ec94811c...a8a7), SURFACE_100K_MAP_UNIT joined to SURFACE_100K_DMU")
    if lt.exists():
        import rasterio

        with rasterio.open(lt) as r:
            a = r.read(1)
            from src.config.domain import DOMAIN as _D
            grid = _D.name if (r.shape == _D.shape() and
                               all(abs(u - v) <= 1.0 for u, v in zip(r.bounds, _D.bounds()))) else "unknown"
            lnd = r.nodata
        classes = {"0": "unconsolidated", "1": "fractured_bedrock", "2": "young_volcanic", "3": "crbg"}
        P["lithology"] = _entry(
            lt, source=lsrc, crosswalk="data/processed/lithology_crosswalk.json", grid=grid,
            shape=list(a.shape), crs="EPSG:5070", dtype=str(a.dtype), classes=classes,
            nodata=int(lnd) if lnd is not None else None,
            class_fraction_of_grid={k: round(float((a == int(k)).mean()), 4)
                                    for k in [*classes, "255"]},
            rerun=cmd_l,
            notes=[
                "Crosswalk is rule-based on the DNR unit code and PROVISIONAL: not reviewed by a "
                "geologist. Age-split decisions are listed in the crosswalk under _age_split_decisions.",
                "Nodata is water and glacier ice left unmapped on purpose (wtr, ice), plus cells no "
                "polygon covers.",
                "Pixel-centre rasterization at 90 m from 1:100,000 polygons; contacts carry the map's "
                "own location error (often hundreds of metres).",
                "Mount Rainier and Glacier Peak lahars and pyroclastic-flow deposits are class 0, not "
                "2; Ellensburg Fm sediments are class 1, not 3; Pliocene intrusives are class 1.",
                "Source legend text MAP_UNIT_100K_SYMBOL is wrong for some units (Qgo labelled "
                "'Mesozoic metavolcanic rocks'); the crosswalk keys on MAP_UNIT_100K instead.",
                "GAIA lithology STAC (fetch_gaia.fetch_lithology) returned HTTP 404 on 2026-12-03; "
                "this is the local rasterize_geology product.",
                "Staged with AI assistance (Claude, acting as the gaia Data Engineer agent)."])
    else:
        P["lithology"] = _entry(lt, source=lsrc, crosswalk="data/processed/lithology_crosswalk.json",
                                rerun=cmd_l)

    tmp = OUT.with_name(OUT.name + ".tmp")
    tmp.write_text(json.dumps(m, indent=2, default=str) + "\n")
    tmp.replace(OUT)
    return m


if __name__ == "__main__":
    m = build()
    for k, v in m["products"].items():
        print(f"{k:28s} {v['status']:8s} {v['path']}")
