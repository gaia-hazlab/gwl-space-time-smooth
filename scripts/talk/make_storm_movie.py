"""Talk movie: the December 2025 storm from the rain on Mount Rainier to the pressure in one
hillslope, with the Puyallup River heard by a seismometer.

One frame per hour, 2025-12-01 01 UTC to 2025-12-16 00 UTC:

  left    Stage IV hourly rain draped on the 3DEP terrain of the Rainier-Tacoma corridor
          (data/processed/talk/rain_dem.npz, from scripts/talk/prep_rain_dem.py)
  right   a ridge-to-channel cross-section along the D8 flow path through a WA DNR landslide
          report of 11 December 2025 (Green River box): degree of saturation and pore-water
          pressure in the Richards columns, soil depth exaggerated; perched water table on the
          soil-bedrock contact; factor of safety along the slope
          (data/processed/storm_fs/<tag>/hourly.zarr, psi_profile, from
          scripts/run_storm_lateral.py --profile-through)
  bottom  rain at the slide, the Puyallup River discharge at Electron (USGS 12092000) and the
          2-8 Hz seismic power at CC.PR03, 0.2 km from the gauge (seis-hydro-2-sed), each scaled
          to its own maximum over the window

    PYTHONPATH=. python scripts/talk/make_storm_movie.py --tag talk_green_lat30 --procs 12

Writes frames to data/processed/talk/frames/ and data/processed/talk/storm_movie.mp4 (ffmpeg
through `pixi exec`, so the project environment is unchanged).

Produced with AI assistance (Claude Code)."""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

OUT = Path("data/processed/talk")
SEIS = Path.home() / "seis-hydro-2-sed/notebooks/data/results/CC.PR03_2.0-8.0Hz_timeseries.csv"
SLIDE = (-1944250.0, 2961703.0)           # WA DNR report, 2025-12-11 (Forest Regulation Division)
LABELS = {"Mount Rainier": (-1948625, 2917125), "Tacoma": (-1986884, 2973901),
          "Orting": (-1973980, 2952411)}
PR03 = (-1967200, 2928141)
EXAG = 25.0                               # vertical exaggeration of the soil in the section
PHI, C_ROOT, ROOT_Z = 35.0, 4000.0, 1.0   # placeholder strength, as in the storm runs
TZ = "US/Pacific"

G = {}


def section(tag):
    """Rebuild the columns of the run exactly as run_storm_lateral.py did, and return the path's
    geometry, parameters and pressure-head profiles."""
    import xarray as xr
    from run_storm_fs import start_state
    from run_storm_lateral import box_grid
    from src.models.richards1d import VanGenuchten
    from src.models.slope_columns import BEDROCK, column_faces, column_parameters
    ds = xr.open_zarr(Path("data/processed/storm_fs") / tag / "hourly.zarr")
    import json
    box = json.loads(ds.attrs["box"])
    g = box_grid(box)
    valid = np.all([np.isfinite(g[k]) for k in ("theta_sat", "theta_fc", "theta_wp", "ksat",
                                                 "soil_thickness_cm", "dem", "slope")], 0)
    cells = pd.DataFrame({k: g[k][valid] for k in ("x", "y", "slope", "theta_sat", "theta_fc",
                                                  "theta_wp", "ksat", "soil_thickness_cm",
                                                  "dem")})
    theta0, wt0 = start_state(cells, "2025-11-30")
    cells = cells[np.isfinite(theta0) & np.isfinite(wt0)].reset_index(drop=True)
    path = ds.path_cell.values
    c = cells.iloc[path].reset_index(drop=True)
    assert np.allclose(c.x.values, ds.x.values[path]) and np.allclose(c.y.values, ds.y.values[path])
    z = column_faces()
    zc = 0.5 * (z[:-1] + z[1:])
    sd = np.clip(c.soil_thickness_cm.values / 100.0, 0.1, z[-1])
    par, is_soil, _ = column_parameters(c.theta_sat.values, c.theta_fc.values, c.theta_wp.values,
                                        c.ksat.values, sd, zc,
                                        bedrock=dict(BEDROCK, Ks=float(ds.attrs["rock_ks"])))
    par["h_e"] = np.full_like(par["n"], float(ds.attrs.get("air_entry_m", 0.0)))
    dist = np.r_[0.0, np.cumsum(np.hypot(np.diff(c.x.values), np.diff(c.y.values)))]
    return dict(psi=ds.psi_profile.values, time=pd.DatetimeIndex(ds.time.values), z=z, zc=zc,
                soil=VanGenuchten(**par), par=par, is_soil=is_soil, soil_depth=sd,
                slope=c.slope.values, elev=c.dem.values, dist=dist, x=c.x.values, y=c.y.values)


def init(tag):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib.colors import LightSource, LinearSegmentedColormap
    from scipy.ndimage import gaussian_filter
    from src.models.slope_stability import factor_of_safety
    d = np.load(OUT / "rain_dem.npz")
    dem = np.where(np.isfinite(d["dem"]), d["dem"], 0.0)
    G.update(x=d["x"], y=d["y"], dem=dem)
    G["rain_t"] = pd.to_datetime(d["times"], unit="s")
    G["rain"] = np.stack([gaussian_filter(r, 6) for r in d["rain"]])
    shade = LightSource(azdeg=315, altdeg=35).hillshade(dem, vert_exag=2, dx=250, dy=250)
    tcm = LinearSegmentedColormap.from_list("t", [(0, "#2f5d2a"), (0.12, "#4f7a3a"),
                                                  (0.3, "#7f8f4f"), (0.45, "#8c7a5a"),
                                                  (0.55, "#9a9088"), (1, "#9a9088")])
    base = tcm(np.clip(dem / 4400, 0, 1))[..., :3] * (0.35 + 0.65 * shade[..., None])
    snow = np.clip((dem - 1900) / 500, 0, 1)[..., None] * 0.8
    G["base"] = base * (1 - snow) + snow * (0.55 + 0.45 * shade[..., None])
    G["rcm"] = LinearSegmentedColormap.from_list("r", ["#9ecae1", "#2171b5", "#08306b", "#54278f"])
    s = section(tag)
    th = s["soil"].theta(s["psi"])
    G["sat"] = np.where(s["is_soil"], th / s["par"]["theta_s"], np.nan)
    G["u"] = np.where(s["is_soil"], 9.81 * s["psi"], np.nan)          # kPa
    dz = np.diff(s["z"])
    croot = np.where(s["zc"] <= ROOT_Z, C_ROOT, 0.0)
    fs = factor_of_safety(s["psi"], th, s["soil"].Se(s["psi"]), dz, s["slope"], PHI, 0.0, croot,
                          theta_s=s["par"]["theta_s"])
    G["fs"] = np.where(s["is_soil"], fs, np.inf).min(-1)
    kb = s["is_soil"].sum(1) - 1
    r = np.arange(kb.size)
    zcont = s["z"][kb + 1]
    G["h"] = np.where(s["psi"][:, r, kb] > 0, np.minimum(s["psi"][:, r, kb] + zcont - s["zc"][kb], zcont), 0.0)
    G["sec"] = s
    ix = np.abs(d["x"] - SLIDE[0]).argmin()
    iy = np.abs(d["y"] - SLIDE[1]).argmin()
    G["rain_slide"] = d["rain"][:, iy, ix]
    sz = pd.read_csv(SEIS, parse_dates=["time_utc"]).set_index("time_utc").resample("1h").mean()
    sz.index = sz.index.tz_convert(None)
    sz = sz.reindex(G["rain_t"])
    G["proxy"] = (sz.proxy / sz.proxy.max()).values
    G["gauge"] = ((sz.gauge - sz.gauge.min()) / (sz.gauge.max() - sz.gauge.min())).values


def frame(k):
    import matplotlib.pyplot as plt
    from matplotlib.colors import BoundaryNorm, ListedColormap, Normalize, TwoSlopeNorm
    plt.rcParams.update({"font.size": 16, "text.color": "#e8e8e8", "axes.labelcolor": "#e8e8e8",
                         "xtick.color": "#bdbdbd", "ytick.color": "#bdbdbd",
                         "axes.edgecolor": "#6a6a6a", "font.family": "DejaVu Sans"})
    t = G["rain_t"][k]
    tl = pd.Timestamp(t).tz_localize("UTC").tz_convert(TZ)
    fig = plt.figure(figsize=(13.3334, 7.5), dpi=144, facecolor="#0e0e10")   # slide size, 1920 x 1080: 1 pt = 1 pt
    # ---- 3D rain ----
    ax = fig.add_axes([-0.04, 0.16, 0.6, 0.84], projection="3d", facecolor="#0e0e10")
    r = G["rain"][k]
    a = np.clip((r - 0.5) / 6.0, 0, 1)[..., None] * 0.78
    col = G["base"] * (1 - a) + G["rcm"](np.clip(r / 12, 0, 1))[..., :3] * a
    x, y = G["x"], G["y"]
    X, Y = np.meshgrid((x - x[0]) / 1000, (y - y[-1]) / 1000)
    ax.plot_surface(X, Y, G["dem"] / 1000, facecolors=col, rstride=1, cstride=1, linewidth=0,
                    antialiased=False, shade=False)
    ax.set_box_aspect((75, 85, 4.4 * 2.5), zoom=1.3)
    ax.view_init(elev=24, azim=100)
    ax.set_xlim(0, 75); ax.set_ylim(0, 85); ax.set_zlim(0, 4.6)
    ax.set_axis_off()

    def mark(xy, text, color="#ffffff", dz=0.25, marker="o"):
        px, py = (xy[0] - x[0]) / 1000, (xy[1] - y[-1]) / 1000
        iy, ix = np.abs(y - xy[1]).argmin(), np.abs(x - xy[0]).argmin()
        pz = G["dem"][iy, ix] / 1000 + dz
        ax.scatter([px], [py], [pz], s=46, c=color, marker=marker, depthshade=False,
                   edgecolors="black", linewidths=0.8, zorder=10)
        ax.text(px, py, pz + 0.25, text, color=color, fontsize=15, zorder=11,
                ha="center", va="bottom", fontweight="bold")
    for name, xy in LABELS.items():
        mark(xy, name, dz=0.05 if name != "Mount Rainier" else 0.1)
    mark(SLIDE, "slide, 11 Dec", color="#ff6b6b", marker="X")
    mark(PR03, "PR03 + gauge", color="#ffd166", marker="^")
    fig.text(0.03, 0.935, "December 2025 storm", fontsize=26, fontweight="bold")
    fig.text(0.03, 0.895, "Stage IV rain on 3DEP terrain, Rainier to Tacoma",
             fontsize=16, color="#bdbdbd")
    fig.text(0.03, 0.835, tl.strftime("%a %d %b %Y, %H:%M %Z"), fontsize=22, color="#ffffff",
             family="DejaVu Sans Mono")
    cax = fig.add_axes([0.04, 0.31, 0.17, 0.016])
    sm = plt.cm.ScalarMappable(cmap=G["rcm"], norm=Normalize(0, 12))
    cb = fig.colorbar(sm, cax=cax, orientation="horizontal")
    cb.set_label("rain, mm/h", fontsize=16)
    cb.ax.tick_params(labelsize=14)
    cb.outline.set_edgecolor("#6a6a6a")

    # ---- cross-section ----
    s = G["sec"]
    dist, elev, sd = s["dist"], s["elev"], s["soil_depth"]
    xe = np.r_[dist[0] - 0.5 * (dist[1] - dist[0]), 0.5 * (dist[1:] + dist[:-1]),
               dist[-1] + 0.5 * (dist[-1] - dist[-2])]
    ee = np.interp(xe, dist, elev)
    zf = s["z"]
    XX = np.repeat(xe[None, :], zf.size, 0)
    ZZ = ee[None, :] - EXAG * zf[:, None]

    def draw_section(axs, field, cmap, norm, label):
        axs.set_facecolor("#0e0e10")
        axs.fill_between(xe, ee - EXAG * zf[-1] - 30, ee - EXAG * zf[-1], color="#3a3a3a")
        bed = np.where(np.isnan(field[k].T), 1.0, np.nan)
        axs.pcolormesh(XX, ZZ, np.ma.masked_invalid(bed), cmap=ListedColormap(["#4a4440"]),
                       shading="flat")
        m = axs.pcolormesh(XX, ZZ, np.ma.masked_invalid(field[k].T), cmap=cmap, norm=norm, shading="flat")
        axs.plot(xe, ee, color="#d9d9d9", lw=1.5)
        hh = G["h"][k]
        wt = elev - EXAG * (sd - hh)
        ok = hh > 0.005
        axs.plot(dist[ok], wt[ok], "o-", color="#00e5ff", ms=3.5, lw=1.8, label="perched water table")
        axs.plot(dist, elev - EXAG * sd, color="#a0a0a0", lw=0.8, ls="--")
        i0 = np.argmin(np.hypot(s["x"] - SLIDE[0], s["y"] - SLIDE[1]))
        axs.annotate("slide", (dist[i0], elev[i0] + 8), (dist[i0], elev[i0] + 70), color="#ff6b6b",
                     ha="center", fontsize=15, arrowprops=dict(arrowstyle="-|>", color="#ff6b6b"))
        axs.set_xlim(xe[0], xe[-1])
        axs.set_ylim(ee.min() - EXAG * zf[-1] - 20, ee.max() + 90)
        axs.set_ylabel("elevation, m", fontsize=16)
        c = fig.colorbar(m, ax=axs, pad=0.01, fraction=0.035)
        c.set_label(label, fontsize=15)
        c.ax.tick_params(labelsize=14)
        c.outline.set_edgecolor("#6a6a6a")
        for sp in ("top", "right"):
            axs.spines[sp].set_visible(False)
        return axs

    fig.text(0.575, 0.935, "One hillslope, ridge to channel", fontsize=22, fontweight="bold")
    fig.text(0.575, 0.895, f"Green River; soil ×{EXAG:.0f}; cyan: perched water",
             fontsize=15, color="#bdbdbd")
    a1 = fig.add_axes([0.59, 0.635, 0.33, 0.235])
    draw_section(a1, G["sat"], plt.cm.YlGnBu, Normalize(0.5, 1.0), "saturation θ/θs")
    a1.set_xticklabels([])
    a2 = fig.add_axes([0.59, 0.385, 0.33, 0.235])
    draw_section(a2, G["u"], plt.cm.RdBu_r, TwoSlopeNorm(0.0, -20.0, 10.0), "pore pressure, kPa")
    a2.set_xticklabels([])
    a3 = fig.add_axes([0.59, 0.27, 0.295, 0.085], facecolor="#0e0e10")
    fs = G["fs"][k]
    a3.axhline(1.0, color="#ff6b6b", lw=1, ls="--")
    a3.bar(dist, np.minimum(fs, 3), width=0.8 * np.diff(xe), color=np.where(fs < 1, "#ff6b6b", "#7fbf7f"))
    a3.set_ylim(0, 3); a3.set_xlim(xe[0], xe[-1])
    a3.set_ylabel("FS", fontsize=16)
    a3.set_xticks([0, 500, 1000]); a3.set_xticklabels(["0", "500", "1000 m from ridge"])
    a3.get_xticklabels()[-1].set_horizontalalignment("left")
    a3.text(1.02, 0.62, "red:\nFS < 1", transform=a3.transAxes, fontsize=14,
            color="#bdbdbd", va="center")
    for sp in ("top", "right"):
        a3.spines[sp].set_visible(False)

    # ---- time series ----
    a4 = fig.add_axes([0.075, 0.075, 0.885, 0.105], facecolor="#0e0e10")
    tt = G["rain_t"] - pd.Timedelta(hours=8)               # UTC -> PST, to match the clock
    day = (pd.Timestamp("2025-12-11"), pd.Timestamp("2025-12-12"))
    a4.axvspan(*day, color="#ff6b6b", alpha=0.12, lw=0)
    a4.text(day[0] + pd.Timedelta(hours=12), 1.0, "slide\nreported", color="#ff8a8a", fontsize=14,
            ha="center", va="top", bbox=dict(facecolor="#0e0e10", alpha=0.8, lw=0, pad=1))
    a4.bar(tt, G["rain_slide"] / np.nanmax(G["rain_slide"]), width=1 / 24, color="#4292c6",
           alpha=0.55, label="rain at the slide")
    a4.plot(tt, G["gauge"], color="#e8e8e8", lw=1.6, label="Puyallup discharge, Electron")
    a4.plot(tt, G["proxy"], color="#ffd166", lw=1.6, label="2–8 Hz seismic power, PR03")
    a4.axvline(t - pd.Timedelta(hours=8), color="#ff6b6b", lw=2)
    a4.set_xlim(tt[0], tt[-1]); a4.set_ylim(0, 1.05)
    a4.set_yticks([0, 1]); a4.set_ylabel("÷ max", fontsize=15)
    import matplotlib.dates as mdates
    a4.xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
    a4.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), fontsize=15, frameon=False, ncol=3,
              borderaxespad=0.0)
    for sp in ("top", "right"):
        a4.spines[sp].set_visible(False)
    fig.text(0.96, 0.008, "Denolle group · model output, placeholder soil strength · made with AI assistance (Claude Code)",
             fontsize=14, color="#8a8a8a", ha="right")
    p = OUT / "frames" / f"f{k:04d}.png"
    fig.savefig(p, facecolor=fig.get_facecolor())
    plt.close(fig)
    return str(p)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="talk_green_lat30")
    ap.add_argument("--procs", type=int, default=12)
    ap.add_argument("--frames", type=int, nargs="*", default=None, help="render only these hours")
    ap.add_argument("--fps", type=int, default=24)
    a = ap.parse_args()
    (OUT / "frames").mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("NUMBA_NUM_THREADS", "1")
    from multiprocessing import get_context
    init(a.tag)
    ks = a.frames if a.frames else list(range(len(G["rain_t"])))
    with get_context("fork").Pool(a.procs) as pool:
        for i, p in enumerate(pool.imap(frame, ks, chunksize=4)):
            if i % 48 == 0:
                print(p, flush=True)
    if a.frames:
        return
    cmd = ["pixi", "exec", "ffmpeg", "-y", "-framerate", str(a.fps), "-i",
           str((OUT / "frames" / "f%04d.png").resolve()), "-c:v", "libx264", "-pix_fmt", "yuv420p",
           "-crf", "18", str((OUT / "storm_movie.mp4").resolve())]
    subprocess.run(cmd, check=True, cwd="/tmp", capture_output=True)
    print("wrote", OUT / "storm_movie.mp4")


if __name__ == "__main__":
    main()
