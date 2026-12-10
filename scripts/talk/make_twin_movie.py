"""Talk movie: the soil-state twin of the Mount Rainier to Tacoma corridor, one frame per day.

The daily ensemble mean and spread of root-zone soil water (theta) and depth to the water table
from the EnKF reanalysis run shown on the soil-state dashboard
(data/processed/soil_state_enkf/<run>/state_daily.zarr; run cal2025_nosmap: 16 members, 90 m,
2025-01-01 to 2026-06-30), on 3DEP hillshade. Below the maps: PRISM rain over the zone, the
held-out Paradise probe against the ensemble's 90 % range there, and the zone-mean depth to water.

The frame is 13.333 x 7.5 in, a full 16:9 slide, so a font size is the size on the slide (no text
under 14 pt); 288 dpi gives 3840 x 2160. White background.

    PYTHONPATH=. python scripts/talk/make_twin_movie.py --procs 24 --fps 24

Writes frames to data/processed/talk/frames_twin_<dpi>/ and the movie to data/processed/talk/
(ffmpeg through `pixi exec`). Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path("data/processed/talk")
DEM = Path("data/raw/dem/3dep_10m_domain_5070.tif")
PRISM = Path("data/processed/prism_daily_2025-01_2026-06.zarr")
PARADISE = "sm:679:WA:SNTL"
STORM = (pd.Timestamp("2025-12-08"), pd.Timestamp("2025-12-13"))   # 8-12 December inclusive
ZONE_LONLAT = (-122.65, -121.40, 46.58, 47.50)                     # rain box around the zone

BLUE = ["#eaf3fe", "#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]
ORANGE = ["#fef1ea", "#fde4d6", "#f9b994", "#f68f5c", "#f47230", "#cf5519", "#9c3e10", "#6b2a0a"]
GREY = ["#f7f7f7", "#e2e2e2", "#c4c4c4", "#a3a3a3", "#7f7f7f", "#5c5c5c", "#3a3a3a"]
INK, INK2, EDGE, WATER = "#191919", "#555555", "#9c9c9c", "#dfe8f1"

G = {}


def init(run):
    # The parent reads synchronously with blosc threads off: a pool forked after dask or blosc
    # threads have run can deadlock in the workers.
    import dask
    import numcodecs.blosc
    import rasterio
    import xarray as xr
    dask.config.set(scheduler="synchronous")
    numcodecs.blosc.use_threads = False
    from matplotlib.colors import LightSource
    from rasterio.enums import Resampling
    from rasterio.windows import from_bounds
    ds = xr.open_zarr(run / "state_daily.zarr", consolidated=False)
    x, y = ds.x.values, ds.y.values
    G.update(run=run, x=x, y=y, time=pd.DatetimeIndex(ds.time.values))
    half = 45.0
    with rasterio.open(DEM) as r:
        win = from_bounds(x[0] - half, y[-1] - half, x[-1] + half, y[0] + half, r.transform)
        dem = r.read(1, window=win, out_shape=(y.size, x.size), resampling=Resampling.average)
    dem = np.where(np.isfinite(dem), dem, 0.0)
    G["shade"] = LightSource(azdeg=315, altdeg=40).hillshade(dem, vert_exag=1.5, dx=90, dy=90)
    # fixed colour limits over the run: 2nd-98th percentile of every 14th day
    days = np.arange(0, ds.time.size, 14)
    G["lim"] = {}
    for v in ("theta_mean", "theta_sd", "wt_depth_mean", "wt_depth_sd"):
        a = ds[v].isel(time=days).values
        G["lim"][v] = tuple(float(q) for q in np.nanpercentile(a, [2, 98]))
    print("limits", G["lim"], flush=True)
    m = ds[["wt_depth_mean", "wt_depth_sd"]].mean(("y", "x")).compute()
    G["wt_mean"], G["wt_sd"] = m.wt_depth_mean.values, m.wt_depth_sd.values
    p = xr.open_zarr(PRISM, consolidated=False).precip_mm
    lo0, lo1, la0, la1 = ZONE_LONLAT
    p = p.sel(x=slice(lo0, lo1), y=slice(la1, la0)).mean(("y", "x")).compute()
    G["rain"] = p.reindex(time=G["time"]).values
    s = pd.read_parquet(run / "site_series.parquet")
    s = s[s.site == PARADISE].set_index("date").reindex(G["time"])
    G["par"] = s[["value", "da", "da_spread"]]


def frame(k):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    import xarray as xr
    from matplotlib.colors import LinearSegmentedColormap, Normalize, to_rgb
    plt.rcParams.update({"font.size": 16, "font.family": "Liberation Sans", "text.color": INK,
                         "axes.labelcolor": INK, "xtick.color": INK2, "ytick.color": INK2,
                         "axes.edgecolor": EDGE, "xtick.labelsize": 14, "ytick.labelsize": 14})
    if "ds" not in G:
        G["ds"] = xr.open_zarr(G["run"] / "state_daily.zarr", consolidated=False)
    ds, t = G["ds"], G["time"][k]
    fig = plt.figure(figsize=(13.3334, 7.5), dpi=G["dpi"], facecolor="white")
    fig.text(0.025, 0.945, "Soil-state twin, Mount Rainier to Tacoma", fontsize=26, fontweight="bold")
    fig.text(0.025, 0.903, "Data assimilation, 16-member ensemble, 90 m, daily. Assimilated: the "
             "Cayuse Pass probe and one well reading.", fontsize=15, color=INK2)
    fig.text(0.975, 0.94, t.strftime("%d %b %Y"), fontsize=26, ha="right", family="Liberation Mono")

    panels = [("theta_mean", BLUE, "Soil water θ", "m³/m³"),
              ("theta_sd", GREY, "Spread of θ (SD)", "m³/m³"),
              ("wt_depth_mean", ORANGE, "Depth to water", "m"),
              ("wt_depth_sd", GREY, "Spread of depth (SD)", "m")]
    w, h, x0, gap, yb = 0.2253, 0.425, 0.025, 0.0164, 0.428
    sh = G["shade"][..., None]
    for i, (v, ramp, title, unit) in enumerate(panels):
        a = ds[v].isel(time=k).values
        lo, hi = G["lim"][v]
        cmap = LinearSegmentedColormap.from_list(v, ramp)
        rgb = cmap(Normalize(lo, hi)(a))[..., :3] * (0.72 + 0.28 * sh)
        rgb[~np.isfinite(a)] = to_rgb(WATER)
        ax = fig.add_axes([x0 + i * (w + gap), yb, w, h])
        ax.imshow(rgb, interpolation="nearest", aspect="equal")
        ax.set_axis_off()
        ax.set_title(title, fontsize=16, fontweight="bold", loc="left", pad=5)
        ax.apply_aspect()
        bb = ax.get_position()
        cax = fig.add_axes([bb.x0 + 0.01, yb - 0.022, bb.width - 0.045, 0.012])
        cb = fig.colorbar(plt.cm.ScalarMappable(norm=Normalize(lo, hi), cmap=cmap), cax=cax,
                          orientation="horizontal")
        cb.outline.set_edgecolor(EDGE)
        cb.ax.tick_params(labelsize=14, length=3, pad=2)
        cb.ax.xaxis.set_major_locator(plt.MaxNLocator(3))
        cb.ax.text(1.03, 0.5, unit, transform=cb.ax.transAxes, fontsize=14, va="center", color=INK2)
        if v == "wt_depth_mean":
            ax.text(0.03, 0.03, "dark = deep", transform=ax.transAxes, fontsize=14, color=INK2,
                    bbox=dict(facecolor="white", alpha=0.8, lw=0, pad=2))

    tt = G["time"]
    # (bottom, height, label) of each strip; labels sit in a column left of the strips
    strips = [(0.285, 0.045, "rain, mm/day"), (0.17, 0.07, "θ at Paradise\n(held out)"),
              (0.08, 0.07, "depth to water,\nzone mean, m")]

    def strip(i):
        y0, hh, label = strips[i]
        ax = fig.add_axes([0.165, y0, 0.81, hh])
        fig.text(0.025, y0 + hh / 2, label, fontsize=14, va="center", linespacing=1.1)
        ax.axvspan(*STORM, color="#b5302a", alpha=0.10, lw=0)
        ax.axvline(t, color="#b5302a", lw=2)
        ax.set_xlim(tt[0], tt[-1])
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=[1, 4, 7, 10]))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %Y"))
        ax.tick_params(axis="x", pad=2)
        if i < 2:
            ax.set_xticklabels([])
        return ax

    a = strip(0)
    a.bar(tt, G["rain"], width=1.0, color="#257de0", lw=0)
    a.set_ylim(0, np.nanmax(G["rain"]) * 1.05)
    a.yaxis.set_major_locator(plt.MaxNLocator(2))
    a.text(STORM[0] + (STORM[1] - STORM[0]) / 2, a.get_ylim()[1], "storm", color="#b5302a",
           fontsize=14, ha="center", va="bottom")
    p = G["par"]
    a = strip(1)
    lo, hi = p.da - 1.645 * p.da_spread, p.da + 1.645 * p.da_spread
    a.fill_between(tt, lo, hi, color="#257de0", alpha=0.22, lw=0, label="ensemble 90 % range")
    a.plot(tt, p.da, color="#1757ac", lw=1.4, label="ensemble mean")
    a.plot(tt, p.value, "o", ms=1.6, color=INK, label="probe (rescaled to the model)")
    a.yaxis.set_major_locator(plt.MaxNLocator(2))
    a.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=3, fontsize=14, frameon=False,
             borderaxespad=0.1, handlelength=1.4, markerscale=3, columnspacing=1.5)
    a = strip(2)
    a.fill_between(tt, G["wt_mean"] - G["wt_sd"], G["wt_mean"] + G["wt_sd"], color="#f47230",
                   alpha=0.22, lw=0)
    a.plot(tt, G["wt_mean"], color="#cf5519", lw=1.6)
    a.invert_yaxis()
    a.yaxis.set_major_locator(plt.MaxNLocator(2))
    fig.text(0.025, 0.008, "Model output. With these settings the 90 % range held only 20 % of 719 "
             "held-out wells (PR #376).", fontsize=14, color=INK2)
    fig.text(0.975, 0.008, "AI-assisted (Claude Code)", fontsize=14, color=INK2, ha="right")
    path = G["frames"] / f"f{k:04d}.png"
    fig.savefig(path, facecolor="white")
    plt.close(fig)
    return str(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="data/processed/soil_state_enkf/cal2025_nosmap")
    ap.add_argument("--procs", type=int, default=12)
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--dpi", type=int, default=288, help="288: 3840 x 2160; 144: 1920 x 1080")
    ap.add_argument("--frames", type=int, nargs="*", default=None, help="render only these days")
    a = ap.parse_args()
    G.update(dpi=a.dpi, frames=OUT / f"frames_twin_{a.dpi}")
    G["frames"].mkdir(parents=True, exist_ok=True)
    init(Path(a.run))
    from multiprocessing import get_context
    ks = a.frames if a.frames else list(range(len(G["time"])))
    if a.procs == 1:
        for k in ks:
            print(frame(k), flush=True)
    else:
        with get_context("fork").Pool(a.procs) as pool:
            for i, p in enumerate(pool.imap(frame, ks, chunksize=4)):
                if i % 60 == 0:
                    print(p, flush=True)
    if a.frames:
        return
    out = OUT / f"twin_movie_{'4k' if a.dpi >= 288 else 'hd'}_{a.fps}fps.mp4"
    cmd = ["pixi", "exec", "ffmpeg", "-y", "-framerate", str(a.fps), "-i",
           str((G["frames"] / "f%04d.png").resolve()), "-c:v", "libx264", "-preset", "slow",
           "-profile:v", "high", "-level", "5.1", "-pix_fmt", "yuv420p", "-crf", "18",
           "-movflags", "+faststart", str(out.resolve())]
    subprocess.run(cmd, check=True, cwd="/tmp", capture_output=True)
    print("wrote", out)


if __name__ == "__main__":
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    main()
