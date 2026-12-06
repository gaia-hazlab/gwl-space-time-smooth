"""Richards columns with lateral saturated flow, every 90 m cell of a box, December 2025 storm.

Same columns, forcing, start and strength as scripts/run_storm_fs.py, but every cell of the box
is a column (not only the steep ones), and perched water on the soil-bedrock contact moves
downslope between columns every hour (src/models/lateral_flow.py). --no-lateral runs the same
cells as independent vertical columns, for comparison.

Routing: the 10 m 3DEP DEM averaged to the 90 m grid over the box, depressions filled (richdem,
epsilon), D8 steepest descent. Cells with a contributing area of 1 km2 or more (the twin's channel
threshold, from terrain_contrib_area_domain_90m.tif) are channels: they export what drains
into them. Water routed off the box, or into a cell with no soil data (glacier, lake), leaves.
Cells with under 10 cm of soil get a 10 cm column, so the routing has no holes.

    PYTHONPATH=. python scripts/run_storm_lateral.py --box -1955000 2930000 -1940000 2945000

Produced with AI assistance (Claude Code)."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
from run_storm_fs import prism, stage4, start_state  # noqa: E402

DEM_10M = "data/raw/dem/3dep_10m_domain_5070.tif"


def args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--box", type=float, nargs=4, default=[-1955000, 2930000, -1940000, 2945000])
    ap.add_argument("--start", default="2025-12-01T00")
    ap.add_argument("--hours", type=int, default=360)
    ap.add_argument("--state-date", default="2025-11-30")
    ap.add_argument("--threads", type=int, default=16)
    ap.add_argument("--phi", type=float, default=35.0)
    ap.add_argument("--c-eff", type=float, default=0.0)
    ap.add_argument("--c-root", type=float, default=4000.0)
    ap.add_argument("--root-z", type=float, default=1.0)
    ap.add_argument("--rock-ks", type=float, default=1e-7)
    ap.add_argument("--anisotropy", type=float, default=1.0)
    ap.add_argument("--air-entry", type=float, default=-0.02,
                    help="air-entry head h_e (m) of the Ippisch et al. (2006) van Genuchten-Mualem "
                         "modification; 0 = unmodified (runs before 2026-12-05)")
    ap.add_argument("--channel-area", type=float, default=1.0e6)
    ap.add_argument("--no-lateral", action="store_true")
    ap.add_argument("--tag", default=None)
    ap.add_argument("--profile-through", type=float, nargs=2, default=None, metavar=("X", "Y"),
                    help="save full pressure-head profiles along the D8 flow path through this "
                         "point: up the steepest-area donors to the ridge, down to the channel")
    ap.add_argument("--strength", nargs="*", default=[],
                    help="extra strength sets phi:c_eff_Pa:c_root_Pa, each saved as a row of "
                         "fs_min_set (cheap: FS is recomputed from the same water state)")
    return ap.parse_args()


def box_grid(box):
    """Cells of the 90 m domain grid inside the box, with soil, slope, contributing area and
    a filled 90 m DEM."""
    import rasterio
    import richdem as rd
    import xarray as xr
    from rasterio.enums import Resampling
    from rasterio.windows import from_bounds
    x0, y0, x1, y1 = box
    with rasterio.open("data/processed/terrain_slope_domain_90m.tif") as r:
        tr = r.transform
        c0 = int(round((x0 - tr.c) / 90.0)); c1 = int(round((x1 - tr.c) / 90.0))
        r0 = int(round((tr.f - y1) / 90.0)); r1 = int(round((tr.f - y0) / 90.0))
        win = ((r0, r1), (c0, c1))
        slope = r.read(1, window=win).astype("float64")
    with rasterio.open("data/processed/terrain_contrib_area_domain_90m.tif") as r:
        area = r.read(1, window=win).astype("float64")
    bx0, by1 = tr.c + c0 * 90.0, tr.f - r0 * 90.0
    bx1, by0 = tr.c + c1 * 90.0, tr.f - r1 * 90.0
    with rasterio.open(DEM_10M) as r:
        dem = r.read(1, window=from_bounds(bx0, by0, bx1, by1, r.transform),
                     out_shape=(r1 - r0, c1 - c0), resampling=Resampling.average).astype("float64")
        if r.nodata is not None:
            dem[dem == r.nodata] = np.nan
    soil = xr.open_zarr("data/processed/soil_domain_90m.zarr", consolidated=False)
    f = {v: soil[v].values[r0:r1, c0:c1].astype("float64") for v in
         ("theta_sat", "theta_fc", "theta_wp", "ksat", "soil_thickness_cm")}
    yy, xx = np.indices(slope.shape)
    x = bx0 + (xx + 0.5) * 90.0
    y = by1 - (yy + 0.5) * 90.0
    rda = rd.rdarray(np.where(np.isfinite(dem), dem, -9999.0), no_data=-9999.0)
    rda.geotransform = (bx0, 90.0, 0.0, by1, 0.0, -90.0)
    filled = np.asarray(rd.FillDepressions(rda, epsilon=True, in_place=False), dtype="float64")
    return dict(shape=slope.shape, x=x, y=y, slope=slope, area=area, dem=filled, **f)


def flow_path(cells, rec, area, x, y):
    """Indices of the cells on the D8 path through (x, y): upstream along the donor with the
    largest contributing area until a ridge (no donor), then downstream until the water leaves
    (channel or edge). Ordered ridge to channel."""
    i0 = int(np.argmin(np.hypot(cells.x.values - x, cells.y.values - y)))
    donors = {}
    for j, rj in enumerate(rec):
        if rj >= 0:
            donors.setdefault(int(rj), []).append(j)
    up, j = [], i0
    while j in donors:
        j = max(donors[j], key=lambda d: area[d])
        up.append(j)
    down, j = [], i0
    while rec[j] >= 0:
        j = int(rec[j])
        down.append(j)
    return np.array(up[::-1] + [i0] + down, dtype=np.int64)


def main():
    a = args()
    os.environ.setdefault("NUMBA_NUM_THREADS", str(a.threads))
    from src.models.lateral_flow import LateralFlow, d8_routing, run_coupled
    from src.models.richards1d import RichardsColumns, VanGenuchten
    from src.models.root_uptake import ETModel
    from src.models.slope_columns import (BEDROCK, H_FC, H_WP, column_faces, column_parameters,
                                          initial_head, rain_fraction)
    from src.models.slope_stability import factor_of_safety

    t0 = time.time()
    tag = a.tag or ("box_1d" if a.no_lateral else "box_lateral") + f"_rock{a.rock_ks:g}"
    out = Path("data/processed/storm_fs") / tag
    out.mkdir(parents=True, exist_ok=True)
    g = box_grid(a.box)
    valid = np.all([np.isfinite(g[k]) for k in ("theta_sat", "theta_fc", "theta_wp", "ksat",
                                                 "soil_thickness_cm", "dem", "slope")], 0)
    cells = pd.DataFrame({k: g[k][valid] for k in ("x", "y", "slope", "theta_sat", "theta_fc",
                                                  "theta_wp", "ksat", "soil_thickness_cm")})
    theta0, wt0 = start_state(cells, a.state_date)
    has_state = np.isfinite(theta0) & np.isfinite(wt0)
    valid[valid] = has_state                       # cells without a filter state leave the grid too
    cells, theta0, wt0 = cells[has_state].reset_index(drop=True), theta0[has_state], wt0[has_state]
    # routing on the full box; a receiver outside the valid set means the water leaves
    rec_full, tan_full = d8_routing(g["dem"], 90.0, channel=g["area"] >= a.channel_area)
    pos = -np.ones(valid.size, np.int64)
    pos[np.flatnonzero(valid.ravel())] = np.arange(valid.sum())
    vi = np.flatnonzero(valid.ravel())
    rec = np.where(rec_full[vi] >= 0, pos[np.maximum(rec_full[vi], 0)], -1)
    tan = tan_full[vi]
    n = len(cells)

    path = np.zeros(0, np.int64)
    if a.profile_through is not None:
        path = flow_path(cells, rec, g["area"][valid], *a.profile_through)
        print(f"profile path: {path.size} cells", flush=True)

    times = pd.date_range(pd.Timestamp(a.start) + pd.Timedelta(hours=1), periods=a.hours, freq="h")
    precip, bad, npix = stage4(cells, times)
    tmean, pet = prism(cells, times)
    rain = precip * rain_fraction(tmean)
    print(f"box {g['shape']}: {n} columns, {int((rec < 0).sum())} drain out, "
          f"{int((cells.slope >= 25).sum())} steeper than 25 deg; inputs {time.time() - t0:.0f} s",
          flush=True)

    z = column_faces()
    zc = 0.5 * (z[:-1] + z[1:])
    dz = np.diff(z)
    soil_depth = np.clip(cells.soil_thickness_cm.values / 100.0, 0.1, z[-1])
    par, is_soil, _ = column_parameters(cells.theta_sat.values, cells.theta_fc.values,
                                        cells.theta_wp.values, cells.ksat.values, soil_depth, zc,
                                        bedrock=dict(BEDROCK, Ks=a.rock_ks))
    par["h_e"] = np.full_like(par["n"], a.air_entry)
    soil = VanGenuchten(**par)
    psi0 = initial_head(theta0, wt0, par, zc)
    col = RichardsColumns(z, soil, ncol=n, bottom="free", dt_max=3600.0)
    zf = np.r_[0.0, np.cumsum(col.dz)]
    lat = LateralFlow(receiver=rec, tan_slope=tan, width=90.0, area=8100.0,
                      soil_depth=zf[is_soil.sum(1)], anisotropy=a.anisotropy)
    if a.no_lateral:
        lat.tan_slope = np.zeros(n)                # no lateral discharge anywhere
    et = ETModel(kind="kj", lai=3.0, root_depth=1.0, psi_fc=-H_FC, psi_wp=-H_WP)
    c_root = np.where(zc <= a.root_z, a.c_root, 0.0)
    keys = ("fs_min", "z_fs_min", "h_perched", "psi_base")
    res = {k: np.full((a.hours + 1, n), np.nan, dtype="float32") for k in keys}
    sets = [tuple(float(v) for v in s.split(":")) for s in a.strength]
    prof = np.full((a.hours + 1, path.size, len(zc)), np.nan, dtype="float32")
    if sets:
        fs_set = np.full((a.hours + 1, len(sets), n), np.nan, dtype="float32")
    r = np.arange(n)
    kb = is_soil.sum(1) - 1

    def keep(k, psi):
        th = soil.theta(psi)
        fs = factor_of_safety(psi, th, soil.Se(psi), dz, cells.slope.values, a.phi, a.c_eff,
                              c_root, theta_s=par["theta_s"])
        fs = np.where(is_soil, fs, np.inf)
        i = np.argmin(fs, -1)
        res["fs_min"][k] = fs[r, i]
        if path.size:
            prof[k] = psi[path]
        for j, (ph, ce, cr) in enumerate(sets):
            f2 = factor_of_safety(psi, th, soil.Se(psi), dz, cells.slope.values, ph, ce,
                                  np.where(zc <= a.root_z, cr, 0.0), theta_s=par["theta_s"])
            fs_set[k, j] = np.where(is_soil, f2, np.inf).min(-1)
        res["z_fs_min"][k] = zc[i]
        res["psi_base"][k] = psi[r, kb]
        res["h_perched"][k] = np.where(psi[r, kb] > 0, np.minimum(psi[r, kb] + zf[kb + 1] - zc[kb],
                                                                    zf[kb + 1]), 0.0)

    keep(0, psi0)
    last = [time.time()]

    def keep_log(k, psi):
        keep(k + 1, psi)
        if (k + 1) % 24 == 0:
            print(f"  hour {k + 1}: {time.time() - last[0]:.0f} s for the day", flush=True)
            last[0] = time.time()

    psi, tot = run_coupled(col, lat, par, is_soil, psi0, rain, pet=pet, et=et, keep=keep_log,
                           dump=str(out / "lateral_fail"))
    import xarray as xr
    tax = pd.DatetimeIndex([pd.Timestamp(a.start)]).append(times)
    ds = xr.Dataset({k: (("time", "cell"), v) for k, v in res.items()},
                    coords=dict(time=tax, x=("cell", cells.x.values), y=("cell", cells.y.values),
                                slope=("cell", cells.slope.values),
                                soil_depth=("cell", soil_depth),
                                contrib_area=("cell", g["area"][valid]),
                                receiver=("cell", rec)))
    if path.size:
        ds["psi_profile"] = (("time", "path", "z"), prof)
        ds = ds.assign_coords(path_cell=("path", path), z=("z", zc), z_faces=("zf", zf))
    if sets:
        ds["fs_min_set"] = (("time", "strength", "cell"), fs_set)
        ds = ds.assign_coords(strength=a.strength)
    for k, v in tot.items():
        ds[f"total_{k}"] = ("cell", v.astype("float32"))
    ds.attrs = dict(lateral=not a.no_lateral, rock_ks=a.rock_ks, phi=a.phi, c_root=a.c_root,
                    air_entry_m=a.air_entry,
                    box=json.dumps(a.box), produced_with="AI assistance (Claude Code)")
    ds.to_zarr(out / "hourly.zarr", mode="w")
    summary = dict(columns=n, wall_s=round(time.time() - t0), stage4_pixels=npix,
                   stage4_bad=bad, mean_mm={k: round(1e3 * float(v.mean()), 2)
                                           for k, v in tot.items()},
                   lateral_off_columns=int(tot["frozen"].sum()),
                   richards_balance_error_max_m=float(np.abs(tot["balance_error"]).max()),
                   lateral_closure_m3=float(8100.0 * (tot["inflow"].sum() - tot["outflow"].sum()
                                                      + tot["export"].sum())),
                   args=vars(a))
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
