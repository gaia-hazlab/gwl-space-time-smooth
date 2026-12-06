"""Download live NWIS groundwater levels for the active domain (not CONUS).

The CONUS pull (`download_nwis.py`) is a periodic snapshot and goes stale; the wells inside the western
Cascades domain DO report (100 sites have 2025-26 field measurements), they were just absent from the
last snapshot. This module refreshes only the domain: it queries the USGS Water Data OGC API
field-measurements collection (parameter 72019, depth-to-water below land surface, ft) by bounding box
and date, clips to the analysis grid, QCs disturbed readings, and writes a monthly table in the schema
the twin consumes -- **without** touching the CONUS `nwis_gwlevels_monthly.parquet`.

    pixi run download-nwis-domain                     # full history, for the site-mean baseline
    python -m src.data.download_nwis_domain --start 2000-01-01

Output:
    data/raw/nwis_domain/gwlevels_domain.parquet          raw field measurements, clipped to domain
    data/processed/nwis_gwlevels_domain_monthly.parquet   site x month medians (site_no, dtw_m, ...)

Set USGS_API_KEY to avoid anonymous throttling (free key: https://api.waterdata.usgs.gov/signup/).
"""
from __future__ import annotations

import argparse
import logging
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests
from pyproj import Transformer

from src.data.download_nwis import _get_with_backoff   # shared retry/backoff for 429/503/timeouts

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

_FM_ITEMS = "https://api.waterdata.usgs.gov/ogcapi/v0/collections/field-measurements/items"
_GW_PARAM = "72019"        # depth to water below land surface, ft
_FT_TO_M = 0.3048
_PAGE = 1000
# qualifier strings that mark a disturbed / non-static reading -> drop (mirrors download_nwis.py)
_DROP_QUALIFIERS = {"pumping", "dry", "flowing", "obstructed", "recently pumped",
                    "recently flowing nearby", "nearby recently flowing", "injecting", "foreign substance"}


def _fetch_bbox(bbox: str, start: str, api_key: str | None) -> list[dict]:
    """Paginate the OGC field-measurements collection over a bbox from ``start`` to present."""
    params = {"f": "json", "bbox": bbox, "parameter_code": _GW_PARAM,
              "datetime": f"{start}/..", "limit": str(_PAGE)}
    if api_key:
        params["api_key"] = api_key
    feats: list[dict] = []
    url, p = _FM_ITEMS, params
    with requests.Session() as sess:
        sess.headers.update({"Accept": "application/geo+json"})
        while url is not None:
            r = _get_with_backoff(sess, url, p)   # retries 429/503/timeouts, raises other 4xx/5xx
            j = r.json()
            feats.extend(j.get("features", []))
            url, p = None, None
            for lnk in j.get("links", []):
                if lnk.get("rel") == "next":
                    url = lnk["href"]
                    break
    return feats


def run(start: str, out_raw: Path, out_monthly: Path) -> pd.DataFrame:
    from src.config.domain import DOMAIN

    api_key = os.environ.get("USGS_API_KEY")
    w, s, e, n = DOMAIN.bbox_4326
    logger.info("querying NWIS field-measurements for bbox %s from %s ...", (w, s, e, n), start)
    feats = _fetch_bbox(f"{w},{s},{e},{n}", start, api_key)
    logger.info("  %d raw records in bbox", len(feats))

    tf = Transformer.from_crs("EPSG:4326", DOMAIN.crs, always_xy=True)
    x0, y0, x1, y1 = DOMAIN.bounds()
    rows = []
    for f in feats:
        c = (f.get("geometry") or {}).get("coordinates")
        if not c:
            continue
        xm, ym = tf.transform(c[0], c[1])
        if not (x0 <= xm <= x1 and y0 <= ym <= y1):          # clip to the analysis rectangle
            continue
        pr = f["properties"]
        quals = [q.lower() for q in (pr.get("qualifier") or [])]
        if any(q in _DROP_QUALIFIERS for q in quals):        # drop disturbed readings
            continue
        val = pr.get("value")
        if val in (None, ""):
            continue
        mid = pr.get("monitoring_location_id", "")
        rows.append({
            "site_no": mid.split("-", 1)[1] if "-" in mid else mid,
            "date": pr.get("time", "")[:10],
            "lat": c[1], "lon": c[0],
            "dtw_m": float(val) * _FT_TO_M,
        })
    df = pd.DataFrame(rows)
    if df.empty:
        raise SystemExit("no in-domain NWIS records returned; nothing written")
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["date", "dtw_m"])
    df = df[df["dtw_m"] >= 0]                                 # depth-to-water is non-negative
    out_raw.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out_raw, index=False)

    df["year"] = df["date"].dt.year
    df["month"] = df["date"].dt.month
    monthly = (df.groupby(["site_no", "year", "month"])
               .agg(lat=("lat", "first"), lon=("lon", "first"),
                    dtw_m=("dtw_m", "median"), n_obs=("dtw_m", "size"))
               .reset_index())
    out_monthly.parent.mkdir(parents=True, exist_ok=True)
    monthly.to_parquet(out_monthly, index=False)

    recent = monthly[((monthly.year == 2025) & (monthly.month >= 9)) | (monthly.year == 2026)]
    logger.info("wrote %s  (%d site-months, %d sites; %d raw obs)",
                out_monthly, len(monthly), monthly.site_no.nunique(), len(df))
    logger.info("  IN-WINDOW (2025-09..2026): %d site-months across %d sites",
                len(recent), recent.site_no.nunique())
    return monthly


# --- window long table: field visits + continuous recorders, per observation ----------------------
# Measured 2026-12-03: a bbox query on field-measurements/items (and continuous/items) is cancelled
# server-side as "Long running query" even for a 10-month window. So: list the series from the
# *-metadata collections by bbox (fast), then pull values PER SITE.
#
# Continuous recorders in this domain report 62611 (water level above NAVD88, ft), not 72019. Depth
# below land surface is then  dtw = land-surface altitude (NAVD88, ft) - level. That needs the site's
# altitude on the SAME datum; sites whose altitude is not NAVD88 get dtw = NaN and qc_flag
# "datum_mismatch" rather than a silently shifted depth. altitude_accuracy is carried along: it is a
# per-site bias in dtw, not random noise.
#
# Continuous 15-min values are reduced to a daily mean (date in fixed UTC-8, PST); n_raw/min/max kept.
# Disturbed field readings are FLAGGED (qc_flag), not dropped.

_OGC = "https://api.waterdata.usgs.gov/ogcapi/v0/collections"
_WINDOW_PARAMS = ("72019", "62611")
# Seconds to wait before every request. Anonymous use is rate-limited (429, with waits growing to
# half an hour); a steady slow pace gets through a small box without tripping it. --pause sets it.
_PAUSE_S = 0.0


def _paginate(sess, url, params):
    out = []
    while url is not None:
        if _PAUSE_S > 0:
            time.sleep(_PAUSE_S)
        j = _get_with_backoff(sess, url, params).json()
        out.extend(j.get("features", []))
        url, params = next((l["href"] for l in j.get("links", []) if l.get("rel") == "next"), None), None
    return out


def _overlaps(begin, end, start, stop):
    """Series [begin, end] overlaps [start, stop]; a missing end means still running (open)."""
    return (begin or "") <= f"{stop}T23:59:59" and (end is None or end >= start)


def _site_meta(sess, ids, api_key):
    rows = []
    for i in range(0, len(ids), 50):
        p = {"f": "json", "id": ",".join(ids[i:i + 50]), "limit": "100"}
        if api_key:
            p["api_key"] = api_key
        for f in _paginate(sess, f"{_OGC}/monitoring-locations/items", p):
            pr, c = f["properties"], (f.get("geometry") or {}).get("coordinates") or [None, None]
            rows.append({"monitoring_location_id": f["id"], "site_name": pr.get("monitoring_location_name"),
                         "lon": c[0], "lat": c[1], "site_type": pr.get("site_type_code"),
                         "alt_ft": pr.get("altitude"), "alt_accuracy_ft": pr.get("altitude_accuracy"),
                         "vertical_datum": pr.get("vertical_datum"),
                         "well_depth_ft": pr.get("well_constructed_depth"),
                         "hole_depth_ft": pr.get("hole_constructed_depth")})
    return pd.DataFrame(rows)


def dedupe_field_visits(df: pd.DataFrame) -> pd.DataFrame:
    """One row per field visit. USGS stores each visit twice in this domain: 72019 (measured depth
    below land surface) and 62611 (level above NAVD88). Keep the 72019 row and record on it
    ``dtw_via_level_minus_direct_m`` = (altitude - 62611 level) - 72019 depth: the datum/altitude bias
    the continuous (62611-derived) dtw carries at that site. Idempotent.
    """
    fv = df.obs_type.eq("field_visit")
    f = df[fv]
    lvl = (f[f.parameter_code == "62611"].groupby(["site_no", "datetime"]).dtw_m.first()
           .rename("_lvl"))
    direct = f[f.parameter_code == "72019"].join(lvl, on=["site_no", "datetime"])
    if "dtw_via_level_minus_direct_m" not in direct:
        direct["dtw_via_level_minus_direct_m"] = np.nan
    direct["dtw_via_level_minus_direct_m"] = direct["dtw_via_level_minus_direct_m"].fillna(
        direct["_lvl"] - direct["dtw_m"])
    have72019 = set(map(tuple, direct[["site_no", "datetime"]].values))
    only_lvl = f[(f.parameter_code == "62611") &
                 np.array([k not in have72019 for k in map(tuple, f[["site_no", "datetime"]].values)], bool)]
    out = pd.concat([df[~fv], direct.drop(columns="_lvl"), only_lvl], ignore_index=True)
    return out.sort_values(["site_no", "datetime"]).reset_index(drop=True)


def run_window(start: str, end: str, out: Path, bbox_5070=None, continuous: bool = True,
               tag: str = "") -> pd.DataFrame:
    """``bbox_5070`` (xmin, ymin, xmax, ymax) narrows the query and the clip to a sub-box of the
    domain, e.g. the Rainier-Tacoma corridor. ``continuous=False`` skips the 15-min recorders (field
    visits only), which is what a long-history baseline needs. ``tag`` names the request cache."""
    from src.config.domain import DOMAIN

    api_key = os.environ.get("USGS_API_KEY")
    if bbox_5070 is None:
        w, s, e, n = DOMAIN.bbox_4326
    else:
        bx0, by0, bx1, by1 = bbox_5070
        tb = Transformer.from_crs(DOMAIN.crs, "EPSG:4326", always_xy=True)
        lon, lat = tb.transform([bx0, bx0, bx1, bx1], [by0, by1, by0, by1])
        w, s, e, n = min(lon), min(lat), max(lon), max(lat)     # query box; clipped exactly below
    bb = f"{w},{s},{e},{n}"
    sess = requests.Session()
    sess.headers.update({"Accept": "application/geo+json"})
    base = {"f": "json", "limit": "10000"} | ({"api_key": api_key} if api_key else {})

    # 1) which sites have field visits / continuous series overlapping the window
    fm_sites, cont = set(), []
    for pc in _WINDOW_PARAMS:
        for f in _paginate(sess, f"{_OGC}/field-measurements-metadata/items",
                           {"f": "json", "bbox": bb, "parameter_code": pc, "limit": "10000"}):
            pr = f["properties"]
            if _overlaps(pr.get("begin"), pr.get("end"), start, end):
                fm_sites.add(pr["monitoring_location_id"])
        for f in _paginate(sess, f"{_OGC}/time-series-metadata/items",
                           {"f": "json", "bbox": bb, "parameter_code": pc, "limit": "1000"}):
            pr = f["properties"]
            if continuous and pr.get("computation_period_identifier") == "Points" and \
                    _overlaps(pr.get("begin"), pr.get("end"), start, end):
                cont.append((pr["monitoring_location_id"], pc))
    logger.info("window %s..%s: %d sites with field visits, %d continuous series", start, end,
                len(fm_sites), len(cont))

    cache = Path(f"data/raw/nwis_domain/window_{start}_{end}{tag}")  # resume after a 429 block
    cache.mkdir(parents=True, exist_ok=True)

    def _cached(name, fetch):
        f = cache / f"{name}.parquet"
        if f.exists():
            return pd.read_parquet(f)
        d = fetch()
        d.to_parquet(f, index=False)
        return d

    ids = sorted(fm_sites | {c[0] for c in cont})
    meta = _cached("site_meta", lambda: _site_meta(sess, ids, api_key))
    if not set(ids) <= set(meta.monitoring_location_id):        # site list changed: refetch
        meta = _site_meta(sess, ids, api_key)
        meta.to_parquet(cache / "site_meta.parquet", index=False)
    meta = meta.set_index("monitoring_location_id")
    # PST (UTC-8) days: [start 08:00Z, end+1 07:59:59Z] so the first and last daily means are full days
    win = f"{start}T08:00:00Z/{(pd.Timestamp(end) + pd.Timedelta(days=1)).date()}T07:59:59Z"
    recs = []

    # 2) field visits, 25 sites x both parameter codes per request (anonymous quota is small)
    def _fm(batch):
        rows = []
        for f in _paginate(sess, f"{_OGC}/field-measurements/items",
                           base | {"monitoring_location_id": ",".join(batch),
                                   "parameter_code": ",".join(_WINDOW_PARAMS), "datetime": win}):
            pr = f["properties"]
            if pr.get("value") in (None, ""):
                continue
            quals = [q.lower() for q in (pr.get("qualifier") or [])]
            rows.append({"monitoring_location_id": pr["monitoring_location_id"],
                         "datetime": pr.get("time"), "parameter_code": pr.get("parameter_code"),
                         "value_ft": float(pr["value"]), "obs_type": "field_visit", "n_raw": 1,
                         "approval_status": pr.get("approval_status"),
                         "qualifier": ";".join(quals) or None,
                         "disturbed": any(q in _DROP_QUALIFIERS for q in quals)})
        return pd.DataFrame(rows)

    fm_ids = sorted(fm_sites)
    for k in range(0, len(fm_ids), 25):
        d = _cached(f"fm_{k:04d}", lambda: _fm(fm_ids[k:k + 25]))
        recs.extend(d.to_dict("records"))
        logger.info("  field visits: sites %d-%d: %d values", k, min(k + 25, len(fm_ids)), len(d))

    # 3) continuous recorders -> daily mean (PST date)
    def _cont(mid, pc):
        fs = _paginate(sess, f"{_OGC}/continuous/items",
                       base | {"monitoring_location_id": mid, "parameter_code": pc, "datetime": win,
                               "limit": "50000"})
        if not fs:
            return pd.DataFrame()
        c = pd.DataFrame([f["properties"] for f in fs])
        c["t"] = pd.to_datetime(c["time"], utc=True)
        c["v"] = pd.to_numeric(c["value"], errors="coerce")
        c["date"] = (c["t"] - pd.Timedelta(hours=8)).dt.floor("D").dt.tz_localize(None)
        c["prov"] = c["approval_status"].fillna("") != "Approved"
        g = c.dropna(subset=["v"]).groupby("date")
        d = g.v.agg(["mean", "min", "max", "size"]).reset_index()
        d["prov"] = g.prov.any().values
        logger.info("  continuous %s %s: %d values -> %d days", mid, pc, len(c), len(d))
        return pd.DataFrame({
            "monitoring_location_id": mid,
            "datetime": [(t + pd.Timedelta(hours=20)).isoformat() + "+00:00" for t in d.date],
            "parameter_code": pc, "value_ft": d["mean"], "value_min_ft": d["min"],
            "value_max_ft": d["max"], "obs_type": "continuous_daily_mean",
            "n_raw": d["size"].astype(int),
            "approval_status": np.where(d.prov, "Provisional", "Approved"),
            "qualifier": None, "disturbed": False})

    for mid, pc in cont:
        recs.extend(_cached(f"cont_{mid}_{pc}", lambda: _cont(mid, pc)).to_dict("records"))

    df = pd.DataFrame(recs)
    if df.empty:
        raise SystemExit("no in-window NWIS water levels in the domain; nothing written")
    df = df.join(meta, on="monitoring_location_id")
    df["datetime"] = pd.to_datetime(df["datetime"], utc=True)
    df["date_pst"] = (df["datetime"] - pd.Timedelta(hours=8)).dt.floor("D").dt.tz_localize(None)

    # depth below land surface, positive down
    is_dtw = df.parameter_code == "72019"
    navd = df.vertical_datum.fillna("").str.upper().eq("NAVD88")
    alt = pd.to_numeric(df.alt_ft, errors="coerce")
    dtw_ft = np.where(is_dtw, df.value_ft, np.where(navd, alt - df.value_ft, np.nan))
    df["dtw_m"] = dtw_ft * _FT_TO_M
    for a, b in (("value_min_ft", "dtw_max_m"), ("value_max_ft", "dtw_min_m")):   # level max = dtw min
        if a in df:
            df[b] = np.where(is_dtw, df[a], alt - df[a]) * _FT_TO_M
    df["land_surface_alt_m"] = alt * _FT_TO_M
    df["alt_accuracy_m"] = pd.to_numeric(df.alt_accuracy_ft, errors="coerce") * _FT_TO_M
    df["well_depth_m"] = pd.to_numeric(df.well_depth_ft, errors="coerce") * _FT_TO_M
    df["hole_depth_m"] = pd.to_numeric(df.hole_depth_ft, errors="coerce") * _FT_TO_M

    tf = Transformer.from_crs("EPSG:4326", DOMAIN.crs, always_xy=True)
    df["x_5070"], df["y_5070"] = tf.transform(df.lon.values, df.lat.values)
    x0, y0, x1, y1 = DOMAIN.bounds()
    if bbox_5070 is not None:
        x0, y0 = max(x0, bbox_5070[0]), max(y0, bbox_5070[1])
        x1, y1 = min(x1, bbox_5070[2]), min(y1, bbox_5070[3])
    df["in_grid"] = (df.x_5070 >= x0) & (df.x_5070 < x1) & (df.y_5070 > y0) & (df.y_5070 <= y1)

    flag = pd.Series("ok", index=df.index, dtype=object)
    flag[df.dtw_m < 0] = "above_land_surface"           # flowing/artesian or bad datum: keep, flag
    flag[df.disturbed] = "disturbed_qualifier"
    flag[(~is_dtw) & (~navd)] = "datum_mismatch"
    flag[df.dtw_m.isna() & ~((~is_dtw) & (~navd))] = "missing"
    df["qc_flag"], df["qc_ok"] = flag, flag.eq("ok")
    df["site_no"] = df.monitoring_location_id.str.split("-", n=1).str[1]

    cols = ["site_no", "monitoring_location_id", "site_name", "lon", "lat", "x_5070", "y_5070",
            "in_grid", "datetime", "date_pst", "obs_type", "parameter_code", "dtw_m", "dtw_min_m",
            "dtw_max_m", "n_raw", "approval_status", "qualifier", "qc_flag", "qc_ok",
            "land_surface_alt_m", "alt_accuracy_m", "vertical_datum", "well_depth_m", "hole_depth_m"]
    df = df[[c for c in cols if c in df]].sort_values(["site_no", "datetime"]).reset_index(drop=True)
    df = df[df.in_grid & df.date_pst.between(pd.Timestamp(start), pd.Timestamp(end))].reset_index(drop=True)
    df = dedupe_field_visits(df)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out, index=False)
    bt = df.groupby("obs_type").agg(sites=("site_no", "nunique"), rows=("dtw_m", "size"))
    logger.info("wrote %s: %d rows, %d sites (in grid)\n%s\nqc: %s", out, len(df), df.site_no.nunique(),
                bt, df.qc_flag.value_counts().to_dict())
    return df


def main():
    ap = argparse.ArgumentParser(description="Download live in-domain NWIS groundwater levels")
    ap.add_argument("--window", nargs=2, metavar=("START", "END"), default=None,
                    help="long table of every observation in [START, END] (field visits + continuous "
                         "recorders), dtw below land surface, x/y EPSG:5070; skips the monthly path")
    ap.add_argument("--out-window", type=Path, default=None,
                    help="default data/processed/nwis_dtw_domain_{START}_{END}.parquet")
    ap.add_argument("--start", default="2000-01-01", help="earliest date to fetch (default 2000-01-01)")
    ap.add_argument("--out-raw", type=Path, default=Path("data/raw/nwis_domain/gwlevels_domain.parquet"))
    ap.add_argument("--out-monthly", type=Path,
                    default=Path("data/processed/nwis_gwlevels_domain_monthly.parquet"))
    ap.add_argument("--bbox-5070", type=float, nargs=4, metavar=("XMIN", "YMIN", "XMAX", "YMAX"),
                    help="with --window: only this EPSG:5070 sub-box of the domain")
    ap.add_argument("--field-visits-only", action="store_true",
                    help="with --window: skip continuous recorders")
    ap.add_argument("--pause", type=float, default=0.0,
                    help="seconds to sleep before every request (anonymous rate limit)")
    a = ap.parse_args()
    global _PAUSE_S
    _PAUSE_S = a.pause
    if a.window:
        s0, s1 = a.window
        tag = ("_bbox" if a.bbox_5070 else "") + ("_fv" if a.field_visits_only else "")
        name = "corridor" if a.bbox_5070 else "domain"
        run_window(s0, s1, a.out_window or Path(f"data/processed/nwis_dtw_{name}_{s0}_{s1}{tag}.parquet"),
                   bbox_5070=a.bbox_5070, continuous=not a.field_visits_only, tag=tag)
        return
    run(a.start, a.out_raw, a.out_monthly)


if __name__ == "__main__":
    main()
