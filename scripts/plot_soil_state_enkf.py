"""Animations and dashboard tables from one soil-state EnKF run (scripts/run_soil_state_enkf.py).

    pixi run python scripts/plot_soil_state_enkf.py data/processed/soil_state_enkf

Writes into ``<run>/viz/``:

  theta.gif          daily root-zone theta: ensemble mean (left) and spread (right)
  wt_depth.gif       daily water-table depth below land surface: mean (left) and spread (right)
  domain_daily.csv   domain means per day: theta, wt_depth and their ensemble spread
  site_series.csv    per site and day: rescaled observation, open loop, analysis, analysis spread
  scores.csv         per held-out site: RMSE, ubRMSE and r for open loop and analysis

Colour scales are fixed over the whole run (2nd to 98th percentile of every frame), so a change
in colour between frames is a change in the state, not in the scale. Sequential ramps: blue for
theta, orange for depth, grey for spread (one hue each, light = low).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr
from PIL import Image, ImageDraw, ImageFont

BLUE = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]
ORANGE = ["#fde4d6", "#f9b994", "#f68f5c", "#f47230", "#cf5519", "#9c3e10", "#6b2a0a"]
GREY = ["#f2f2f2", "#d4d4d4", "#b0b0b0", "#8c8c8c", "#666666", "#444444", "#222222"]
INK, INK2, SURFACE, NODATA = (25, 25, 25), (102, 102, 102), (255, 255, 255), (235, 235, 235)


def ramp(hexes, n=256):
    c = np.array([[int(h[i:i + 2], 16) for i in (1, 3, 5)] for h in hexes], float)
    x = np.linspace(0, 1, len(c))
    t = np.linspace(0, 1, n)
    return np.stack([np.interp(t, x, c[:, k]) for k in range(3)], 1).astype(np.uint8)


def colorize(a, lo, hi, lut):
    rgb = np.empty((*a.shape, 3), np.uint8)
    ok = np.isfinite(a)
    idx = np.clip(((a - lo) / max(hi - lo, 1e-12) * 255).round(), 0, 255)
    rgb[ok] = lut[idx[ok].astype(int)]
    rgb[~ok] = NODATA
    return rgb


def font(size):
    for f in ("DejaVuSans.ttf", "/usr/share/fonts/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            continue
    return ImageFont.load_default()


def colorbar(lut, lo, hi, label, width, fmt):
    h = 46
    im = Image.new("RGB", (width, h), SURFACE)
    bar = np.repeat(lut[None, np.linspace(0, 255, width - 40).astype(int)], 10, axis=0)
    im.paste(Image.fromarray(bar), (20, 4))
    d = ImageDraw.Draw(im)
    f = font(12)
    d.text((20, 17), fmt.format(lo), fill=INK2, font=f)
    d.text((width - 20, 17), fmt.format(hi), fill=INK2, font=f, anchor="ra")
    d.text((width // 2, 30), label, fill=INK, font=f, anchor="ma")
    return im


def _palette_image(lut):
    """One fixed 256-colour palette for every frame: the value ramp, the grey ramp, and the
    page colours. Quantizing each frame on its own would recolour the colour bars frame by frame."""
    cols = np.concatenate([lut[np.linspace(0, 255, 160).astype(int)],
                           ramp(GREY)[np.linspace(0, 255, 88).astype(int)],
                           np.array([SURFACE, NODATA, INK, INK2], np.uint8)])
    cols = np.concatenate([cols, np.zeros((256 - len(cols), 3), np.uint8)])
    pal = Image.new("P", (1, 1))
    pal.putpalette(cols.ravel().tolist())
    return pal


def make_gif(ds, mean_var, sd_var, lut, title, unit, fmt, out, max_px=560, every=1):
    mean, sd = ds[mean_var], ds[sd_var]
    stride = max(1, int(np.ceil(max(mean.sizes["y"], mean.sizes["x"]) / max_px)))
    mean = mean.isel(y=slice(None, None, stride), x=slice(None, None, stride))
    sd = sd.isel(y=slice(None, None, stride), x=slice(None, None, stride))
    mv = mean.values
    sv = sd.values
    lo, hi = np.nanpercentile(mv, [2, 98])
    slo, shi = 0.0, float(np.nanpercentile(sv, 98))
    H, W = mv.shape[1:]
    pad, head = 12, 34
    cb_m = colorbar(lut, lo, hi, f"ensemble mean, {unit}", W, fmt)
    cb_s = colorbar(ramp(GREY), slo, shi, f"ensemble spread (1 sd), {unit}", W, fmt)
    frames = []
    times = pd.to_datetime(ds["time"].values)
    f_title, f_sub = font(15), font(12)
    for k in range(0, len(times), every):
        if not np.isfinite(mv[k]).any():
            continue
        im = Image.new("RGB", (2 * W + 3 * pad, head + H + cb_m.height + pad), SURFACE)
        im.paste(Image.fromarray(colorize(mv[k], lo, hi, lut)), (pad, head))
        im.paste(Image.fromarray(colorize(sv[k], slo, shi, ramp(GREY))), (2 * pad + W, head))
        im.paste(cb_m, (pad, head + H + 2))
        im.paste(cb_s, (2 * pad + W, head + H + 2))
        d = ImageDraw.Draw(im)
        d.text((pad, 8), title, fill=INK, font=f_title)
        d.text((2 * W + 2 * pad, 10), times[k].strftime("%Y-%m-%d"), fill=INK2, font=f_sub, anchor="ra")
        frames.append(im.quantize(palette=_palette_image(lut), dither=Image.Dither.NONE))
    frames[0].save(out, save_all=True, append_images=frames[1:], duration=120, loop=0, optimize=True)
    return {"file": out.name, "frames": len(frames), "range": [float(lo), float(hi)],
            "spread_max": shi, "stride_cells": stride}


def basemap(ds, out, max_px=700):
    """Grey terrain background for the sensor map: height above nearest drainage (dark = low,
    valleys) over the run's extent, no-data (lakes, Sound) in light blue. North up."""
    import rioxarray  # noqa: F401
    root = Path(__file__).resolve().parents[1]
    hand = xr.open_dataarray(root / "data/processed/terrain_hand_domain_90m.tif",
                             engine="rasterio").squeeze("band", drop=True)
    hand = hand.sel(x=slice(float(ds["x"].min()), float(ds["x"].max())),
                    y=slice(float(ds["y"].max()), float(ds["y"].min())))
    stride = max(1, int(np.ceil(max(hand.shape) / max_px)))
    a = hand.values[::stride, ::stride].astype(float)
    v = np.log1p(np.clip(a, 0, None))
    lo, hi = np.nanpercentile(v, [2, 98])
    g = (235 - 120 * np.clip((hi - v) / max(hi - lo, 1e-9), 0, 1)).astype(np.uint8)
    rgb = np.stack([g, g, g], -1)
    rgb[~np.isfinite(a)] = (214, 230, 245)
    Image.fromarray(rgb).save(out, optimize=True)


def open_state(path):
    """Open state_daily.zarr; also reads the first trial runs, written without dimension names."""
    import zarr
    g = zarr.open_group(str(path), mode="r")
    t = pd.Timestamp("1970-01-01") + pd.to_timedelta(g["time"][:], unit="D")
    coords = {"time": t, "y": g["y"][:], "x": g["x"][:]}
    return xr.Dataset({k: (("time", "y", "x"), g[k]) for k in
                       ("theta_mean", "theta_sd", "wt_depth_mean", "wt_depth_sd")}, coords=coords)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run")
    ap.add_argument("--max-px", type=int, default=560)
    ap.add_argument("--every", type=int, default=1, help="use every Nth day in the GIFs")
    a = ap.parse_args()
    run = Path(a.run)
    viz = run / "viz"
    viz.mkdir(exist_ok=True)
    meta = {}

    ds = open_state(run / "state_daily.zarr")
    daily = pd.DataFrame({
        "date": pd.to_datetime(ds["time"].values).strftime("%Y-%m-%d"),
        "theta_mean": ds["theta_mean"].mean(("y", "x")).values,
        "theta_spread": ds["theta_sd"].mean(("y", "x")).values,
        "wt_depth_mean": ds["wt_depth_mean"].mean(("y", "x")).values,
        "wt_depth_spread": ds["wt_depth_sd"].mean(("y", "x")).values,
    })
    daily.round(5).to_csv(viz / "domain_daily.csv", index=False)
    meta["theta"] = make_gif(ds, "theta_mean", "theta_sd", ramp(BLUE),
                             "Root-zone soil moisture (0-1 m)", "m3/m3", "{:.2f}",
                             viz / "theta.gif", a.max_px, a.every)
    meta["wt_depth"] = make_gif(ds, "wt_depth_mean", "wt_depth_sd", ramp(ORANGE),
                                "Water-table depth below land surface", "m", "{:.1f}",
                                viz / "wt_depth.gif", a.max_px, a.every)

    basemap(ds, viz / "basemap.png")
    meta["basemap_extent_5070"] = [float(ds["x"].min()) - 45, float(ds["y"].min()) - 45,
                                   float(ds["x"].max()) + 45, float(ds["y"].max()) + 45]
    for name in ("sites.csv", "obs_timeline.csv"):
        if (run / name).exists():
            pd.read_csv(run / name).round(6).to_csv(viz / name, index=False)
    s = pd.read_parquet(run / "site_series.parquet")
    if len(s):
        s = s.rename(columns={"value": "obs"})
        s["date"] = pd.to_datetime(s["date"]).dt.strftime("%Y-%m-%d")
        cols = ["site", "kind", "heldout", "date", "obs", "ol", "da", "da_spread"]
        s[cols].round(5).to_csv(viz / "site_series.csv", index=False)
    sc = run / "scores_heldout.csv"
    if sc.exists() and sc.stat().st_size > 1:
        pd.read_csv(sc).round(5).to_csv(viz / "scores.csv", index=False)
    for f in viz.iterdir():
        meta.setdefault("sizes_mb", {})[f.name] = round(f.stat().st_size / 1e6, 2)
    (viz / "viz_meta.json").write_text(json.dumps(meta, indent=2))
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
