"""Hourly Richards columns and factor of safety on steep corridor cells, December 2025 storm.

For every 90 m corridor cell steeper than --min-slope: a 3 m soil-over-bedrock column
(src/models/slope_columns.py), Stage IV hourly precipitation from its 4.8 km pixel, PRISM daily
temperature to split rain from snow and PRISM daily PET for a Kristensen & Jensen ET sink, the
filter's analysis on 30 November as the starting state, and the Lu & Godt infinite-slope factor
of safety every hour (src/models/slope_stability.py).

    PYTHONPATH=. python scripts/run_storm_fs.py --every 1 --threads 16

Inputs: data/raw/stage4/ST4.*.01h.grib (scripts/fetch_stage4_hourly.py), soil_domain_90m.zarr,
terrain_slope_domain_90m.tif, prism_daily_2025-01_2026-06.zarr, and the cal2025_nosmap state.
Output: data/processed/storm_fs/<tag>/hourly.zarr (time, cell) and summary.json.

What is left out, so the map is read correctly: snowmelt (snow is withheld, not melted, and
rain on snowpack goes straight into the soil); lateral flow (vertical columns only, so hollows
are not wetter than spurs); a temperature lapse below PRISM's 4 km pixels; and any calibration of
strength parameters, which are placeholders on the command line. The change in FS through the
storm depends much less on those placeholders than FS itself does.

Produced with AI assistance (Claude Code)."""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd

BBOX = (-2000000.0, 2900000.0, -1925000.0, 2985000.0)
STATE = "data/processed/soil_state_enkf/cal2025_nosmap/state_daily.zarr"


def args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2025-12-01T00")
    ap.add_argument("--hours", type=int, default=360)
    ap.add_argument("--state-date", default="2025-11-30")
    ap.add_argument("--min-slope", type=float, default=25.0)
    ap.add_argument("--every", type=int, default=1, help="take every k-th steep cell")
    ap.add_argument("--max-cells", type=int, default=0)
    ap.add_argument("--chunk", type=int, default=4000)
    ap.add_argument("--threads", type=int, default=16)
    ap.add_argument("--phi", type=float, default=35.0, help="effective friction angle, deg")
    ap.add_argument("--c-eff", type=float, default=0.0, help="effective cohesion, Pa")
    ap.add_argument("--c-root", type=float, default=4000.0, help="root cohesion above --root-z, Pa")
    ap.add_argument("--root-z", type=float, default=1.0)
    ap.add_argument("--rock-ks", type=float, default=1e-7, help="bedrock Ks, m/s")
    ap.add_argument("--tag", default="dec2025")
    return ap.parse_args()


def steep_cells(a):
    import rasterio
    import xarray as xr
    with rasterio.open("data/processed/terrain_slope_domain_90m.tif") as r:
        slope = r.read(1).astype("float64")
        tr = r.transform
    rows, cols = np.indices(slope.shape)
    x = tr.c + (cols + 0.5) * tr.a
    y = tr.f + (rows + 0.5) * tr.e
    soil = xr.open_zarr("data/processed/soil_domain_90m.zarr", consolidated=False)
    assert np.allclose(soil.x.values, x[0]) and np.allclose(soil.y.values, y[:, 0])
    f = {v: soil[v].values.astype("float64") for v in
         ("theta_sat", "theta_fc", "theta_wp", "ksat", "soil_thickness_cm")}
    inside = (x >= BBOX[0]) & (x <= BBOX[2]) & (y >= BBOX[1]) & (y <= BBOX[3])
    ok = inside & (slope >= a.min_slope) & np.all([np.isfinite(v) for v in f.values()], 0)
    print(f"{int((ok & (f['soil_thickness_cm'] < 10)).sum())} steep cells with < 10 cm of soil "
          "(rock) left out", flush=True)
    ok &= f["soil_thickness_cm"] >= 10
    idx = np.flatnonzero(ok)[:: a.every]
    if a.max_cells:
        idx = idx[: a.max_cells]
    cells = pd.DataFrame(dict(x=x.ravel()[idx], y=y.ravel()[idx], slope=slope.ravel()[idx],
                              **{k: v.ravel()[idx] for k, v in f.items()}))
    return cells, int(ok.sum())


def stage4(cells, times):
    """Hourly precipitation (m/s), (ncell, nt), from the nearest Stage IV pixel."""
    import rasterio
    from rasterio.warp import transform as wtransform
    files = [Path(f"data/raw/stage4/ST4.{t:%Y%m%d%H}.01h.grib") for t in times]
    missing = [f.name for f in files if not f.exists()]
    if missing:
        raise SystemExit(f"{len(missing)} Stage IV files missing, first {missing[:3]}")
    with rasterio.open(files[0]) as r:
        xs, ys = wtransform("EPSG:5070", r.crs, cells.x.values, cells.y.values)
        rr, cc = rasterio.transform.rowcol(r.transform, xs, ys)
    rr, cc = np.asarray(rr), np.asarray(cc)
    r0, r1, c0, c1 = rr.min(), rr.max() + 1, cc.min(), cc.max() + 1
    out = np.empty((len(cells), len(files)))
    bad = 0
    for k, f in enumerate(files):
        with rasterio.open(f) as r:
            a = r.read(1, window=((r0, r1), (c0, c1))).astype("float64")
        v = a[rr - r0, cc - c0]
        m = (v < 0) | (v > 500)
        bad += int(m.sum())
        out[:, k] = np.where(m, 0.0, v) / 1000.0 / 3600.0
    return out, bad, int(len(np.unique(rr * 10000 + cc)))


def prism(cells, times):
    """Daily tmean (C) and PET (m/s) at the hours, from the nearest PRISM pixel. A PRISM day runs
    12 UTC to 12 UTC and is labelled by its first date."""
    import xarray as xr
    from rasterio.warp import transform as wtransform
    ds = xr.open_zarr("data/processed/prism_daily_2025-01_2026-06.zarr", consolidated=False)
    lon, lat = wtransform("EPSG:5070", "EPSG:4269", cells.x.values, cells.y.values)
    ix = np.abs(ds.x.values[None, :] - np.asarray(lon)[:, None]).argmin(1)
    iy = np.abs(ds.y.values[None, :] - np.asarray(lat)[:, None]).argmin(1)
    # hour ending t covers (t-1h, t]; its PRISM day starts at 12 UTC on or before t-1h
    days = (pd.DatetimeIndex(times) - pd.Timedelta(hours=13)).normalize()
    uday = days.unique()
    sub = ds.sel(time=uday)
    tm = sub.tmean_c.values[:, iy, ix]           # (nday, ncell)
    pe = sub.pet_mm.values[:, iy, ix]
    k = uday.get_indexer(days)
    return tm[k].T, np.maximum(pe[k].T, 0.0) / 1000.0 / 86400.0


def start_state(cells, date):
    import xarray as xr
    ds = xr.open_zarr(STATE, consolidated=False).sel(time=date)
    xi = xr.DataArray(cells.x.values, dims="c")
    yi = xr.DataArray(cells.y.values, dims="c")
    s = ds.sel(x=xi, y=yi, method="nearest")
    return s.theta_mean.values.astype("float64"), s.wt_depth_mean.values.astype("float64")


def main():
    a = args()
    os.environ.setdefault("NUMBA_NUM_THREADS", str(a.threads))
    from src.models.richards1d import RichardsColumns, VanGenuchten
    from src.models.root_uptake import ETModel
    from src.models.slope_columns import (BEDROCK, H_FC, H_WP, column_faces, column_parameters,
                                          initial_head, rain_fraction)
    from src.models.slope_stability import factor_of_safety

    t0 = time.time()
    out = Path("data/processed/storm_fs") / a.tag
    out.mkdir(parents=True, exist_ok=True)
    cells, n_steep = steep_cells(a)
    theta0, wt0 = start_state(cells, a.state_date)
    good = np.isfinite(theta0) & np.isfinite(wt0)
    n_nostate = int((~good).sum())
    cells, theta0, wt0 = cells[good].reset_index(drop=True), theta0[good], wt0[good]
    times = pd.date_range(pd.Timestamp(a.start) + pd.Timedelta(hours=1), periods=a.hours, freq="h")
    precip, bad, npix = stage4(cells, times)
    tmean, pet = prism(cells, times)
    rain = precip * rain_fraction(tmean)
    print(f"{len(cells)} cells of {n_steep} steeper than {a.min_slope} deg ({n_nostate} dropped: "
          f"no filter state); {npix} Stage IV "
          f"pixels; {bad} bad values set to 0; inputs in {time.time() - t0:.0f} s", flush=True)

    z = column_faces()
    zc = 0.5 * (z[:-1] + z[1:])
    dz = np.diff(z)
    rock = dict(BEDROCK, Ks=a.rock_ks)
    soil_depth = np.minimum(cells.soil_thickness_cm.values / 100.0, z[-1])
    t_edges = np.arange(a.hours + 1) * 3600.0
    n, nt = len(cells), a.hours
    keys = ("fs_min", "z_fs_min", "psi_base", "se_base", "psi_05", "infiltration", "runoff",
            "drainage", "et")
    res = {k: np.full((nt + 1, n), np.nan, dtype="float32") for k in keys}
    c_root = np.where(zc <= a.root_z, a.c_root, 0.0)
    et_model = ETModel(kind="kj", lai=3.0, root_depth=1.0, psi_fc=-H_FC, psi_wp=-H_WP)
    stats = dict(steps=0, rejected=0, picard=0)
    i05 = int(np.argmin(np.abs(zc - 0.5)))
    for s0 in range(0, n, a.chunk):
        sl = slice(s0, min(n, s0 + a.chunk))
        c = cells.iloc[sl]
        par, is_soil, _ = column_parameters(c.theta_sat.values, c.theta_fc.values,
                                            c.theta_wp.values, c.ksat.values, soil_depth[sl], zc,
                                            bedrock=rock)
        soil = VanGenuchten(**par)
        psi0 = initial_head(theta0[sl], wt0[sl], par, zc)
        col = RichardsColumns(z, soil, ncol=len(c), bottom="free", dt_max=3600.0)
        o = col.run(psi0, t_edges, rain[sl], dt0=60.0, out_times=t_edges, et=et_model, pet=pet[sl])
        for k in stats:
            stats[k] += col.stats[k]
        psi = o["psi"]                                        # (nt+1, nc, nz)
        th = soil.theta(psi)
        se = soil.Se(psi)
        fs = factor_of_safety(psi, th, se, dz, c.slope.values[None, :], a.phi, a.c_eff,
                              c_root, theta_s=par["theta_s"][None])
        fs = np.where(is_soil[None], fs, np.inf)
        k = np.argmin(fs, -1)
        res["fs_min"][:, sl] = np.take_along_axis(fs, k[..., None], -1)[..., 0]
        res["z_fs_min"][:, sl] = zc[k]
        kb = is_soil.sum(1) - 1                               # deepest soil cell
        r = np.arange(len(c))
        res["psi_base"][:, sl] = psi[:, r, kb]
        res["se_base"][:, sl] = se[:, r, kb]
        res["psi_05"][:, sl] = psi[:, :, i05]
        for key, name in (("infiltration", "infiltration"), ("runoff", "runoff"),
                          ("drainage", "drainage")):
            res[key][1:, sl] = o[name].T
        res["et"][1:, sl] = (o["transpiration"] + o["soil_evaporation"]
                             + o["surface_evaporation"]).T
        bal = np.abs(o["balance_error"]).max()
        print(f"  cells {sl.start}-{sl.stop}: {time.time() - t0:.0f} s, max hourly balance "
              f"error {bal:.1e} m", flush=True)

    import xarray as xr
    tax = pd.DatetimeIndex([pd.Timestamp(a.start)]).append(times)
    ds = xr.Dataset({k: (("time", "cell"), v) for k, v in res.items()},
                    coords=dict(time=tax, x=("cell", cells.x.values), y=("cell", cells.y.values),
                                slope=("cell", cells.slope.values),
                                soil_depth=("cell", soil_depth)))
    ds["precip"] = (("time", "cell"), np.vstack([np.zeros(n), precip.T * 3600.0]).astype("float32"))
    ds["rain"] = (("time", "cell"), np.vstack([np.zeros(n), rain.T * 3600.0]).astype("float32"))
    ds.attrs = dict(note="hourly; fluxes in m over the hour ending at time; FS minimum over the "
                         "soil, with its depth (m); psi_base, se_base at the deepest soil cell",
                    phi=a.phi, c_eff=a.c_eff, c_root=a.c_root, root_z=a.root_z,
                    bedrock=json.dumps(rock), produced_with="AI assistance (Claude Code)")
    ds.to_zarr(out / "hourly.zarr", mode="w")
    summary = dict(cells=n, steep_cells=n_steep, dropped_no_state=n_nostate, every=a.every, stage4_pixels=npix,
                   stage4_bad_values=bad, wall_s=round(time.time() - t0), solver=stats,
                   args=vars(a))
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
