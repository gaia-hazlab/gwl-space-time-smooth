"""Load the staged inputs for the soil-state filter (manifest: data/processed/soil_state_inputs.json).

Everything is put on the 90 m domain grid (or a --bbox subset of it):

  static   theta_wp / theta_fc / theta_sat (SOLUS, 1 m root zone), HAND, slope, baseline
           water-table depth wt0
  forcing  PRISM daily precip, tmean, PET on its 4 km lon/lat grid, bilinearly interpolated to
           the 90 m cell centres once per day
  obs      a long table: site, kind ('insitu' | 'well' | 'smap'), date, value
  sites    one row per point site: kind, var ('theta' | 'wt_depth'), x, y (EPSG:5070)
  smap     one row per SMAP pixel: cells (flat 90 m indices of valid cells), x, y

In-situ station theta is the mean of the qc_ok sensor depths at or above 1 m on each day, and
needs at least two depths that day. That is a crude match to a 1 m bucket and is stated as such.

Day alignment. PRISM day D is taken as the 24 h ending 12:00 UTC (04:00 PST) on D, and the filter's
state for day D is the state at that instant. Station and SMAP days are Pacific calendar days and
well days are taken in Pacific time (``date_pst``), so an observation of calendar day D is centred
near 12:00 PST on D. The state after PRISM day D is 8 h before that; the state after PRISM day D + 1
is 16 h after it. Each observation is assimilated on model day D + OBS_TO_MODEL_DAY_OFFSET, with the
offset 0. ``obs["obs_day"]`` keeps the calendar day the sensor reported.

History: on 2026-12-03 the offset was set to 1, by comparing the observation's centre with the
CENTRE of PRISM's window instead of with the state's instant. The same evening the calendar-2025
run tested it: the correlation between daily changes in the observations and in the open loop
peaked with offset 0 at all three corridor stations (1085: 0.32 vs 0.27 at offset 1; 679: 0.48 vs
0.34; 942: 0.39 vs 0.33; offset -1 lower still). The offset went back to 0. The test is repeated by
``scripts/check_day_alignment.py`` on any run.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import rioxarray  # noqa: F401  (registers .rio)
import xarray as xr

log = logging.getLogger("soil_state_inputs")
ROOT = Path(__file__).resolve().parents[1]
ROOT_DEPTH_M = 1.0
OBS_TO_MODEL_DAY_OFFSET = 0   # observation calendar day D -> filter day D (see module docstring)


@dataclass
class Inputs:
    valid: np.ndarray
    res: float
    x0: float
    y0: float
    xs: np.ndarray
    ys: np.ndarray
    theta_wp: np.ndarray
    theta_fc: np.ndarray
    theta_sat: np.ndarray
    hand: np.ndarray
    slope_tan: np.ndarray
    wt0: np.ndarray
    days: pd.DatetimeIndex
    obs: pd.DataFrame
    sites: pd.DataFrame
    smap_blocks: pd.DataFrame
    provenance: dict = field(default_factory=dict)
    _prism: object = None
    _interp: object = None
    root_depth_m: float = ROOT_DEPTH_M

    def forcing(self, day):
        """(precip, tmean, pet) on the grid for one day, NaN-free on valid cells."""
        out = []
        for v in ("precip_mm", "tmean_c", "pet_mm"):
            a = self._prism[v].sel(time=day).values.astype("float64")
            g = self._interp(a)
            out.append(np.where(self.valid, np.nan_to_num(g, nan=0.0 if v != "tmean_c" else 5.0), 0.0))
        return tuple(out)

    def state_writer(self, path):
        """Callable(k, day, filter) writing daily ensemble mean and spread of theta and wt_depth."""
        ny, nx = self.valid.shape
        nt = len(self.days)
        path = Path(path)
        import zarr
        root = zarr.open_group(str(path), mode="w")
        arrs = {}
        for name in ("theta_mean", "theta_sd", "wt_depth_mean", "wt_depth_sd"):
            arrs[name] = root.create_array(name, shape=(nt, ny, nx), chunks=(1, ny, nx),
                                           dtype="float32", fill_value=np.nan,
                                           dimension_names=["time", "y", "x"])
        for name, vals in (("x", self.xs), ("y", self.ys)):
            a = root.create_array(name, shape=vals.shape, dtype="float64", dimension_names=[name])
            a[:] = vals
        t = root.create_array("time", shape=(nt,), dtype="int64", dimension_names=["time"])
        t[:] = (self.days - pd.Timestamp("1970-01-01")).days.to_numpy()
        t.attrs.update(units="days since 1970-01-01", calendar="standard")
        root.attrs.update(crs="EPSG:5070", res_m=self.res,
                          note="daily analysis ensemble mean and spread; theta in m3/m3 over the 1 m "
                               "root zone; wt_depth in m below land surface")

        def write(k, day, f):
            arrs["theta_mean"][k] = np.nanmean(f.theta, 0).astype("float32")
            arrs["theta_sd"][k] = np.nanstd(f.theta, 0).astype("float32")
            arrs["wt_depth_mean"][k] = np.nanmean(f.wt_depth, 0).astype("float32")
            arrs["wt_depth_sd"][k] = np.nanstd(f.wt_depth, 0).astype("float32")
        return write


def _read_tif(path, like=None):
    da = xr.open_dataarray(path, engine="rasterio").squeeze("band", drop=True)
    return da


def _subset(da, bbox):
    if bbox is None:
        return da
    xmin, ymin, xmax, ymax = bbox
    return da.sel(x=slice(xmin, xmax), y=slice(ymax, ymin))


def _bilinear_from_lonlat(lon_axis, lat_axis, xs, ys):
    """Return f(a2d) interpolating a (lat, lon) grid onto the 5070 cell centres."""
    from pyproj import Transformer
    from scipy.interpolate import RegularGridInterpolator
    X, Y = np.meshgrid(xs, ys)
    lon, lat = Transformer.from_crs(5070, 4326, always_xy=True).transform(X, Y)
    lat_axis = np.asarray(lat_axis)
    flip = lat_axis[0] > lat_axis[-1]
    la = lat_axis[::-1] if flip else lat_axis
    pts = np.column_stack([lat.ravel(), lon.ravel()])

    def f(a):
        a = a[::-1] if flip else a
        # fill NaN (ocean) with the nearest valid value so coastal land cells are not lost
        if np.isnan(a).any():
            from scipy import ndimage
            idx = ndimage.distance_transform_edt(np.isnan(a), return_distances=False,
                                                 return_indices=True)
            a = a[tuple(idx)]
        rgi = RegularGridInterpolator((la, np.asarray(lon_axis)), a, bounds_error=False,
                                      fill_value=None)
        return rgi(pts).reshape(X.shape)
    return f


def _insitu(path):
    d = pd.read_parquet(path)
    d = d[d["qc_ok"] & d["theta_m3m3"].notna() & (d["depth_m"] <= 1.0 + 1e-6)]
    g = d.groupby(["station", "date"]).agg(value=("theta_m3m3", "mean"), n=("depth_m", "nunique"),
                                         x=("x_5070", "first"), y=("y_5070", "first"))
    g = g[g["n"] >= 2].reset_index()
    obs = pd.DataFrame({"site": "sm:" + g["station"], "kind": "insitu",
                        "date": pd.to_datetime(g["date"]).dt.normalize(), "value": g["value"]})
    sites = (g.groupby("station")[["x", "y"]].first().reset_index()
             .assign(site=lambda s: "sm:" + s["station"], kind="insitu", var="theta")
             .set_index("site")[["kind", "var", "x", "y"]])
    return obs, sites


def _wells(path):
    d = pd.read_parquet(path)
    cols = {c.lower(): c for c in d.columns}
    pick = lambda *names: next(cols[n] for n in names if n in cols)
    site, x, y = pick("site", "site_no", "site_id"), pick("x", "x_5070"), pick("y", "y_5070")
    t, v = pick("date_pst", "datetime", "date", "time"), pick("dtw_m", "depth_to_water_m")
    if "qc_ok" in d.columns:
        d = d[d["qc_ok"].astype(bool)]
    d = d[[site, x, y, t, v]].dropna()
    tt = pd.to_datetime(d[t])
    d["date"] = (tt.dt.tz_localize(None) if tt.dt.tz is not None else tt).dt.normalize()
    daily = d.groupby([site, "date"]).agg(value=(v, "mean"), x=(x, "first"), y=(y, "first")).reset_index()
    obs = pd.DataFrame({"site": "well:" + daily[site].astype(str), "kind": "well",
                        "date": daily["date"], "value": daily["value"]})
    sites = (daily.groupby(site)[["x", "y"]].first().reset_index()
             .assign(site=lambda s: "well:" + s[site].astype(str), kind="well", var="wt_depth")
             .set_index("site")[["kind", "var", "x", "y"]])
    return obs, sites


def wt0_from_zarr(path, var, xs, ys, bbox):
    """Starting water-table depth from a map on the domain grid, checked against the filter grid.

    The map must be EPSG:5070 with cell centres equal to the filter's ``xs``/``ys`` after the
    ``bbox`` subset (no resampling: a mismatch raises), and hold depth below land surface in m,
    positive down. Returns the depth array (NaN where the map has no value; the caller fills those)
    and a dict describing what was read.
    """
    from pyproj import CRS
    p = Path(path)
    ds = xr.open_zarr(p if p.is_absolute() else ROOT / p, consolidated=False)
    if var not in ds:
        raise KeyError(f"{path}: no variable {var!r} (has {list(ds.data_vars)})")
    wkt = None
    for k in ("spatial_ref", "crs"):
        if k in ds:
            wkt = ds[k].attrs.get("crs_wkt") or ds[k].attrs.get("spatial_ref")
            break
    wkt = wkt or ds.attrs.get("crs")
    epsg = CRS.from_user_input(wkt).to_epsg() if wkt else None
    if epsg != 5070:
        raise ValueError(f"{path}: CRS is EPSG:{epsg}, the filter grid is EPSG:5070")
    da = _subset(ds[var], bbox)
    if da.shape != (len(ys), len(xs)) or not (np.allclose(da["x"].values, xs, atol=1e-3)
                                              and np.allclose(da["y"].values, ys, atol=1e-3)):
        raise ValueError(f"{path}: grid {da.shape} does not match the filter grid "
                         f"({len(ys)}, {len(xs)}) cell for cell; resample it first")
    wt0 = da.values.astype("float64")
    info = dict(path=str(path), var=var, crs="EPSG:5070", units="m below land surface, positive down",
                n_wells=ds.attrs.get("n_wells"), wells_source=ds.attrs.get("wells_source"),
                block_cv_rmse_m=ds.attrs.get("block_cv_rmse_m"))
    return wt0, info


def fill_wt0(wt0_map, fallback, land):
    """Put a starting-depth map on exactly the cells the default (TOPMODEL) start carries.

    Cells where the map is empty take ``fallback``; cells where ``fallback`` is NaN become NaN, so
    the valid mask, and with it every comparison against a default run, does not depend on the
    map. Returns the depth and counts over ``land`` cells (the map's land cells filled, dropped for
    want of a fallback, and above ground)."""
    gap = ~np.isfinite(wt0_map) & np.isfinite(fallback)
    dropped = np.isfinite(wt0_map) & ~np.isfinite(fallback) & land
    with np.errstate(invalid="ignore"):
        above = np.isfinite(wt0_map) & (wt0_map < 0) & land
    out = np.where(gap, fallback, np.where(np.isfinite(fallback), wt0_map, np.nan))
    return out, dict(n_gap_filled_land=int((gap & land).sum()),
                     n_dropped_no_twi_land=int(dropped.sum()), n_above_ground_land=int(above.sum()))


def load_inputs(manifest, start, end, bbox=None, smap=True, wt0_zarr=None, wt0_var="dtw_m"):
    """``wt0_zarr`` (optional) starts the water table from that map instead of the manifest's
    ``baseline_water_table`` or the TOPMODEL fallback; see :func:`wt0_from_zarr`. Cells the map
    leaves empty take the TOPMODEL value, and the count is recorded in ``provenance['wt0_info']``.
    """
    man = json.loads((ROOT / manifest).read_text()) if not Path(manifest).is_absolute() \
        else json.loads(Path(manifest).read_text())
    P = man["products"]
    path = lambda k: ROOT / P[k]["path"]
    prov = {k: {kk: P[k].get(kk) for kk in ("path", "status", "source", "quality") if kk in P[k]} for k in P}

    soil = xr.open_zarr(path("soil"), consolidated=False)
    soil = _subset(soil, bbox)
    xs, ys = soil["x"].values, soil["y"].values
    res = float(abs(xs[1] - xs[0]))
    wp, fc, sat = (soil[v].values.astype("float64") for v in ("theta_wp", "theta_fc", "theta_sat"))
    hand = _subset(_read_tif(path("terrain_hand")), bbox).values.astype("float64")
    slope = _subset(_read_tif(path("terrain_slope")), bbox).values.astype("float64")
    slope_tan = np.tan(np.deg2rad(slope))

    if wt0_zarr is not None:
        wt0, info = wt0_from_zarr(wt0_zarr, wt0_var, xs, ys, bbox)
        from src.models.water_budget import topmodel_watertable
        twi = _subset(_read_tif(path("terrain_twi")), bbox).values.astype("float64")
        fallback = np.asarray(topmodel_watertable(5.0, twi), dtype="float64")
        land = np.isfinite(wp) & np.isfinite(fc) & np.isfinite(sat) & np.isfinite(hand)
        wt0, counts = fill_wt0(wt0, fallback, land)
        info.update(counts, gap_fill="TOPMODEL from TWI around a 5 m mean depth (the fallback rule)",
                    above_ground="clipped to 0 m")
        prov["wt0"] = f"{wt0_zarr}:{wt0_var}"
        prov["wt0_info"] = info
        log.info("wt0 from %s: %s", wt0_zarr, info)
    elif P.get("baseline_water_table", {}).get("status") == "staged":
        bw = xr.open_zarr(path("baseline_water_table"), consolidated=False)
        var = next(v for v in bw.data_vars if "dtw" in v or "depth" in v)
        wt0 = _subset(bw[var], bbox).values.astype("float64")
        prov["wt0"] = f"baseline_water_table:{var}"
    else:
        from src.models.water_budget import topmodel_watertable
        twi = _subset(_read_tif(path("terrain_twi")), bbox).values.astype("float64")
        wt0 = np.asarray(topmodel_watertable(5.0, twi), dtype="float64")
        prov["wt0"] = ("FALLBACK: TOPMODEL from TWI around a 5 m mean depth; baseline water table "
                       "was not staged")
        log.warning(prov["wt0"])

    valid = np.isfinite(wp) & np.isfinite(fc) & np.isfinite(sat) & np.isfinite(hand) & \
        np.isfinite(slope_tan) & np.isfinite(wt0) & (sat > fc) & (fc > wp)
    for a in (wp, fc, sat, hand, slope_tan, wt0):
        a[~valid] = np.nan
    wt0 = np.clip(wt0, 0.0, None)

    prism = xr.open_zarr(path("forcing_prism_daily"), consolidated=False)
    days = pd.date_range(start, end, freq="D")
    days = days[days.isin(pd.to_datetime(prism["time"].values))]
    prism = prism.sel(time=days).load()
    interp = _bilinear_from_lonlat(prism["x"].values, prism["y"].values, xs, ys)

    obs, sites = [], []
    if P.get("insitu_soil_moisture_daily", {}).get("status") == "staged":
        o, s = _insitu(path("insitu_soil_moisture_daily"))
        obs.append(o); sites.append(s)
    if P.get("wells_dtw", {}).get("status") == "staged":
        o, s = _wells(path("wells_dtw"))
        obs.append(o); sites.append(s)
    obs = pd.concat(obs, ignore_index=True) if obs else pd.DataFrame(columns=["site", "kind", "date", "value"])
    sites = pd.concat(sites) if sites else pd.DataFrame(columns=["kind", "var", "x", "y"])
    obs = obs[obs["date"].isin(days)]

    smap_blocks = pd.DataFrame(columns=["cells", "x", "y"])
    if smap and P.get("smap_l3e_daily", {}).get("status") == "staged":
        from scripts.soil_state_smap import load_smap
        so, smap_blocks = load_smap(path("smap_l3e_daily"), P["smap_l3e_daily"], xs, ys, valid, days)
        obs = pd.concat([obs, so], ignore_index=True)

    # align calendar-day observations with the PRISM 12Z day (module docstring)
    obs = obs.copy()
    obs["obs_day"] = obs["date"]
    obs["date"] = obs["date"] + pd.Timedelta(days=OBS_TO_MODEL_DAY_OFFSET)
    obs = obs[obs["date"].isin(days)]
    prov["obs_to_model_day_offset"] = OBS_TO_MODEL_DAY_OFFSET
    prov["obs_day_alignment"] = (f"observation calendar day D (Pacific) assimilated after PRISM day "
                                 f"D+{OBS_TO_MODEL_DAY_OFFSET} (24 h ending 12Z on D+{OBS_TO_MODEL_DAY_OFFSET})")

    x0, y0 = float(xs[0]), float(ys[0])
    log.info("grid %s, %d valid cells; %d days; sites: %s; smap pixels %d; obs %s",
             valid.shape, valid.sum(), len(days), sites["kind"].value_counts().to_dict(),
             len(smap_blocks), obs["kind"].value_counts().to_dict())
    return Inputs(valid=valid, res=res, x0=x0, y0=y0, xs=xs, ys=ys, theta_wp=wp, theta_fc=fc,
                  theta_sat=sat, hand=hand, slope_tan=slope_tan, wt0=wt0, days=days, obs=obs,
                  sites=sites, smap_blocks=smap_blocks, provenance=prov, _prism=prism,
                  _interp=interp)
