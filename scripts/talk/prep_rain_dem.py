"""Stage the inputs of the talk movie's 3D panel: the 10 m 3DEP DEM averaged to 250 m over the
Rainier-Tacoma corridor, and Stage IV hourly precipitation (mm/h) sampled on the same grid
(nearest pixel), 2025-12-01T01 to 2025-12-16T00. Writes data/processed/talk/rain_dem.npz.

    PYTHONPATH=. python scripts/talk/prep_rain_dem.py

Produced with AI assistance (Claude Code)."""
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from rasterio.enums import Resampling
from rasterio.warp import transform as wtransform
from rasterio.windows import from_bounds

BOX = (-2000000, 2900000, -1925000, 2985000)
CELL = 250.0


def main():
    x0, y0, x1, y1 = BOX
    nx, ny = int((x1 - x0) / CELL), int((y1 - y0) / CELL)
    with rasterio.open("data/raw/dem/3dep_10m_domain_5070.tif") as r:
        dem = r.read(1, window=from_bounds(x0, y0, x1, y1, r.transform), out_shape=(ny, nx),
                     resampling=Resampling.average).astype("float32")
        if r.nodata is not None:
            dem[dem == r.nodata] = np.nan
    xc = x0 + (np.arange(nx) + 0.5) * CELL
    yc = y1 - (np.arange(ny) + 0.5) * CELL
    X, Y = np.meshgrid(xc, yc)
    times = pd.date_range("2025-12-01T01", "2025-12-16T00", freq="h")
    files = [Path(f"data/raw/stage4/ST4.{t:%Y%m%d%H}.01h.grib") for t in times]
    with rasterio.open(files[0]) as r:
        xs, ys = wtransform("EPSG:5070", r.crs, X.ravel(), Y.ravel())
        rr, cc = (np.asarray(v).reshape(ny, nx) for v in rasterio.transform.rowcol(r.transform, xs, ys))
    r0, r1, c0, c1 = rr.min(), rr.max() + 1, cc.min(), cc.max() + 1
    rain = np.empty((len(files), ny, nx), dtype="float32")
    for k, f in enumerate(files):
        with rasterio.open(f) as r:
            a = r.read(1, window=((r0, r1), (c0, c1))).astype("float32")
        v = a[rr - r0, cc - c0]
        rain[k] = np.where((v < 0) | (v > 500), 0.0, v)
    out = Path("data/processed/talk")
    out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out / "rain_dem.npz", dem=dem, rain=rain, x=xc, y=yc,
                        times=times.values.astype("datetime64[s]").astype("int64"))
    print("dem", dem.shape, np.nanmin(dem), np.nanmax(dem), "rain max", rain.max(),
          "storm total max mm", rain.sum(0).max())


if __name__ == "__main__":
    main()
