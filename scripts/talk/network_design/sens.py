"""Variance reduction of the soil-moisture and water-table anomalies as sensor networks are added.

Linear-Gaussian design calculation with src.models.observability: Matern priors from
PRIOR_HYPERPARAMETERS, footprints and noise from STREAMS, revisit discounted with the OU temporal
resolution (noise / rho^2). DA test zone, 1 km cells in EPSG:5070. Synthetic: no data values are
used, only sensor locations. Reads fetch_inputs.py's files in the work folder ($NETMAP_WORK,
default data/processed/talk/netmap) and writes sens.npz and sens_summary.json there.
Produced with AI assistance (Claude Code).
"""
import io
import json
import os
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import Transformer
from shapely import contains_xy

REPO = Path(__file__).resolve().parents[3]
WORK = Path(os.environ.get("NETMAP_WORK", REPO / "data/processed/talk/netmap"))
os.chdir(WORK)
sys.path.insert(0, str(REPO))
from src.models import observability as ob  # noqa: E402

X0, Y0, X1, Y1 = -2000000, 2900000, -1925000, 2985000
D = 1000.0
xs = np.arange(X0 + D / 2, X1, D)
ys = np.arange(Y0 + D / 2, Y1, D)
XX, YY = np.meshgrid(xs, ys)
coords_km = np.c_[XX.ravel(), YY.ravel()] / 1000.0
to5070 = Transformer.from_crs(4326, 5070, always_xy=True)
to4326 = Transformer.from_crs(5070, 4326, always_xy=True)

# land mask at the cell centres (Puget Sound off): GMT full-resolution shoreline
import pygmt  # noqa: E402
lon_c, lat_c = to4326.transform(XX.ravel(), YY.ravel())
pts = pd.DataFrame({"x": lon_c, "y": lat_c})
land = pygmt.select(data=pts, resolution="f", mask="s/k/s/k/s")   # keep land and islands
land_idx = set(zip(np.round(land.x, 7), np.round(land.y, 7)))
LAND = np.array([(round(a, 7), round(b, 7)) in land_idx for a, b in zip(lon_c, lat_c)])
print("land cells", LAND.sum(), "of", LAND.size)


def inzone(x, y):
    return (x >= X0) & (x <= X1) & (y >= Y0) & (y <= Y1)


# ---- sensors ----------------------------------------------------------------------------------
sm = pd.read_parquet(f"{REPO}/data/processed/insitu_sm_daily_per_depth.parquet").drop_duplicates("station")
sm = sm[inzone(sm.x_5070, sm.y_5070)]
w25 = pd.read_parquet(f"{REPO}/data/processed/nwis_dtw_corridor_2025-01-01_2026-06-30_bbox.parquet")
w25 = w25[inzone(w25.x_5070, w25.y_5070)].drop_duplicates("site_no")
txt = [l for l in open("gauges.rdb").read().splitlines() if not l.startswith("#")]
gau = pd.read_csv(io.StringIO("\n".join([txt[0]] + txt[2:])), sep="\t", dtype={"site_no": str})
gau["x"], gau["y"] = to5070.transform(gau.dec_long_va.values, gau.dec_lat_va.values)
basins = gpd.read_file(f"{REPO}/data/processed/gauge_basins_corridor.gpkg")
gn = pd.read_csv("gnss_active_2026.csv")
gn["x"], gn["y"] = to5070.transform(gn.lon.values, gn.lat.values)
gn = gn[inzone(gn.x, gn.y)]
seis = pd.DataFrame(json.load(open("corridor_velocity_stations.json"))["stations"])
seis = seis[inzone(seis.x_5070, seis.y_5070)]
DVV = ["CRBN", "PR04", "SIFT", "WOW", "GTWY", "KAUT"]
dvv = seis[seis.station.isin(DVV)]
print(f"in zone: SM {len(sm)}, wells 2025-26 {len(w25)}, gauges {len(gau)}, GNSS {len(gn)}, "
      f"seismic {len(seis)} (dv/v {len(dvv)})")

S = {s.name: s for s in ob.STREAMS}
TAU = ob.TEMPORAL_TAU_DAYS


def rows_points(xy_m, width_km):
    return [ob.point_footprint(coords_km, np.asarray(p) / 1000.0, width_km) for p in xy_m]


def noise(stream, state, n, revisit=None):
    """Noise variance in units of the prior variance, inflated by the temporal discount."""
    tr = float(ob.temporal_resolution(stream.revisit_days if revisit is None else revisit, TAU[state]))
    return np.full(n, stream.noise / max(tr, 1e-6))


# ---- operators per network ---------------------------------------------------------------------
net = {}
# 1 soil-moisture probes -> soil moisture
G = rows_points(sm[["x_5070", "y_5070"]].values, 0.5)
net["probes"] = ("soil_moisture", G, noise(S["SNOTEL / SCAN θ"], "soil_moisture", len(G)))
# 2 wells with 2025-26 data -> water table. The one site has a single field visit in 18 months:
# revisit taken as the 548-day record length.
G = rows_points(w25[["x_5070", "y_5070"]].values, 0.5)
net["wells"] = ("gwl", G, noise(S["NWIS wells"], "gwl", len(G), revisit=548.0))
# 3 gauges -> basin-mean water table (each basin rasterized on the grid)
G = []
for _, b in basins.iterrows():
    inside = contains_xy(b.geometry, XX.ravel(), YY.ravel()) & LAND
    if inside.sum() == 0:
        continue
    G.append(inside / inside.sum())
net["gauges"] = ("gwl", G, noise(S["USGS gauges"], "gwl", len(G)))
# 4 GNSS-IR -> soil moisture
G = rows_points(gn[["x", "y"]].values, 0.5)
net["gnss"] = ("soil_moisture", G, noise(S["GNSS-IR / GNSS-TEC precipitable water"], "soil_moisture", len(G)))
# 5 dv/v at 4-8 Hz -> water table, a kernel about 8 km across (sigma 2 km)
G = rows_points(dvv[["x_5070", "y_5070"]].values, 2.0)
# Köpfli's dv/v is a daily product, so the revisit is 1 day, not the stream's hourly default.
net["dvv"] = ("gwl", G, noise(S["Seismic dv/v"], "gwl", len(G), revisit=1.0))
G = rows_points(seis[["x_5070", "y_5070"]].values, 2.0)
net["dvv_all"] = ("gwl", G, noise(S["Seismic dv/v"], "gwl", len(G), revisit=1.0))
# 6 SMAP, 9 km posting -> soil moisture
G = list(ob.satellite_footprints(coords_km, 9.0, LAND))
net["smap"] = ("soil_moisture", G, noise(S["SMAP (retrieval)"], "soil_moisture", len(G)))
# 7 NISAR, 200 m pixels: every 1 km land cell observed (no averaging credit taken)
G = [np.eye(1, LAND.size, i)[0] for i in np.flatnonzero(LAND)]
net["nisar"] = ("soil_moisture", G, noise(S["NISAR Beta SM v1 (retrieval)"], "soil_moisture", len(G)))

STAGES = [("1 probes", ["probes"]),
          ("2 + wells", ["probes", "wells"]),
          ("3 + gauges", ["probes", "wells", "gauges"]),
          ("4 + GNSS", ["probes", "wells", "gauges", "gnss"]),
          ("5 + dv/v (6 stations)", ["probes", "wells", "gauges", "gnss", "dvv"]),
          ("5b + dv/v (45 stations)", ["probes", "wells", "gauges", "gnss", "dvv_all"]),
          ("6 + SMAP", ["probes", "wells", "gauges", "gnss", "dvv", "smap"]),
          ("7 + NISAR", ["probes", "wells", "gauges", "gnss", "dvv", "smap", "nisar"])]

prior = {"soil_moisture": ob.prior_for_state("soil_moisture_anomaly"),
         "gwl": ob.prior_for_state("water_table_head_anomaly")}
C = {k: p.cov(coords_km) for k, p in prior.items()}

out = {"x": xs, "y": ys, "land": LAND.reshape(XX.shape)}
summary = {}
for label, nets in STAGES:
    for state in ("soil_moisture", "gwl"):
        Gs = [np.asarray(net[n][1]) for n in nets if net[n][0] == state and len(net[n][1])]
        if not Gs:
            R = np.zeros(LAND.size)
        else:
            Gm = np.vstack(Gs)
            nv = np.concatenate([net[n][2] for n in nets if net[n][0] == state and len(net[n][1])])
            R, _ = ob.variance_reduction_ratio(C[state], Gm, nv * C[state][0, 0])
        R = np.where(LAND, R, np.nan)
        key = f"{label.split()[0]}_{state}"
        out[key] = R.reshape(XX.shape)
        summary[key] = float(np.nanmean(R))
    print(f"{label:26s} soil moisture {summary[label.split()[0] + '_soil_moisture']:.3f}  "
          f"water table {summary[label.split()[0] + '_gwl']:.3f}")
np.savez_compressed("sens.npz", **out)
json.dump(summary, open("sens_summary.json", "w"), indent=1)
