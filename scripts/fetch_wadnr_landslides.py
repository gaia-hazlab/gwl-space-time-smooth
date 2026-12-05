"""Download WA DNR "Recently Reported Landslides in Washington State" for one water year.

The same public ArcGIS feature service the GAIA dashboard shows as "WA DNR landslides WY2025"
(gaia-hazlab/gaia-dashboard, catalog/washington.toml).

    python scripts/fetch_wadnr_landslides.py --water-year 2025-2026

Writes data/raw/wadnr_landslides/recent_landslides_wy<water-year>.geojson (EPSG:4326).

Reading the records: DATE_SHOWN is the event date for road and field reports, but the date of
mapping for imagery-based records (Sentinel-2, Planet, the WGS "Clearinghouse December 2025 storm"
flights, USGS UAV), which can be months after the event. Reports come mostly from roads, so they
over-represent road-fill and culvert failures and under-represent roadless slopes.

Produced with AI assistance (Claude Code)."""
from __future__ import annotations

import argparse
from pathlib import Path

import requests

URL = ("https://services.arcgis.com/4x406oNViizbGo13/arcgis/rest/services/"
       "Recently_Reported_Landslides_in_Washington_State/FeatureServer/0/query")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--water-year", default="2025-2026")
    a = ap.parse_args()
    out = Path("data/raw/wadnr_landslides")
    out.mkdir(parents=True, exist_ok=True)
    r = requests.get(URL, params={"where": f"WATER_YEAR = '{a.water_year}'", "outFields": "*",
                                  "f": "geojson"}, timeout=120)
    r.raise_for_status()
    f = out / f"recent_landslides_wy{a.water_year}.geojson"
    f.write_bytes(r.content)
    print("wrote", f, len(r.json()["features"]), "features")


if __name__ == "__main__":
    main()
