"""Network build-up slides for the AGU talk: GMT relief map of the DA test zone with each sensor
network added in turn, the variance reduction of the soil-moisture and water-table anomalies
(sens.npz from sens.py), the zone-mean growth, SMAP and NISAR at native resolution, and a
sampling timeline. Each PNG is a full 13.333 x 7.5 in slide at 288 dpi (3840 x 2160); no text is
under 14 pt. Reads the work folder ($NETMAP_WORK) and writes to $NETMAP_OUT (default png/ in it).
Usage: python maps.py [1 2 3 4 5 5b 6 7 8]. Produced with AI assistance (Claude Code).
"""
import json
import os
from pathlib import Path

import pygmt

REPO = Path(__file__).resolve().parents[3]
WORK = Path(os.environ.get("NETMAP_WORK", REPO / "data/processed/talk/netmap"))
os.chdir(WORK)

# GMT must load its libraries before pandas/pyarrow do, or grdimage aborts with a heap error
_warm = pygmt.Figure()
_warm.basemap(region=[0, 1, 0, 1], projection="X1c", frame="+n")
_warm.grdimage(grid="relief03s.nc", region=[-122, -121.9, 47, 47.1], projection="M1c")
del _warm

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from pyproj import Transformer  # noqa: E402

OUT = os.environ.get("NETMAP_OUT", "png")
os.makedirs(OUT, exist_ok=True)
W, H = 33.867, 19.05                       # slide, cm
REG = [-122.74, -121.32, 46.53, 47.545]
MAPW = 14.4
X0, Y0, X1, Y1 = -2000000, 2900000, -1925000, 2985000
to4326 = Transformer.from_crs(5070, 4326, always_xy=True)
to5070 = Transformer.from_crs(4326, 5070, always_xy=True)

C_PROBE, C_WELL, C_GAUGE, C_GNSS, C_SEIS = "#257de0", "#e0662a", "#7d5bc9", "#1f9e89", "#b5302a"
INK, INK2 = "#191919", "#666666"
CONF = dict(FONT_ANNOT_PRIMARY="14p,Helvetica,#666666", FONT_LABEL="14p,Helvetica,#666666",
            MAP_FRAME_TYPE="plain", MAP_FRAME_PEN="0.8p,#9c9c9c", MAP_TICK_PEN_PRIMARY="0.6p,#9c9c9c",
            MAP_GRID_PEN_PRIMARY="0.5p,#dcdcdc", MAP_ANNOT_OFFSET_PRIMARY="4p", MAP_TICK_LENGTH_PRIMARY="0p",
            COLOR_HSV_MIN_S="0", COLOR_HSV_MAX_S="0", FONT_ANNOT_SECONDARY="14p,Helvetica,#666666")

# ---- data (prep.py writes these; keep pyarrow and GDAL readers out of this process) --------------
zone = np.array([to4326.transform(x, y) for x, y in
                 [(X0, Y0), (X1, Y0), (X1, Y1), (X0, Y1), (X0, Y0)]])
sm = pd.read_csv("pts_sm.csv"); w25 = pd.read_csv("pts_w25.csv"); fv = pd.read_csv("pts_fv.csv")
gau = pd.read_csv("pts_gau.csv"); gn = pd.read_csv("pts_gn.csv"); seis = pd.read_csv("pts_seis.csv")
sd, so = seis[seis.dvv], seis[~seis.dvv]
N = dict(sm=len(sm), w25=len(w25), fv=len(fv), gau=len(gau), gn=len(gn), seis=len(seis), dvv=len(sd))
print(N)

relief = "relief03s.nc"
shade = "shade03s_e04.nc"
if not os.path.exists(shade):
    pygmt.grdgradient(grid=relief, azimuth=315, normalize="e0.4", outgrid=shade)
pygmt.makecpt(cmap="#f7f7f7,#b4b4b4", series=[0, 4400], output="relief.cpt", continuous=True, background=True)
for name, top in (("sm", "#0b3c78"), ("wt", "#7a2e0c")):
    mid = C_PROBE if name == "sm" else C_WELL
    pygmt.makecpt(cmap=f"white,{mid},{top}", series=[0, 1], continuous=True, output=f"{name}.cpt")

# dim everything outside the zone: one polygon with the zone as a hole
with open("dim.txt", "w") as f:
    f.write("> -Pp\n")
    for x, y in [(REG[0], REG[2]), (REG[1], REG[2]), (REG[1], REG[3]), (REG[0], REG[3]), (REG[0], REG[2])]:
        f.write(f"{x} {y}\n")
    f.write("> -Ph\n")
    for x, y in zone[::-1]:
        f.write(f"{x} {y}\n")

summ = json.load(open("sens_summary.json"))


def to_grid(key):
    return f"grid_{key}.nc"


# ---- drawing helpers --------------------------------------------------------------------------
class Page:
    def __init__(self):
        self.fig = pygmt.Figure()
        self.ox = self.oy = 0.0
        self.fig.plot(x=[0, W, W, 0], y=[0, 0, H, H], region=[0, W, 0, H], projection=f"X{W}c/{H}c",
                      fill="white", close=True, no_clip=True)
        pygmt.config(**CONF)

    def at(self, x, y):
        self.fig.shift_origin(xshift=f"{x - self.ox}c", yshift=f"{y - self.oy}c")
        self.ox, self.oy = x, y

    def text(self, x, y, s, font="14p,Helvetica,#191919", just="BL"):
        self.at(0, 0)
        self.fig.text(x=x, y=y, text=s, font=font, justify=just, region=[0, W, 0, H],
                      projection=f"X{W}c/{H}c", no_clip=True)


def base_map(p, width, frame, sensors_k=0, dim=True, labels=True):
    f = p.fig
    proj = f"M{width}c"
    f.basemap(region=REG, projection=proj, frame=frame)
    f.grdimage(grid=relief, shading=shade, cmap="relief.cpt")
    f.coast(water="#d6e5f3", shorelines="0.5p,#8fb0cf", rivers="r/0.6p,#9dbbd8", resolution="f")
    return proj


def overlay(p, k, small=False, allseis=False):
    """Networks up to stage k (1 probes, 2 wells, 3 gauges, 4 GNSS, 5 seismic)."""
    f = p.fig
    s = 0.6 if small else 1.0
    if k >= 2 and not small:
        f.plot(x=fv.lon, y=fv.lat, style="c0.06c", fill="#a6a6a6")
    if k >= 3:
        f.plot(data="basins.gmt", pen=f"{0.9 * s}p,{C_GAUGE}@30")
    if k >= 5:
        if allseis:
            f.plot(x=so.lon, y=so.lat, style=f"t{0.38 * s}c", fill=C_SEIS + "@45", pen=f"{1.3 * s}p,{C_SEIS}")
        else:
            f.plot(x=so.lon, y=so.lat, style=f"t{0.38 * s}c", fill="white", pen=f"{1.3 * s}p,{C_SEIS}")
        f.plot(x=sd.lon, y=sd.lat, style=f"t{0.46 * s}c", fill=C_SEIS, pen=f"{0.8 * s}p,white")
    if k >= 4:
        f.plot(x=gn.lon, y=gn.lat, style=f"d{0.42 * s}c", fill=C_GNSS, pen=f"{0.8 * s}p,white")
    if k >= 3:
        f.plot(x=gau.lon, y=gau.lat, style=f"i{0.44 * s}c", fill=C_GAUGE, pen=f"{0.8 * s}p,white")
    if k >= 2:
        f.plot(x=w25.lon, y=w25.lat, style=f"s{0.44 * s}c", fill=C_WELL, pen=f"{0.8 * s}p,white")
    if k >= 1:
        f.plot(x=sm.lon, y=sm.lat, style=f"c{0.44 * s}c", fill=C_PROBE, pen=f"{0.8 * s}p,white")


def legend(p, k, whatif=False):
    rows = []
    if k >= 1:
        rows.append(f"S 0.3c c 0.36c {C_PROBE} 0.6p,white 0.7c soil-moisture probe ({N['sm']})")
    if k >= 2:
        rows.append(f"S 0.3c s 0.36c {C_WELL} 0.6p,white 0.7c well with 2025-26 data ({N['w25']})")
        rows.append(f"S 0.3c c 0.10c #a6a6a6 - 0.7c older well, level only ({N['fv']:,})")
    if k >= 3:
        rows.append(f"S 0.3c i 0.38c {C_GAUGE} 0.6p,white 0.7c river gauge and basin ({N['gau']})")
    if k >= 4:
        rows.append(f"S 0.3c d 0.36c {C_GNSS} 0.6p,white 0.7c GNSS, 2026 data ({N['gn']})")
    if k >= 5:
        rows.append(f"S 0.3c t 0.40c {C_SEIS} 0.6p,white 0.7c seismic station with dv/v ({N['dvv']})")
        if whatif:
            rows.append(f"S 0.3c t 0.34c {C_SEIS}@45 1.1p,{C_SEIS} 0.7c seismic station, dv/v assumed ({N['seis'] - N['dvv']})")
        else:
            rows.append(f"S 0.3c t 0.34c white 1.1p,{C_SEIS} 0.7c seismic station, no dv/v yet ({N['seis'] - N['dvv']})")
    if rows:
        with open("legend.txt", "w") as fh:
            fh.write("\n".join(rows) + "\n")
        with pygmt.config(FONT_ANNOT_PRIMARY="14p,Helvetica,#191919"):
            p.fig.legend(spec="legend.txt", position="jTL+o0.15c/0.15c", box="+gwhite@10+p0.5p,#c2c2c2+r0.1c")


def places(p):
    f = p.fig
    f.plot(x=[-121.7603], y=[46.8529], style="c0.18c", fill=INK)
    f.text(x=-121.7603, y=46.8529, text="Mount Rainier", font="14p,Helvetica,#191919=3p,white",
           justify="TL", offset="0.15c/-0.1c")
    f.text(x=-121.7603, y=46.8529, text="Mount Rainier", font="14p,Helvetica,#191919", justify="TL",
           offset="0.15c/-0.1c")
    f.plot(x=[-122.444], y=[47.253], style="s0.16c", fill=INK)
    for fnt in ("14p,Helvetica,#191919=3p,white", "14p,Helvetica,#191919"):
        f.text(x=-122.444, y=47.253, text="Tacoma", font=fnt, justify="TR", offset="-0.12c/-0.12c")


STAGES = ["1", "2", "3", "4", "5", "6", "7"]
SHORT = ["probes", "+ wells", "+ gauges", "+ GNSS", "+ dv/v", "+ SMAP", "+ NISAR"]


def growth(p, k, x, y, w=15.9, h=3.5, whatif=False):
    p.at(x, y)
    f = p.fig
    f.basemap(region=[0.45, 7.55, 0, 1], projection=f"X{w}c/{h}c",
              frame=["W", "ya0.5f0.25g0.5+lzone mean"])
    for i, st in enumerate(STAGES, start=1):
        for dx, state, col in ((-0.19, "soil_moisture", C_PROBE), (0.19, "gwl", C_WELL)):
            v = summ[f"{st}_{state}"]
            if i > k:
                continue
            nominal = state == "soil_moisture" and i >= 6
            fill = f"p8+r300+f{col}+bwhite" if nominal else col
            f.plot(x=[i + dx], y=[max(v, 0.004)], style="b0.34c+b0", fill=fill, pen=f"0.6p,{col}")
            if i == k and not (whatif and state == "gwl"):
                left = state == "soil_moisture"
                f.text(x=i + dx + (0.12 if left else -0.12), y=v + 0.04, text=f"{v:.2f}",
                       font="14p,Helvetica-Bold,#191919", justify="RB" if left else "LB", no_clip=True)
        f.text(x=i, y=-0.08, text=SHORT[i - 1], justify="CT", no_clip=True,
               font=f"14p,Helvetica{'-Bold' if i == k else ''},{INK if i <= k else '#9c9c9c'}")
    if whatif:
        v = summ["5b_gwl"]
        f.plot(x=[5.19], y=[v], style="b0.34c+b0", pen=f"1.2p,{C_WELL},-")
        f.text(x=5.07, y=v + 0.04, text=f"{v:.2f} if all 45", font="14p,Helvetica-Bold,#191919",
               justify="LB", no_clip=True)
    # key, top left of the chart
    f.plot(x=[0.75], y=[0.93], style="s0.3c", fill=C_PROBE)
    f.text(x=0.75, y=0.93, text="soil moisture", font="14p,Helvetica,#191919", justify="LM", offset="0.3c/0c")
    f.plot(x=[2.25], y=[0.93], style="s0.3c", fill=C_WELL)
    f.text(x=2.25, y=0.93, text="water table", font="14p,Helvetica,#191919", justify="LM", offset="0.3c/0c")
    if k >= 6:
        f.plot(x=[3.65], y=[0.93], style="s0.3c", fill=f"p8+r300+f{C_PROBE}+bwhite", pen=f"0.6p,{C_PROBE}")
        f.text(x=3.65, y=0.93, text="nominal (flagged here)", font="14p,Helvetica,#191919",
               justify="LM", offset="0.3c/0c")


def sens_panels(p, k, x, y, pw=7.5, gap=0.9, st=None):
    st = st or STAGES[k - 1]
    for j, (state, cpt, title) in enumerate((("soil_moisture", "sm.cpt", "Soil moisture"),
                                             ("gwl", "wt.cpt", "Water table"))):
        p.at(x + j * (pw + gap), y)
        f = p.fig
        f.basemap(region=REG, projection=f"M{pw}c", frame=["wsne"])
        f.grdimage(grid=relief, shading=shade, cmap="relief.cpt")
        f.grdimage(grid=to_grid(f"{st}_{state}"), cmap=cpt, nan_transparent=True, transparency=8)
        f.coast(water="#d6e5f3", shorelines="0.4p,#8fb0cf", resolution="f")
        f.plot(data="dim.txt", fill="white@25")
        f.plot(x=zone[:, 0], y=zone[:, 1], pen="0.8p,#666666")
        overlay(p, min(k, 5), small=True, allseis=(st == "5b"))
        v = summ[f"{st}_{state}"]
        note = " (nominal)" if state == "soil_moisture" and k >= 6 else ""
        f.text(x=REG[0], y=REG[3], text=f"{title}: {v:.2f}{note}", font="16p,Helvetica-Bold,#191919",
               justify="BL", offset="0c/0.2c", no_clip=True)
        f.colorbar(cmap=cpt, position=f"JBC+w{pw - 1.5}c/0.28c+h+o0c/0.3c", frame=["xa0.5f0.25+lshare of variance removed"])


TITLES = {
    1: ("Soil-moisture probes",
        "3 SNOTEL sites, 5-81 cm, hourly. All three sit high on the mountain."),
    2: ("+ Wells",
        "1 well has 2025-26 data, and that is one field visit (August 2025). Older wells set the level, not its change."),
    3: ("+ River gauges",
        "12 USGS gauges, every 15 minutes. Baseflow averages the water table over each basin."),
    4: ("+ GNSS reflectometry",
        "9 stations with 2026 data, 7 high on Rainier. Top ~5 cm, daily; needs sparse vegetation."),
    5: ("+ Seismic dv/v",
        f"dv/v at 6 stations today; {N['seis'] - N['dvv']} more in the zone. 4-8 Hz, a kernel ~8 km across: water table, not root zone."),
    6: ("+ SMAP",
        "9 km cells from a ~40 km footprint, every 2-3 days, top ~5 cm. Here every retrieval is flagged (conifer forest)."),
    "5b": ("What if every seismic station had dv/v?",
           "All 45 stations in the zone, same kernel and errors as the 6 we have. Water table only."),
    7: ("+ NISAR",
        "200 m, every ~6 days (12-day repeat per pass direction), provisional. Dense forest flagged; no urban or snow."),
}
FOOT = ("Shading: share of each anomaly's prior variance the network removes (linear-Gaussian design, "
        "nominal errors, discounted for revisit). Not resolution.")


def smap_grid(p):
    """EASE-Grid 2.0 9 km cell edges (EPSG:6933): meridians and parallels."""
    t = Transformer.from_crs(6933, 4326, always_xy=True)
    d, xo, yo = 9008.055210146, -17367530.44, 7314540.83
    for i in range(int((-140e5 - xo) / d), int((-100e5 - xo) / d)):
        lon, _ = t.transform(xo + i * d, 0.0)
        if REG[0] <= lon <= REG[1]:
            p.fig.plot(x=[lon, lon], y=[REG[2], REG[3]], pen="0.6p,#3a3a3a@35")
    for j in range(0, 2000):
        _, lat = t.transform(0.0, yo - j * d)
        if lat < REG[2]:
            break
        if lat <= REG[3]:
            p.fig.plot(x=[REG[0], REG[1]], y=[lat, lat], pen="0.6p,#3a3a3a@35")
    p.fig.plot(x=[-121.98], y=[47.02], style="E-40k", pen="1.6p,#191919,-")
    for fnt in ("14p,Helvetica-Bold,#191919=4p,white", "14p,Helvetica-Bold,#191919"):
        p.fig.text(x=-121.98, y=47.02 - 0.19, text="one ~40 km radiometer footprint", font=fnt, justify="CT")


def nisar_inset(p, map_proj):
    lon0, lat0, dl = -122.205, 47.075, 0.03
    box = [lon0 - dl, lon0 + dl, lat0 - dl * 0.68, lat0 + dl * 0.68]
    p.fig.plot(x=[box[0], box[1], box[1], box[0], box[0]], y=[box[2], box[2], box[3], box[3], box[2]],
               pen="1.4p,#191919")
    with p.fig.inset(position="jBL+w3.7c+o0.15c", box="+gwhite+p1p,#191919"):
        p.fig.basemap(region=box, projection="M3.7c", frame="+n")
        p.fig.grdimage(grid=relief, shading=shade, cmap="relief.cpt")
        p.fig.coast(rivers="r/0.8p,#9dbbd8", resolution="f")
        dlon = 0.2 / (111.32 * np.cos(np.deg2rad(lat0)))
        dlat = 0.2 / 111.32
        for x in np.arange(box[0], box[1], dlon):
            p.fig.plot(x=[x, x], y=box[2:], pen="0.4p,#191919@45")
        for y in np.arange(box[2], box[3], dlat):
            p.fig.plot(x=box[:2], y=[y, y], pen="0.4p,#191919@45")
        p.fig.text(position="TL", text="200 m cells", font="14p,Helvetica-Bold,#191919", offset="0.1c/-0.1c",
                   fill="white@10")


def frame_slide(k, fname, whatif=False):
    p = Page()
    title, sub = TITLES["5b" if whatif else k]
    p.text(1.0, 18.05, title, font="26p,Helvetica-Bold,#191919")
    p.text(1.0, 17.25, sub, font="15p,Helvetica,#666666")
    p.text(W - 0.6, 18.05, "synthetic: sensor locations, no data", font="14p,Helvetica,#666666", just="BR")
    p.text(1.0, 0.45, FOOT, font="14p,Helvetica,#666666")
    p.at(1.0, 1.35)
    proj = base_map(p, MAPW, "wsne")
    if k == 6:
        smap_grid(p)
    p.fig.plot(data="dim.txt", fill="white@35")
    p.fig.plot(x=zone[:, 0], y=zone[:, 1], pen="1.2p,#444444")
    overlay(p, min(k, 5), allseis=whatif)
    places(p)
    if k == 7:
        nisar_inset(p, proj)
    p.fig.basemap(map_scale=("jBR" if k == 7 else "jBL") + "+w10k+o0.5c/0.5c+lkm", region=REG, projection=proj)
    legend(p, min(k, 5), whatif=whatif)
    sens_panels(p, k, 16.9, 7.95, st="5b" if whatif else None)
    growth(p, k, 17.2, 2.15, whatif=whatif)
    p.fig.savefig(f"{OUT}/{fname}", dpi=288, crop=True)
    print("wrote", fname)


def timeline(fname="network_8_time.png"):
    """December 2025 sampling per network against the memory of the state it informs."""
    p = Page()
    p.text(1.0, 18.05, "How often each network looks, December 2025", font="26p,Helvetica-Bold,#191919")
    p.text(1.0, 17.25, "Soil moisture forgets a storm in ~5 days; the water table remembers it for ~120 days "
           "(both provisional).", font="15p,Helvetica,#666666")
    p.text(W - 0.6, 18.05, "sampling schedules; satellite passes nominal", font="14p,Helvetica,#666666", just="BR")
    x0, w, y0, h = 7.4, 18.6, 4.6, 11.6
    p.at(x0, y0)
    f = p.fig
    reg = [0, 31, 0, 8]
    f.basemap(region=reg, projection=f"X{w}c/{h}c", frame="+n")
    f.plot(x=[7, 12, 12, 7], y=[0.55, 0.55, 8, 8], fill="#eef3f9", close=True)
    f.text(x=9.5, y=8, text="storm, 8-12 Dec", font="14p,Helvetica-Bold,#3f5e80", justify="CB", offset="0c/0.15c",
           no_clip=True)
    rows = [  # label, colour, kind, spacing (days), state, revisit used for the weight, note
        ("soil-moisture probes (3)", C_PROBE, "line", None, "soil_moisture", 0.04, "hourly"),
        ("well (1)", C_WELL, "none", None, "gwl", 548.0, "no December visit; last one 18 Aug 2025"),
        ("river gauges (12)", C_GAUGE, "line", None, "gwl", 0.01, "every 15 min"),
        ("GNSS-IR (9)", C_GNSS, "ticks", 1.0, "soil_moisture", 1.0, "daily"),
        ("seismic dv/v (6)", C_SEIS, "ticks", 1.0, "gwl", 1.0, "daily"),
        ("SMAP", "#444444", "ticks", 2.5, "soil_moisture", 2.5, "every 2-3 days"),
        ("NISAR", "#444444", "ticks", 6.0, "soil_moisture", 6.0, "every ~6 days"),
    ]
    tau = {"soil_moisture": 5.0, "gwl": 120.0}
    for i, (lab, col, kind, dt, state, rev, note) in enumerate(rows):
        y = 7.4 - i * 1.0
        f.plot(x=[0, 31], y=[y, y], pen="0.5p,#e2e2e2")
        if kind == "line":
            f.plot(x=[0, 31], y=[y, y], pen=f"5p,{col}")
        elif kind == "ticks":
            t = np.arange(0.3 if dt < 2 else 1.0, 31, dt)
            f.plot(x=t, y=np.full(t.size, y), style="y0.5c", pen=f"2.2p,{col}")
        f.text(x=0, y=y, text=lab, font="15p,Helvetica,#191919", justify="RM", offset="-0.4c/0c", no_clip=True)
        if kind == "none":
            f.text(x=15.5, y=y, text=note, font="14p,Helvetica-Oblique,#666666", justify="CM")
        else:
            f.text(x=31, y=y + 0.3, text=note, font="14p,Helvetica,#666666", justify="RB")
        wgt = float(np.exp(-2 * rev / tau[state]))
        f.text(x=31, y=y, text=f"{wgt:.2f}", font="16p,Helvetica-Bold,#191919", justify="RM",
               offset="4.6c/0c", no_clip=True)
        f.text(x=31, y=y, text="soil" if state == "soil_moisture" else "water table", font="14p,Helvetica,#666666",
               justify="LM", offset="0.5c/0c", no_clip=True)
    f.text(x=31, y=8, text="informs", font="14p,Helvetica-Bold,#666666", justify="LB", offset="0.5c/0.15c", no_clip=True)
    f.text(x=31, y=8, text="kept", font="14p,Helvetica-Bold,#666666", justify="RB", offset="4.6c/0.15c",
           no_clip=True)
    # day axis
    for d in (1, 8, 15, 22, 29):
        f.plot(x=[d - 1, d - 1], y=[0.35, 0.55], pen="0.8p,#9c9c9c")
        f.text(x=d - 1, y=0.3, text=f"{d} Dec", font="14p,Helvetica,#666666", justify="CT", no_clip=True)
    f.plot(x=[0, 31], y=[0.55, 0.55], pen="0.8p,#9c9c9c")
    # memory bars, both starting with the storm
    p.at(x0, 1.7)
    f.basemap(region=[0, 31, 0, 2], projection=f"X{w}c/2.4c", frame="+n")
    f.plot(x=[7, 12], y=[1.45, 1.45], pen=f"7p,{C_PROBE}")
    f.text(x=12, y=1.45, text="soil-moisture memory, ~5 days", font="15p,Helvetica,#191919", justify="LM",
           offset="0.3c/0c")
    f.plot(x=[7, 31], y=[0.45, 0.45], pen=f"20p,{C_WELL}")
    f.plot(x=[31.0, 31.35, 31.0], y=[0.05, 0.45, 0.85], fill=C_WELL, close=True, no_clip=True)  # arrow head
    f.text(x=7, y=0.45, text="water-table memory, ~120 days: into April", font="15p,Helvetica-Bold,#ffffff",
           justify="LM", offset="0.3c/0c")
    f.text(x=0, y=1.0, text="memory after the storm", font="15p,Helvetica-Bold,#191919", justify="RM",
           offset="-0.4c/0c", no_clip=True)
    p.text(1.0, 0.45, "Kept = exp(-2 x revisit / memory), the share of variance a perfect sample one revisit old "
           "still explains. The maps multiply each network's weight by it.",
           font="14p,Helvetica,#666666")
    p.fig.savefig(f"{OUT}/{fname}", dpi=288, crop=True)
    print("wrote", fname)


if __name__ == "__main__":
    import sys
    ks = sys.argv[1:] or ["1", "2", "3", "4", "5", "5b", "6", "7", "8"]
    for k in ks:
        if k == "8":
            timeline()
        elif k == "5b":
            frame_slide(5, "network_5b.png", whatif=True)
        else:
            frame_slide(int(k), f"network_{k}.png")
