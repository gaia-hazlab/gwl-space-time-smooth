"""Write sensor locations, gauge basins and lon/lat sensitivity grids for maps.py.

maps.py draws with GMT, which aborts with a heap error when pyarrow or GDAL readers load first in
the same process, so everything those readers touch is converted here to text and netCDF.
Work folder: $NETMAP_WORK (default data/processed/talk/netmap). Produced with AI assistance (Claude Code).
"""
import io
import json
import os
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import Transformer

REPO = Path(__file__).resolve().parents[3]
WORK = Path(os.environ.get("NETMAP_WORK", REPO / "data/processed/talk/netmap"))
os.chdir(WORK)
X0, Y0, X1, Y1 = -2000000, 2900000, -1925000, 2985000
to5070 = Transformer.from_crs(4326, 5070, always_xy=True)
to4326 = Transformer.from_crs(5070, 4326, always_xy=True)
def inzone(x, y): return (x >= X0) & (x <= X1) & (y >= Y0) & (y <= Y1)

def lonlat(df):
    if "lon" not in df:
        df["lon"], df["lat"] = to4326.transform(df.x_5070.values, df.y_5070.values)
    return df

sm = pd.read_parquet(f"{REPO}/data/processed/insitu_sm_daily_per_depth.parquet").drop_duplicates("station")
sm = lonlat(sm[inzone(sm.x_5070, sm.y_5070)].copy())
w25 = pd.read_parquet(f"{REPO}/data/processed/nwis_dtw_corridor_2025-01-01_2026-06-30_bbox.parquet")
w25 = lonlat(w25[inzone(w25.x_5070, w25.y_5070)].drop_duplicates("site_no").copy())
fv = pd.read_parquet(f"{REPO}/data/processed/nwis_dtw_corridor_1980-01-01_2026-06-30_bbox_fv.parquet")
fv = lonlat(fv[inzone(fv.x_5070, fv.y_5070)].drop_duplicates("site_no").copy())
txt = [l for l in open("gauges.rdb").read().splitlines() if not l.startswith("#")]
gau = pd.read_csv(io.StringIO("\n".join([txt[0]] + txt[2:])), sep="\t", dtype={"site_no": str})
gau = gau.rename(columns={"dec_long_va": "lon", "dec_lat_va": "lat"})
gn = pd.read_csv("gnss_active_2026.csv")
gx, gy = to5070.transform(gn.lon.values, gn.lat.values)
gn = gn[inzone(gx, gy)]
seis = pd.DataFrame(json.load(open("corridor_velocity_stations.json"))["stations"])
seis = lonlat(seis[inzone(seis.x_5070, seis.y_5070)].copy())
DVV = ["CRBN", "PR04", "SIFT", "WOW", "GTWY", "KAUT"]
seis["dvv"] = seis.station.isin(DVV)
for name, df, cols in (("sm", sm, ["lon", "lat", "station"]), ("w25", w25, ["lon", "lat", "site_no"]),
                       ("fv", fv, ["lon", "lat", "site_no"]), ("gau", gau, ["lon", "lat", "site_no"]),
                       ("gn", gn, ["lon", "lat", "ID"]), ("seis", seis, ["lon", "lat", "station", "dvv"])):
    df[cols].to_csv(f"pts_{name}.csv", index=False)
    print(name, len(df))
b = gpd.read_file(f"{REPO}/data/processed/gauge_basins_corridor.gpkg").to_crs(4326)
with open("basins.gmt", "w") as f:
    for g in b.geometry:
        for poly in getattr(g, "geoms", [g]):
            f.write(">\n")
            for x, y in np.asarray(poly.exterior.coords):
                f.write(f"{x:.5f} {y:.5f}\n")
print("basins", len(b))

# sensitivity grids on lon/lat
import xarray as xr
from scipy.interpolate import griddata
REG = [-122.74, -121.32, 46.53, 47.545]
S = np.load("sens.npz")
XX, YY = np.meshgrid(S["x"], S["y"])
lonc, latc = to4326.transform(XX.ravel(), YY.ravel())
glon = np.arange(REG[0], REG[1] + 1e-9, 0.004)
glat = np.arange(REG[2], REG[3] + 1e-9, 0.004)
GL, GA = np.meshgrid(glon, glat)
for key in S.files:
    if key in ("x", "y", "land"):
        continue
    v = S[key].ravel()
    ok = np.isfinite(v)
    z = griddata(np.c_[lonc[ok], latc[ok]], v[ok], (GL, GA), method="linear")
    da = xr.DataArray(z.astype("float32"), coords={"lat": glat, "lon": glon}, dims=("lat", "lon"), name="z")
    da.lon.attrs.update(units="degrees_east"); da.lat.attrs.update(units="degrees_north")
    da.to_netcdf(f"grid_{key}.nc")
print("grids", [k for k in S.files])
