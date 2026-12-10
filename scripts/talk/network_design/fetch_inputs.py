"""Fetch the public inputs of the network-design slides into the work folder.

GNSS sites with data in 2026 (EarthScope web services), the locations of the 12 USGS gauges whose
basins are in data/processed/gauge_basins_corridor.gpkg (USGS water services), the seismic
stations of the corridor (corridor_velocity_stations.json from the dv/v design review, PR #375),
and 3 arc-second relief for the map (GMT earth_relief). Station locations only; no measurements.

Usage: python scripts/talk/network_design/fetch_inputs.py   (work folder: $NETMAP_WORK, default
data/processed/talk/netmap). Produced with AI assistance (Claude Code).
"""
import io
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pygmt

REPO = Path(__file__).resolve().parents[3]
WORK = Path(os.environ.get("NETMAP_WORK", REPO / "data/processed/talk/netmap"))
WORK.mkdir(parents=True, exist_ok=True)
REG = [-122.76, -121.30, 46.52, 47.56]
UA = {"User-Agent": "gwl-space-time-smooth network-design script"}


def get(url, tries=5):
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r:
                return r.read().decode()
        except urllib.error.HTTPError as e:      # water services answers 503 when busy
            if e.code < 500 or k == tries - 1:
                raise
            time.sleep(15 * (k + 1))


# GNSS: every EarthScope site near the zone; keep those with data in 2026
txt = get("https://web-services.unavco.org/gps/metadata/sites/v1?minlatitude=46.65&maxlatitude=47.40"
          "&minlongitude=-122.70&maxlongitude=-121.30&summary=true")
(WORK / "gnss_summary.csv").write_text(txt)
gn = pd.read_csv(io.StringIO(txt), comment="#", header=None,
                 names=["ID", "name", "lat", "lon", "h", "start", "stop"])
gn["stop"] = pd.to_datetime(gn.stop)
n_all = gn.ID.nunique()
gn = gn[gn.stop >= pd.Timestamp("2026-01-01", tz="UTC")].sort_values("stop").drop_duplicates("ID", keep="last")
gn[["ID", "name", "lat", "lon", "h", "stop"]].sort_values("ID").to_csv(WORK / "gnss_active_2026.csv", index=False)
print("GNSS sites", n_all, "with 2026 data", len(gn))   # one row per session: keep the latest

# USGS gauges: the outlets of the corridor basins
sites = sorted(gpd.read_file(REPO / "data/processed/gauge_basins_corridor.gpkg").site_no.astype(str))
(WORK / "gauges.rdb").write_text(
    get("https://waterservices.usgs.gov/nwis/site/?format=rdb&siteStatus=all&sites=" + ",".join(sites)))
print("gauges", len(sites))

# seismic stations: on main once PR #375 merges, else from its branch
rel = "docs/reviews/2026-12-06-dvv-assimilation-design/corridor_velocity_stations.json"
if (REPO / rel).exists():
    stations = (REPO / rel).read_text()
else:
    stations = subprocess.run(["git", "-C", str(REPO), "show", f"origin/overnight/c-dvv-operator:{rel}"],
                              check=True, capture_output=True, text=True).stdout
(WORK / "corridor_velocity_stations.json").write_text(stations)
print("seismic stations", len(json.loads(stations)["stations"]))

# relief for the map
pygmt.datasets.load_earth_relief(resolution="03s", region=REG).to_netcdf(WORK / "relief03s.nc")
print("relief written")
