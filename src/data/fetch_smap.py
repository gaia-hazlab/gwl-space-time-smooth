"""Fetch SMAP L3 enhanced soil moisture (SPL3SMP_E) → monthly θ over the pilot, on the SMAP grid.

SMAP (NASA, launched 2015) retrieves surface (0–5 cm) volumetric soil moisture from L-band
radiometry — a satellite **observation independent of the SOLUS texture and TerraClimate/PRISM
forcing** that drive our model. Comparing our θ to SMAP at **SMAP's native 9 km EASE-Grid 2.0
resolution** (upscale-then-compare, not downscaling SMAP to 90 m) is the honest independent
validation over the lowland pilot that SNOTEL could not give (SNOTEL sits only in the uplands,
and after bias-correction it became training data).

Access: NASA Earthdata via ``earthaccess`` (needs ~/.netrc with urs.earthdata.nasa.gov). Each
daily granule is a ~650 MB global HDF5, so we never download them — the EASE-Grid 2.0 (EPSG:6933)
pilot row/col window is fixed, so we lazily read just that hyperslab (AM ``soil_moisture`` +
PM ``soil_moisture_pm``) and average the month's overpasses to a monthly θ field.

Usage:
  python -m src.data.fetch_smap --start 2016-01 --end 2022-12 --max-per-month 6 \
      --output data/processed/smap_soil_moisture_monthly_puget.zarr
"""

from __future__ import annotations

import argparse
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr
from pyproj import Transformer

from src.data.preconditions import require_netrc

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

PUGET_BBOX_WGS84 = (-122.95, 47.05, -121.55, 48.15)
# EASE-Grid 2.0 global M09 (9 km) definition.
_CELL = 9008.055210146
_NC, _NR = 3856, 1624
_X0, _Y0 = -_NC / 2 * _CELL, _NR / 2 * _CELL
_GRP_VAR = {"Soil_Moisture_Retrieval_Data_AM": "soil_moisture",
            "Soil_Moisture_Retrieval_Data_PM": "soil_moisture_pm"}


def _ease_window(bbox):
    """Fixed EASE-Grid 2.0 M09 row/col window covering the WGS84 bbox."""
    tf = Transformer.from_crs("EPSG:4326", "EPSG:6933", always_xy=True)
    w, s, e, n = bbox
    xs, ys = tf.transform([w, e, w, e], [n, n, s, s])   # all four corners
    rows = [int((_Y0 - y) // _CELL) for y in ys]
    cols = [int((x - _X0) // _CELL) for x in xs]
    return min(rows), max(rows) + 1, min(cols), max(cols) + 1


def _grid_coords(r0, r1, c0, c1):
    """Projected (EPSG:6933) cell-centre x/y and geographic lat/lon for the window."""
    ys = _Y0 - (np.arange(r0, r1) + 0.5) * _CELL
    xs = _X0 + (np.arange(c0, c1) + 0.5) * _CELL
    xg, yg = np.meshgrid(xs, ys)
    inv = Transformer.from_crs("EPSG:6933", "EPSG:4326", always_xy=True)
    lon, lat = inv.transform(xg, yg)
    return xs, ys, lat, lon


def fetch_smap_monthly(bbox, start, end, max_per_month, output: Path) -> Path:
    require_netrc("urs.earthdata.nasa.gov", task="smap")
    import earthaccess
    import h5py

    # fsspec/HDF5-over-https is chatty and re-auths per open; quiet the logs and reuse a session.
    for noisy in ("fsspec", "earthaccess", "s3fs", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    earthaccess.login(strategy="netrc")
    r0, r1, c0, c1 = _ease_window(bbox)
    xs, ys, lat, lon = _grid_coords(r0, r1, c0, c1)
    ny, nx = r1 - r0, c1 - c0
    logger.info("Pilot EASE M09 window rows %d:%d cols %d:%d (%dx%d @ 9 km)", r0, r1, c0, c1, ny, nx)

    months = pd.period_range(start, end, freq="M")
    stack, times = [], []
    for m in months:
        t0 = m.to_timestamp().strftime("%Y-%m-%d")
        t1 = m.to_timestamp("M").strftime("%Y-%m-%d")
        granules = earthaccess.search_data(short_name="SPL3SMP_E", version="006",
                                           temporal=(t0, t1), bounding_box=bbox)
        if not granules:
            continue
        step = max(1, len(granules) // max_per_month)
        picked = granules[::step][:max_per_month]
        ssum = np.zeros((ny, nx)); scnt = np.zeros((ny, nx))
        handles = earthaccess.open(picked)              # one shared session for the month

        def _read(fh):
            """Read AM+PM pilot hyperslab from one granule → (values, valid-mask) sum/count."""
            out = np.zeros((ny, nx)); cnt = np.zeros((ny, nx))
            f = h5py.File(fh, "r")
            for grp, var in _GRP_VAR.items():
                sm = np.asarray(f[grp][var][r0:r1, c0:c1], dtype="float64")
                ok = (sm >= 0) & (sm <= 1)
                out[ok] += sm[ok]; cnt[ok] += 1
            return out, cnt

        # HDF5-over-https reads are network-bound, so read the month's granules concurrently.
        with ThreadPoolExecutor(max_workers=min(12, len(handles))) as ex:
            for fut in as_completed([ex.submit(_read, fh) for fh in handles]):
                try:
                    out, cnt = fut.result()
                    ssum += out; scnt += cnt
                except Exception as exc:  # transient network / granule read errors
                    logger.warning("  skip granule (%s)", str(exc)[:80])
        theta = np.where(scnt > 0, ssum / np.maximum(scnt, 1), np.nan)
        stack.append(theta.astype("float32")); times.append(m.to_timestamp())
        logger.info("  %s: %d granules, %d valid cells, mean θ=%.3f", m, len(picked),
                    int(np.isfinite(theta).sum()), float(np.nanmean(theta)))

    if not stack:
        raise SystemExit("no SMAP data retrieved for bbox/period.")
    ds = xr.Dataset(
        {"theta_smap": (("time", "y", "x"), np.stack(stack, 0)),
         "lat": (("y", "x"), lat.astype("float32")), "lon": (("y", "x"), lon.astype("float32"))},
        coords={"time": pd.DatetimeIndex(times), "y": ys, "x": xs},
    )
    ds["theta_smap"].attrs = {"units": "m3/m3", "long_name": "SMAP L3 enhanced surface soil moisture (0–5 cm)"}
    ds.attrs.update(source="SMAP SPL3SMP_E v006 (NASA NSIDC)", grid="EASE-Grid 2.0 M09 (EPSG:6933, 9 km)",
                    role="independent satellite θ for native-scale validation", crs="EPSG:6933")
    output = Path(output)
    if output.exists():
        import shutil
        shutil.rmtree(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    ds.to_zarr(output, mode="w", consolidated=True)
    logger.info("Wrote %s — %d months %s..%s, %dx%d @ 9 km", output, ds.time.size,
                str(ds.time.values[0])[:7], str(ds.time.values[-1])[:7], ny, nx)
    return output


# --- DAILY path (assimilation input) ----------------------------------------------------------------
# One granule = one day. AM (descending, ~06:00 local) and PM (ascending, ~18:00 local) retrievals are
# kept SEPARATE with their own retrieval_qual_flag (bit 0 clear = recommended quality) -- nothing is
# averaged or masked here, so the filter can choose. Values outside [0, 1] (fill -9999) become NaN.
# The grid stays NATIVE (EASE-Grid 2.0 M09, EPSG:6933): the observation operator must average the 90 m
# state over each 9 km footprint; resampling SMAP to 90 m would invent resolution that is not there.
_DAILY_VARS = {  # output name: (group, dataset)
    "theta_am": ("Soil_Moisture_Retrieval_Data_AM", "soil_moisture"),
    "qual_flag_am": ("Soil_Moisture_Retrieval_Data_AM", "retrieval_qual_flag"),
    "theta_error_am": ("Soil_Moisture_Retrieval_Data_AM", "soil_moisture_error"),
    "theta_pm": ("Soil_Moisture_Retrieval_Data_PM", "soil_moisture_pm"),
    "qual_flag_pm": ("Soil_Moisture_Retrieval_Data_PM", "retrieval_qual_flag_pm"),
    "theta_error_pm": ("Soil_Moisture_Retrieval_Data_PM", "soil_moisture_error_pm"),
}


def search_smap_daily(bbox, start, end, version="006"):
    """CMR granule search (public, no credentials). Returns (granules, {date: granule})."""
    import earthaccess

    gr = earthaccess.search_data(short_name="SPL3SMP_E", version=version, temporal=(start, end),
                                 bounding_box=tuple(bbox))
    by_day = {}
    for g in gr:
        d = pd.Timestamp(g["umm"]["TemporalExtent"]["RangeDateTime"]["BeginningDateTime"][:10])
        by_day.setdefault(d, g)          # first granule per day (one expected)
    return gr, by_day


def fetch_smap_daily(bbox, start, end, output: Path, version="006", workers=12) -> Path:
    require_netrc("urs.earthdata.nasa.gov", task="smap-daily")
    import earthaccess
    import h5py

    from src.config.domain import DOMAIN

    for noisy in ("fsspec", "earthaccess", "s3fs", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    r0, r1, c0, c1 = _ease_window(bbox)
    xs, ys, lat, lon = _grid_coords(r0, r1, c0, c1)
    ny, nx = r1 - r0, c1 - c0
    days = pd.date_range(start, end, freq="D")
    _, by_day = search_smap_daily(bbox, start, end, version)
    logger.info("SPL3SMP_E v%s: %d/%d days have a granule; window rows %d:%d cols %d:%d (%dx%d)",
                version, len(by_day), len(days), r0, r1, c0, c1, ny, nx)
    if not by_day:
        raise SystemExit(f"no SPL3SMP_E v{version} granules for {start}..{end}")
    earthaccess.login(strategy="netrc")

    arr = {k: np.full((len(days), ny, nx), np.nan, "float32") for k in _DAILY_VARS}
    read_ok = np.zeros(len(days), bool)
    todo = [(days.get_loc(d), g) for d, g in by_day.items() if d in days]
    handles = earthaccess.open([g for _, g in todo])

    def _read(i, fh):
        out = {}
        with h5py.File(fh, "r") as f:
            for k, (grp, var) in _DAILY_VARS.items():
                if var not in f[grp]:
                    continue
                a = np.asarray(f[grp][var][r0:r1, c0:c1], dtype="float64")
                if k.startswith("theta_am") or k.startswith("theta_pm"):
                    a = np.where((a >= 0) & (a <= 1), a, np.nan)
                elif k.startswith("theta_error"):
                    a = np.where(a >= 0, a, np.nan)
                else:                                     # uint16 flag; 65534 = fill
                    a = np.where(a < 65534, a, np.nan)
                out[k] = a
        return i, out

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_read, i, fh) for (i, _), fh in zip(todo, handles)]
        for n, fut in enumerate(as_completed(futs), 1):
            try:
                i, out = fut.result()
                for k, a in out.items():
                    arr[k][i] = a
                read_ok[i] = True
            except Exception as exc:          # recorded below as a missing day, not hidden
                logger.warning("  granule read failed (%s)", str(exc)[:100])
            if n % 30 == 0:
                logger.info("  %d/%d granules", n, len(futs))

    tf = Transformer.from_crs("EPSG:4326", DOMAIN.crs, always_xy=True)
    x5070, y5070 = tf.transform(lon, lat)
    ds = xr.Dataset(
        {k: (("time", "y", "x"), v) for k, v in arr.items()}
        | {"lat": (("y", "x"), lat.astype("float32")), "lon": (("y", "x"), lon.astype("float32")),
           "x_5070": (("y", "x"), x5070.astype("float32")),
           "y_5070": (("y", "x"), y5070.astype("float32")),
           "granule_read": (("time",), read_ok),
           "pixel_id": (("y", "x"), np.arange(ny * nx, dtype="int32").reshape(ny, nx))},
        coords={"time": days, "y": ys, "x": xs},
    )
    for k in ("theta_am", "theta_pm"):
        ds[k].attrs = {"units": "m3/m3", "long_name": f"SMAP L3E surface soil moisture 0-5 cm ({k[-2:].upper()})"}
    for k in ("theta_error_am", "theta_error_pm"):
        ds[k].attrs = {"units": "m3/m3", "long_name": "SMAP retrieval error estimate"}
    for k in ("qual_flag_am", "qual_flag_pm"):
        ds[k].attrs = {"long_name": "retrieval_qual_flag (bit 0 set = NOT recommended quality)"}
    ds.attrs.update(source=f"SMAP SPL3SMP_E v{version} (NASA NSIDC DAAC) via earthaccess",
                    grid="EASE-Grid 2.0 M09 native (EPSG:6933, 9.008 km)", crs="EPSG:6933",
                    window=f"rows {r0}:{r1} cols {c0}:{c1}", bbox_4326=str(tuple(bbox)),
                    note="AM/PM kept separate; QC flags carried, not applied; no regridding")
    output = Path(output)
    if output.exists():
        import shutil
        shutil.rmtree(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    enc = {k: {"dtype": "float32"} for k in ds.data_vars if ds[k].dtype.kind == "f"}
    ds.to_zarr(output, mode="w", consolidated=True, encoding=enc)
    write_pixel_id_raster(bbox)
    good = lambda t, q: np.isfinite(t) & np.isfinite(q) & (np.nan_to_num(q).astype(int) & 1 == 0)  # noqa
    logger.info("Wrote %s: %d days (%d granules read), AM recommended-quality cell-days %d, PM %d",
                output, len(days), int(read_ok.sum()),
                int(good(arr["theta_am"], arr["qual_flag_am"]).sum()),
                int(good(arr["theta_pm"], arr["qual_flag_pm"]).sum()))
    return output


def write_pixel_id_raster(bbox, out="data/processed/smap_ease9km_pixel_id_90m.tif"):
    """90 m DOMAIN raster: id of the EASE-2 M09 pixel containing each 90 m cell centre.

    id = row * nx + col within the staged SMAP window (the (y, x) order of the daily Zarr, whose
    ``pixel_id`` variable holds the same numbers); -1 = cell centre outside the window. The observation
    operator for SMAP pixel k is then the mean of the 90 m state over cells with id == k.
    """
    import rioxarray  # noqa: F401

    from src.config.domain import DOMAIN

    r0, r1, c0, c1 = _ease_window(bbox)
    nx = c1 - c0
    t = DOMAIN.template()
    xx, yy = np.meshgrid(t.x.values, t.y.values)
    ex, ey = Transformer.from_crs(DOMAIN.crs, "EPSG:6933", always_xy=True).transform(xx, yy)
    row = np.floor((_Y0 - ey) / _CELL).astype(int) - r0
    col = np.floor((ex - _X0) / _CELL).astype(int) - c0
    inside = (row >= 0) & (row < r1 - r0) & (col >= 0) & (col < nx)
    pid = np.where(inside, row * nx + col, -1).astype("int32")
    da = t.copy(data=pid).rename("smap_pixel_id").rio.write_nodata(-1)
    da.attrs.update(long_name="EASE-Grid 2.0 M09 pixel id (row*nx+col in SMAP window)",
                    window=f"rows {r0}:{r1} cols {c0}:{c1}", nodata=-1)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    da.rio.to_raster(out, compress="LZW", dtype="int32")
    logger.info("wrote %s: %d distinct SMAP pixels touch the grid, %d cells outside window",
                out, len(np.unique(pid[inside])), int((~inside).sum()))
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--bbox", type=float, nargs=4, metavar=("W", "S", "E", "N"), default=None,
                   help="default: legacy Puget bbox (monthly) / DOMAIN.bbox_4326 (--daily)")
    p.add_argument("--start", default="2016-01", help="YYYY-MM (monthly) or YYYY-MM-DD (--daily)")
    p.add_argument("--end", default="2022-12")
    p.add_argument("--max-per-month", type=int, default=6)
    p.add_argument("--daily", action="store_true", help="every daily granule, AM/PM + QC, native 9 km")
    p.add_argument("--version", default="006", help="SPL3SMP_E version (--daily)")
    p.add_argument("--workers", type=int, default=12)
    p.add_argument("--dry-run", action="store_true",
                   help="--daily: CMR search only (no credentials needed); report granule coverage")
    p.add_argument("--output", type=Path, default=None)
    p.add_argument("--pixel-id-only", action="store_true",
                   help="--daily: only write the 90 m SMAP pixel-id raster (no credentials needed)")
    args = p.parse_args()
    if args.daily:
        from src.config.domain import DOMAIN
        bbox = tuple(args.bbox) if args.bbox else DOMAIN.bbox_4326
        if args.pixel_id_only:
            write_pixel_id_raster(bbox)
            return
        if args.dry_run:
            gr, by_day = search_smap_daily(bbox, args.start, args.end, args.version)
            days = pd.date_range(args.start, args.end, freq="D")
            missing = [d.strftime("%Y-%m-%d") for d in days if d not in by_day]
            logger.info("dry run: %d granules, %d/%d days covered; window %s; missing days: %s",
                        len(gr), len(by_day), len(days), _ease_window(bbox), missing[:40])
            return
        fetch_smap_daily(bbox, args.start, args.end,
                         args.output or Path("data/processed/smap_l3e_daily_2025-09_2026-06.zarr"),
                         args.version, args.workers)
        return
    fetch_smap_monthly(tuple(args.bbox) if args.bbox else PUGET_BBOX_WGS84, args.start, args.end,
                       args.max_per_month,
                       args.output or Path("data/processed/smap_soil_moisture_monthly_puget.zarr"))


if __name__ == "__main__":
    main()
