"""Compare box runs with and without lateral flow: FS through the December 2025 storm.

Reads data/processed/storm_fs/box_{lateral,1d}_rock<Ks>/hourly.zarr and writes
data/processed/storm_fs/compare/summary.json and a figure of the storm-minimum FS.

    PYTHONPATH=. python scripts/compare_storm_lateral.py --rock 1e-07 1e-06

Produced with AI assistance (Claude Code)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import xarray as xr

BASE = Path("data/processed/storm_fs")
PRE = "2025-12-07T12"
STORM = slice("2025-12-07T12", "2025-12-16T00")


def stats(ds):
    steep = ds.slope.values >= 25
    f0 = ds.fs_min.sel(time=PRE).values
    fm = ds.fs_min.sel(time=STORM).min("time").values
    hmax = ds.h_perched.max("time").values
    a = ds.contrib_area.values
    q = np.quantile(a[steep], [0.25, 0.75])
    spur, hollow = steep & (a <= q[0]), steep & (a >= q[1])
    tmin = ds.fs_min.sel(time=STORM).idxmin("time").values
    return dict(
        steep_cells=int(steep.sum()),
        fs_below1_before=round(float((f0[steep] < 1).mean()), 4),
        fs_below1_storm=round(float((fm[steep] < 1).mean()), 4),
        fs_below1_storm_spurs=round(float((fm[spur] < 1).mean()), 4),
        fs_below1_storm_hollows=round(float((fm[hollow] < 1).mean()), 4),
        perched_m_median_peak_spurs=round(float(np.median(hmax[spur])), 3),
        perched_m_median_peak_hollows=round(float(np.median(hmax[hollow])), 3),
        cells_with_perched_water=round(float((hmax[steep] > 0).mean()), 4),
        hour_of_min_fs_share_after_dec13=round(float((tmin[steep] >= np.datetime64(
            "2025-12-13")).mean()), 4),
        mean_mm={k[6:]: round(1e3 * float(ds[k].mean()), 1) for k in ds.data_vars
                 if k.startswith("total_")},
    ), fm


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rock", nargs="+", default=["1e-07", "1e-06"])
    a = ap.parse_args()
    out = BASE / "compare"
    out.mkdir(parents=True, exist_ok=True)
    res, maps = {}, {}
    for rk in a.rock:
        for kind in ("1d", "lateral"):
            p = BASE / f"box_{kind}_rock{rk}" / "hourly.zarr"
            if not p.exists():
                continue
            ds = xr.open_zarr(p).load()
            res[f"{kind}_rock{rk}"], maps[(kind, rk)] = stats(ds)
            geo = ds
    (out / "summary.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import BoundaryNorm, ListedColormap

    x, y = geo.x.values, geo.y.values
    ix = ((x - x.min()) / 90).round().astype(int)
    iy = ((y.max() - y) / 90).round().astype(int)
    steep = geo.slope.values >= 25
    # diverging around FS = 1: reds unstable, neutral grey at 1, blues stable
    bounds = [0, 0.5, 0.8, 1.0, 1.25, 1.5, 2.0, 5.0]
    cmap = ListedColormap(["#a50f15", "#de2d26", "#fc9272", "#d9d9d9", "#9ecae1", "#4292c6",
                           "#08519c"])
    norm = BoundaryNorm(bounds, cmap.N)
    keys = [k for k in maps]
    fig, axes = plt.subplots(1, len(keys), figsize=(4.2 * len(keys), 4.6), constrained_layout=True)
    axes = np.atleast_1d(axes)
    for ax, k in zip(axes, keys):
        img = np.full((iy.max() + 1, ix.max() + 1), np.nan)
        img[iy[steep], ix[steep]] = maps[k][steep]
        im = ax.imshow(img, cmap=cmap, norm=norm, interpolation="nearest")
        s = res[f"{k[0]}_rock{k[1]}"]
        ax.set_title(f"{'lateral flow' if k[0] == 'lateral' else 'vertical only'}, "
                     f"bedrock Ksat {float(k[1]):g} m/s\n"
                     f"FS < 1: {100 * s['fs_below1_storm']:.0f}% of steep cells", fontsize=9)
        ax.set_xticks([]); ax.set_yticks([])
    fig.colorbar(im, ax=axes, shrink=0.8, label="minimum FS, 7–16 Dec 2025 (cells ≥ 25°)")
    fig.suptitle("Storm-minimum factor of safety, 15 km box NW of Mount Rainier "
                 "(placeholder strength: φ′ 35°, c′ 0, root cohesion 4 kPa to 1 m)", fontsize=9)
    fig.savefig(out / "fs_min_maps.png", dpi=150)
    print("wrote", out / "fs_min_maps.png")


if __name__ == "__main__":
    main()
