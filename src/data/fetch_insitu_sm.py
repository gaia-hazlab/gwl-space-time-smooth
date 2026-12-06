"""In-situ soil moisture from EVERY AWDB network in the domain (SNOTEL, SCAN), unified (#SM-networks).

`fetch_snotel.py` pulls SNOTEL (SNTL) only. The USDA AWDB REST API serves several soil-moisture
networks through the same endpoint -- SNOTEL, SCAN (Soil Climate Analysis Network), SNOWLITE -- so a
single generic fetch picks up all of them, and SCAN stations appear automatically as the domain grows
into agricultural terrain (there are none in the mountainous v0.4 footprint; SNOTEL is the only in-situ
soil-moisture source here, which is itself the observing-system finding).

Two things this staging is built to do, per the gaia conventions:
  - stage as **Zarr** through `src.io.zarr_store` (local or Kopah), like every other stream;
  - carry the **temporal metadata** (hourly cadence) so the space-time observability design
    (`src.models.observability`) can weight it against a weekly satellite.

    python -m src.data.fetch_insitu_sm --start 2025-09-01 --end 2026-03-31
"""

from __future__ import annotations

import argparse
import logging

import numpy as np
import pandas as pd
import requests

from src.config.domain import DOMAIN
from src.data.fetch_snotel import CANDIDATE_DEPTHS_IN, _BASE, _fetch_series

logger = logging.getLogger("fetch_insitu_sm")

SM_NETWORKS = ("SNTL", "SCAN", "SNLT")     # AWDB soil-moisture networks (SNOWLITE = SNLT)


def find_sm_stations(bbox=None, networks=SM_NETWORKS):
    """Every AWDB station in ``bbox`` reporting soil moisture (element SMS), across all networks."""
    bbox = bbox or DOMAIN.bbox_4326
    w, s, e, n = bbox
    allst = requests.get(f"{_BASE}/stations", timeout=90).json()
    inbox = [st for st in allst if st.get("networkCode") in networks and st.get("latitude")
             and w <= st["longitude"] <= e and s <= st["latitude"] <= n]
    if not inbox:
        return pd.DataFrame(columns=["triplet", "network", "name", "lat", "lon"])
    meta = {st["stationTriplet"]: st for st in inbox}
    r = requests.get(f"{_BASE}/stations",
                     params={"stationTriplets": ",".join(meta), "returnStationElements": "true"},
                     timeout=90)
    r.raise_for_status()
    rows = []
    for st in r.json():
        if any(el.get("elementCode") == "SMS" for el in st.get("stationElements", [])):
            m = meta[st["stationTriplet"]]
            rows.append({"triplet": st["stationTriplet"], "network": m["networkCode"],
                         "name": m["name"], "lat": m["latitude"], "lon": m["longitude"]})
    df = pd.DataFrame(rows)
    logger.info("in-situ SM stations in domain: %d (%s)", len(df),
                dict(df.network.value_counts()) if len(df) else {})
    return df


def fetch_insitu_sm(start, end, bbox=None, out="data/processed/insitu_sm_daily.zarr"):
    """Daily root-zone θ per station, staged as Zarr with (station, time) coords + lat/lon/network."""
    from src.io.zarr_store import write_zarr
    import xarray as xr

    st = find_sm_stations(bbox)
    if not len(st):
        raise ValueError("no in-situ soil-moisture stations in the domain")
    series = {}
    for _, r in st.iterrows():
        depths = {}
        for d in CANDIDATE_DEPTHS_IN:
            s = _fetch_series(r.triplet, f"SMS:{d}", start, end)
            if not s.empty:
                depths[d] = s.where((s >= 0) & (s <= 60))
        if not depths:
            continue
        use = [d for d in depths if abs(d) <= 20] or list(depths)     # shallow (root-zone) sensors
        wts = np.array([abs(d) for d in use], float); wts /= wts.sum()
        theta = (pd.DataFrame({d: depths[d] for d in use}) * wts).sum(axis=1, min_count=1) / 100.0
        series[r.triplet] = theta.resample("D").mean()
        logger.info("  %-10s %-26s %d days", r.network, str(r["name"])[:26], theta.notna().sum())
    if not series:
        raise ValueError("no SMS data returned for the window")

    frame = pd.DataFrame(series)
    frame.index.name = "time"
    meta = st.set_index("triplet").loc[frame.columns]
    ds = xr.Dataset(
        {"theta": (("time", "station"), frame.values.astype("float32"))},
        coords={"time": frame.index.values,
                "station": np.asarray(frame.columns, dtype=object),
                "lat": ("station", meta.lat.to_numpy(dtype="float64")),
                "lon": ("station", meta.lon.to_numpy(dtype="float64")),
                "network": ("station", np.asarray(meta.network.astype(str), dtype=object))},
    )
    ds["theta"].attrs.update(units="m3/m3", long_name="root-zone volumetric soil moisture")
    ds.attrs.update(source="USDA AWDB (SNOTEL/SCAN), element SMS", cadence="hourly->daily",
                    revisit_days=0.04, role="in-situ soil-moisture OBSERVATION (measurement)")
    write_zarr(ds, out)
    return ds


# --- per-depth DAILY long table (assimilation input) ------------------------------------------------
# The root-zone path above collapses depths and only tries CANDIDATE_DEPTHS_IN, which misses real
# sensors (Sasse Ridge -24 in, Cayuse Pass -32 in). This path reads the sensor depths each station
# actually reports from AWDB metadata and keeps every depth separate.
#
# Elements: SMV = daily MEAN of hourly samples (primary); SMS = the instantaneous daily reading (kept as
# a fallback/companion). STV = daily mean soil temperature, returned in **degF** by AWDB whatever
# unitSystem is requested (checked 2026-12-03), converted to degC here.
# QC is FLAGGED, never deleted: qc_flag in {ok, missing, out_of_range, frozen, flatline}; qc_ok = flag ok.

PER_DEPTH_COLUMNS = ["network", "station", "name", "lon", "lat", "x_5070", "y_5070", "in_grid",
                     "elev_m", "date", "depth_in", "depth_m", "theta_m3m3", "theta_source",
                     "theta_inst_m3m3", "soil_temp_c", "qc_flag", "qc_ok"]
FLATLINE_DAYS = 14          # identical daily means this many days in a row -> flagged (not removed)


def _station_depths(triplets):
    """{triplet: sorted list of SMS/SMV DAILY depths (inches, negative)} from AWDB metadata."""
    if not len(triplets):
        return {}
    r = requests.get(f"{_BASE}/stations", params={"stationTriplets": ",".join(triplets),
                     "returnStationElements": "true"}, timeout=90)
    r.raise_for_status()
    out = {}
    for st in r.json():
        ds_ = {el.get("heightDepth") for el in st.get("stationElements", [])
               if el.get("elementCode") in ("SMS", "SMV") and el.get("durationName") == "DAILY"
               and el.get("heightDepth") is not None}
        out[st["stationTriplet"]] = sorted(ds_, key=abs)
    return out


def qc_flags(theta, temp_c):
    """Flag (not drop) per-depth daily theta. Order of precedence: missing, range, frozen, flatline."""
    flag = pd.Series("ok", index=theta.index, dtype=object)
    run = theta.diff().ne(0).cumsum()
    runlen = theta.groupby(run).transform("size")
    flag[(runlen >= FLATLINE_DAYS) & theta.notna()] = "flatline"
    flag[(temp_c <= 0.0)] = "frozen"                     # capacitance theta unreliable when frozen
    flag[(theta < 0.0) | (theta > 0.60)] = "out_of_range"
    flag[theta.isna()] = "missing"
    return flag


def fetch_awdb_per_depth(start, end, bbox=None):
    """Long table, one row per station x depth x day, AWDB SNOTEL/SCAN/SNOWLITE in ``bbox``."""
    from pyproj import Transformer

    st = find_sm_stations(bbox)
    if not len(st):
        return pd.DataFrame(columns=PER_DEPTH_COLUMNS)
    depths = _station_depths(list(st.triplet))
    r = requests.get(f"{_BASE}/stations", params={"stationTriplets": ",".join(st.triplet)},
                     timeout=90)
    r.raise_for_status()
    allst = {s["stationTriplet"]: s for s in r.json()}             # elevation of the chosen stations
    tf = Transformer.from_crs("EPSG:4326", DOMAIN.crs, always_xy=True)
    days = pd.date_range(start, end, freq="D")
    rows = []
    for _, r in st.iterrows():
        elev_ft = allst.get(r.triplet, {}).get("elevation")
        x, y = tf.transform(r.lon, r.lat)
        for d in depths.get(r.triplet, []):
            smv = _fetch_series(r.triplet, f"SMV:{d}", start, end).reindex(days)
            sms = _fetch_series(r.triplet, f"SMS:{d}", start, end).reindex(days)
            stv = _fetch_series(r.triplet, f"STV:{d}", start, end).reindex(days)
            theta = (smv.where(smv.notna(), sms)) / 100.0
            src = pd.Series(np.where(smv.notna(), "SMV_daily_mean",
                                     np.where(sms.notna(), "SMS_instantaneous", "none")), index=days)
            temp_c = (stv - 32.0) * 5.0 / 9.0                       # AWDB returns degF
            flag = qc_flags(theta, temp_c)
            rows.append(pd.DataFrame({
                "network": r.network, "station": r.triplet, "name": r["name"],
                "lon": r.lon, "lat": r.lat, "x_5070": x, "y_5070": y,
                "elev_m": float(elev_ft) * 0.3048 if elev_ft is not None else np.nan,
                "date": days, "depth_in": float(d), "depth_m": abs(float(d)) * 0.0254,
                "theta_m3m3": theta.values, "theta_source": src.values,
                "theta_inst_m3m3": (sms / 100.0).values, "soil_temp_c": temp_c.values,
                "qc_flag": flag.values}))
            logger.info("  %-5s %-24s %4d in  %3d/%d days valid", r.network, str(r["name"])[:24], d,
                        int((flag == "ok").sum()), len(days))
    if not rows:
        return pd.DataFrame(columns=PER_DEPTH_COLUMNS)
    return pd.concat(rows, ignore_index=True)


def _finish_per_depth(df):
    x0, y0, x1, y1 = DOMAIN.bounds()
    df["in_grid"] = (df.x_5070 >= x0) & (df.x_5070 < x1) & (df.y_5070 > y0) & (df.y_5070 <= y1)
    df["qc_ok"] = df.qc_flag == "ok"
    for c in ("lon", "lat", "x_5070", "y_5070", "elev_m", "depth_in", "depth_m", "theta_m3m3",
              "theta_inst_m3m3", "soil_temp_c"):
        df[c] = df[c].astype("float64" if c in ("lon", "lat", "x_5070", "y_5070") else "float32")
    return df[PER_DEPTH_COLUMNS].sort_values(["station", "depth_m", "date"]).reset_index(drop=True)


def fetch_insitu_per_depth(start, end, bbox=None, include_uscrn=True,
                           out="data/processed/insitu_sm_daily_per_depth.parquet"):
    """AWDB (SNOTEL/SCAN/SNOWLITE) + USCRN, daily, per depth, one long parquet table."""
    from pathlib import Path

    bbox = bbox or DOMAIN.bbox_4326
    parts = [fetch_awdb_per_depth(start, end, bbox)]
    if include_uscrn:
        from src.data.fetch_uscrn import fetch_uscrn_daily_per_depth
        parts.append(fetch_uscrn_daily_per_depth(bbox, start, end))
    parts = [p for p in parts if len(p)]
    if not parts:
        raise ValueError(f"no in-situ soil-moisture stations/data in {bbox} for {start}..{end}")
    df = _finish_per_depth(pd.concat(parts, ignore_index=True))
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out, index=False)
    n_ok = df[df.qc_ok].groupby("station").size()
    logger.info("wrote %s: %d rows, %d stations (%d with >=1 QC-ok day), %d station-depths",
                out, len(df), df.station.nunique(), len(n_ok),
                df.groupby(["station", "depth_m"]).ngroups)
    return df


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(description="Unified in-situ soil moisture (SNOTEL+SCAN) -> Zarr.")
    p.add_argument("--start", default="2025-09-01")
    p.add_argument("--end", default="2026-03-31")
    p.add_argument("--out", default=None,
                   help="default: insitu_sm_daily.zarr, or insitu_sm_daily_per_depth.parquet "
                        "with --per-depth")
    p.add_argument("--per-depth", action="store_true",
                   help="daily long table per station x depth (+USCRN), QC flagged, x/y in EPSG:5070")
    p.add_argument("--no-uscrn", action="store_true", help="with --per-depth: skip USCRN")
    a = p.parse_args()
    if a.per_depth:
        fetch_insitu_per_depth(a.start, a.end, include_uscrn=not a.no_uscrn,
                               out=a.out or "data/processed/insitu_sm_daily_per_depth.parquet")
        return
    out = a.out or "data/processed/insitu_sm_daily.zarr"
    ds = fetch_insitu_sm(a.start, a.end, out=out)
    logger.info("staged %d stations x %d days -> %s", ds.sizes["station"], ds.sizes["time"], out)


if __name__ == "__main__":
    main()
