"""Vs30, Vp30 and rho30 per day from one soil-state EnKF run (src/models/near_surface_mechanics.py).

    pixi run python scripts/run_near_surface_mechanics.py data/processed/soil_state_enkf/<run>

Reads <run>/state_daily.zarr (ensemble mean and spread of theta and wt_depth) and writes:

  <run>/mechanics_daily.zarr    vs30, vp30, rho30 per day, their change in % from the reference
                                state, and a linearized spread of dvs30
  <run>/viz/dvs30.gif           daily change in Vs30 (%) and its spread
  <run>/viz/mech_static.png     lithology class and static Vs30, side by side
  <run>/viz/mech_by_class.csv   daily mean dVs30, dVp30, drho30 (%) per lithology class
  <run>/viz/mech_sites.csv      the same at each observing site
  <run>/viz/mech_params.csv     the material table used
  <run>/viz/mech_meta.json      provenance: lithology source, static Vs30 source, reference state

Reference state: the per-cell time mean of the analysis theta and water-table depth over the run.
The static Vs30 is taken to describe that state. Spread: one-at-a-time perturbation by the
ensemble spread of theta and of the water table, combined in quadrature (ignores their
correlation in the ensemble).
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.plot_soil_state_enkf import (BLUE, GREY, ORANGE, _palette_image, colorbar,  # noqa: E402
                                          colorize, font, open_state, ramp)
from src.models import near_surface_mechanics as nsm  # noqa: E402

log = logging.getLogger("near_surface_mechanics")
CLASS_NAMES = {0: "unconsolidated", 1: "fractured bedrock", 2: "young volcanic", 3: "CRBG"}
CLASS_RGB = {0: (233, 196, 106), 1: (140, 140, 160), 2: (190, 110, 90), 3: (90, 70, 80)}


def _on_grid(path, xs, ys, var=None):
    if str(path).endswith(".zarr"):
        da = xr.open_zarr(path, consolidated=False)[var]
    else:
        da = xr.open_dataarray(path, engine="rasterio").squeeze("band", drop=True)
    return da.sel(x=xs, y=ys, method="nearest", tolerance=1.0).values


def static_inputs(manifest, xs, ys):
    man = json.loads((ROOT / manifest).read_text())["products"]
    P = lambda k: ROOT / man[k]["path"]
    soil = {v: _on_grid(P("soil"), xs, ys, v).astype("float64")
            for v in ("theta_sat", "theta_wp", "sand_pct", "clay_pct", "soil_thickness_cm")}
    slope = _on_grid(P("terrain_slope"), xs, ys).astype("float64")
    hand = _on_grid(P("terrain_hand"), xs, ys).astype("float64")
    meta = {}
    if man.get("lithology", {}).get("status") == "staged":
        lit = _on_grid(P("lithology"), xs, ys).astype("float64")
        lit[(lit < 0) | (lit > 3)] = np.nan
        meta["lithology"] = f"{man['lithology']['path']} ({man['lithology'].get('source', '')})"
    else:
        lit = np.where((slope < 5.0) | (hand < 15.0), 0.0, 1.0)
        meta["lithology"] = ("PROVISIONAL terrain rule, no geology map staged: unconsolidated where "
                             "slope < 5 deg or HAND < 15 m, fractured bedrock elsewhere")
    vs30_svm = man.get("vs30_svm", {})
    if vs30_svm.get("status") == "staged":
        vs30 = _on_grid(P("vs30_svm"), xs, ys).astype("float64")
        meta["vs30_static"] = vs30_svm["path"]
    else:
        from src.data.fetch_vs30 import wald_allen_vs30
        vs30 = wald_allen_vs30(slope, "active")
        meta["vs30_static"] = "Wald & Allen (2007) active-tectonic slope proxy on the 90 m slope"
    soil_m = np.clip(soil["soil_thickness_cm"] / 100.0, 0.3, 3.0)
    return lit, soil, soil_m, vs30, meta


def make_diverging_gif(mean, sd, times, out, title, max_px=560, every=1):
    stride = max(1, int(np.ceil(max(mean.shape[1:]) / max_px)))
    mv, sv = mean[:, ::stride, ::stride], sd[:, ::stride, ::stride]
    hi = float(np.nanpercentile(np.abs(mv), 98)) or 1e-3
    lut = np.concatenate([ramp(ORANGE[::-1] + ["#e8e8e8"], 128), ramp(["#e8e8e8"] + BLUE, 128)])
    shi = float(np.nanpercentile(sv, 98)) or 1e-3
    H, W = mv.shape[1:]
    pad, head = 12, 34
    cb_m = colorbar(lut, -hi, hi, "change in Vs30 from reference, %", W, "{:+.1f}")
    cb_s = colorbar(ramp(GREY), 0.0, shi, "spread (1 sd), %", W, "{:.2f}")
    pal = _palette_image(lut)
    frames = []
    for k in range(0, len(times), every):
        if not np.isfinite(mv[k]).any():
            continue
        im = Image.new("RGB", (2 * W + 3 * pad, head + H + cb_m.height + pad), (255, 255, 255))
        im.paste(Image.fromarray(colorize(mv[k], -hi, hi, lut)), (pad, head))
        im.paste(Image.fromarray(colorize(sv[k], 0.0, shi, ramp(GREY))), (2 * pad + W, head))
        im.paste(cb_m, (pad, head + H + 2))
        im.paste(cb_s, (2 * pad + W, head + H + 2))
        from PIL import ImageDraw
        d = ImageDraw.Draw(im)
        d.text((pad, 8), title, fill=(25, 25, 25), font=font(15))
        d.text((2 * W + 2 * pad, 10), times[k].strftime("%Y-%m-%d"), fill=(102, 102, 102),
               font=font(12), anchor="ra")
        frames.append(im.quantize(palette=pal, dither=Image.Dither.NONE))
    frames[0].save(out, save_all=True, append_images=frames[1:], duration=120, loop=0, optimize=True)
    return {"file": out.name, "frames": len(frames), "range_pct": [-hi, hi], "spread_max_pct": shi,
            "stride_cells": stride}


def static_png(lit, vs30, out, max_px=560):
    stride = max(1, int(np.ceil(max(lit.shape) / max_px)))
    L, V = lit[::stride, ::stride], vs30[::stride, ::stride]
    rgb = np.full((*L.shape, 3), 235, np.uint8)
    for c, col in CLASS_RGB.items():
        rgb[L == c] = col
    lo, hi = 180.0, 760.0
    vimg = colorize(V, lo, hi, ramp(BLUE))
    H, W = L.shape
    pad = 12
    cb = colorbar(ramp(BLUE), lo, hi, "static Vs30, m/s", W, "{:.0f}")
    im = Image.new("RGB", (2 * W + 3 * pad, H + cb.height + 2 * pad), (255, 255, 255))
    im.paste(Image.fromarray(rgb), (pad, pad))
    im.paste(Image.fromarray(vimg), (2 * pad + W, pad))
    im.paste(cb, (2 * pad + W, pad + H + 2))
    im.save(out, optimize=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run")
    ap.add_argument("--manifest", default="data/processed/soil_state_inputs.json")
    ap.add_argument("--max-px", type=int, default=560)
    ap.add_argument("--every", type=int, default=1)
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    run = Path(a.run)
    viz = run / "viz"
    viz.mkdir(exist_ok=True)

    ds = open_state(run / "state_daily.zarr")
    xs, ys = ds["x"].values, ds["y"].values
    times = pd.to_datetime(ds["time"].values)
    th = ds["theta_mean"].values.astype("float64")
    wt = ds["wt_depth_mean"].values.astype("float64")
    th_sd = ds["theta_sd"].values.astype("float64")
    wt_sd = ds["wt_depth_sd"].values.astype("float64")
    lit, soil, soil_m, vs30_static, meta = static_inputs(a.manifest, xs, ys)

    ok = (np.isfinite(th).all(0) & np.isfinite(wt).all(0) & np.isfinite(lit) &
          np.isfinite(soil["theta_sat"]) & np.isfinite(vs30_static))
    idx = np.flatnonzero(ok.ravel())
    log.info("grid %s, %d cells with state, lithology and static Vs30; %d days", ok.shape, len(idx), len(times))
    flat = lambda a2: a2.reshape(-1)[idx]
    st = nsm.ColumnStatic.from_solus(flat(lit).astype(int), flat(soil_m), flat(soil["theta_sat"]),
                                     flat(soil["theta_wp"]), flat(soil["sand_pct"]), flat(soil["clay_pct"]))
    th_ref, wt_ref = flat(th.mean(0)), flat(wt.mean(0))
    nsm.anchor(st, flat(vs30_static), th_ref, wt_ref)
    ref = nsm.properties_chunked(th_ref, wt_ref, st)

    nt, (ny, nx) = len(times), ok.shape
    out = {k: np.full((nt, ny, nx), np.nan, "float32")
           for k in ("vs30", "vp30", "rho30", "dvs30_pct", "dvp30_pct", "drho30_pct", "dvs30_sd_pct")}
    for k in range(nt):
        t_k, w_k = flat(th[k]), flat(wt[k])
        r = nsm.properties_chunked(t_k, w_k, st)
        r_t = nsm.properties_chunked(t_k + flat(th_sd[k]), w_k, st)["vs30"]
        r_w = nsm.properties_chunked(t_k, w_k + flat(wt_sd[k]), st)["vs30"]
        sd = 100 * np.hypot(r_t - r["vs30"], r_w - r["vs30"]) / ref["vs30"]
        for name, v in (("vs30", r["vs30"]), ("vp30", r["vp30"]), ("rho30", r["rho30"]),
                        ("dvs30_pct", 100 * (r["vs30"] / ref["vs30"] - 1)),
                        ("dvp30_pct", 100 * (r["vp30"] / ref["vp30"] - 1)),
                        ("drho30_pct", 100 * (r["rho30"] / ref["rho30"] - 1)), ("dvs30_sd_pct", sd)):
            out[name][k].reshape(-1)[idx] = v
        if k % 10 == 0:
            log.info("day %d/%d", k + 1, nt)

    xr.Dataset({k: (("time", "y", "x"), v) for k, v in out.items()} |
               {"lithology": (("y", "x"), lit.astype("float32")),
                "vs30_static": (("y", "x"), vs30_static.astype("float32"))},
               coords={"time": times, "y": ys, "x": xs},
               attrs={"crs": "EPSG:5070", **{f"source_{k}": v for k, v in meta.items()},
                      "reference_state": "per-cell time mean of analysis theta and wt_depth",
                      "status": "nominal rock-physics parameters, provisional"}
               ).to_zarr(run / "mechanics_daily.zarr", mode="w", consolidated=False)

    meta["dvs30_gif"] = make_diverging_gif(out["dvs30_pct"], out["dvs30_sd_pct"], times,
                                           viz / "dvs30.gif", "Change in Vs30 (top 30 m shear-wave velocity)",
                                           a.max_px, a.every)
    static_png(lit, vs30_static, viz / "mech_static.png", a.max_px)
    meta["static_extent_5070"] = [float(xs.min()) - 45, float(ys.min()) - 45,
                                  float(xs.max()) + 45, float(ys.max()) + 45]

    rows = []
    for c, name in CLASS_NAMES.items():
        m = ok & (lit == c)
        if m.sum() == 0:
            continue
        for k, t in enumerate(times):
            rows.append({"date": t.strftime("%Y-%m-%d"), "lithology": name, "cells": int(m.sum()),
                         **{v: float(np.nanmean(out[v][k][m])) for v in
                            ("dvs30_pct", "dvp30_pct", "drho30_pct", "dvs30_sd_pct")},
                         "vs30_mean": float(np.nanmean(out["vs30"][k][m]))})
    pd.DataFrame(rows).round(4).to_csv(viz / "mech_by_class.csv", index=False)
    meta["class_fraction"] = {CLASS_NAMES[c]: round(float((ok & (lit == c)).sum() / ok.sum()), 4)
                              for c in CLASS_NAMES}

    sites_csv = run / "sites.csv"
    if sites_csv.exists():
        S = pd.read_csv(sites_csv)
        S = S[S["kind"].isin(["insitu", "well"])]
        rows = []
        for _, s in S.iterrows():
            j, i = int(np.abs(ys - s["y"]).argmin()), int(np.abs(xs - s["x"]).argmin())
            if not ok[j, i] or abs(xs[i] - s["x"]) > 90 or abs(ys[j] - s["y"]) > 90:
                continue
            for k, t in enumerate(times):
                rows.append({"site": s["site"], "date": t.strftime("%Y-%m-%d"),
                             "lithology": CLASS_NAMES[int(lit[j, i])],
                             **{v: float(out[v][k, j, i]) for v in
                                ("vs30", "vp30", "rho30", "dvs30_pct", "dvp30_pct", "dvs30_sd_pct")}})
        pd.DataFrame(rows).round(4).to_csv(viz / "mech_sites.csv", index=False)
    pd.DataFrame(nsm.parameter_table()).to_csv(viz / "mech_params.csv", index=False)
    (viz / "mech_meta.json").write_text(json.dumps(meta, indent=2))
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
