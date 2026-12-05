"""Download NCEP Stage IV hourly precipitation (GRIB) from the Iowa Environmental Mesonet archive.

Stage IV is the NCEP/EMC multi-sensor (radar + gauge) analysis on the 4.76 km HRAP polar
stereographic grid; the hourly file ST4.YYYYMMDDHH.01h.grib holds the accumulation over the hour
ending at HH UTC. On the US West Coast the hourly field comes from the RFC QPE; the 6-hourly
NWRFC product is the quality-controlled one, so hourly totals can be revised later.

    python scripts/fetch_stage4_hourly.py --start 2025-12-01T01 --end 2025-12-16T00

Writes data/raw/stage4/ST4.YYYYMMDDHH.01h.grib; skips files already present.

Produced with AI assistance (Claude Code)."""
from __future__ import annotations

import argparse
import time
from pathlib import Path

import pandas as pd
import requests

URL = "https://mesonet.agron.iastate.edu/archive/data/{t:%Y/%m/%d}/stage4/ST4.{t:%Y%m%d%H}.01h.grib"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True, help="first hour ending, UTC, e.g. 2025-12-01T01")
    ap.add_argument("--end", required=True, help="last hour ending, UTC")
    ap.add_argument("--out", default="data/raw/stage4")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    s = requests.Session()
    s.headers["User-Agent"] = "gwl-space-time-smooth research client"
    missing = []
    for t in pd.date_range(a.start, a.end, freq="h"):
        f = out / f"ST4.{t:%Y%m%d%H}.01h.grib"
        if f.exists() and f.stat().st_size > 0:
            continue
        for attempt in range(4):
            try:
                r = s.get(URL.format(t=t), timeout=60)
                if r.status_code == 404:
                    missing.append(f.name)
                    break
                r.raise_for_status()
                f.write_bytes(r.content)
                break
            except requests.RequestException:
                time.sleep(10 * (attempt + 1))
        else:
            missing.append(f.name)
    print(f"done; {len(missing)} missing:", missing[:20])


if __name__ == "__main__":
    main()
