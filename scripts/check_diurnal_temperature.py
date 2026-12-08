"""Check the hourly temperature of the hourly runs against SNOTEL hourly air temperature.

    PROJ_NETWORK=ON pixi run python scripts/check_diurnal_temperature.py --out <dir>

The hourly runs spread PRISM's daily temperature over the hours of a PRISM day either flat (the
daily mean every hour) or as a cosine peaking at 15:00 PST (``src.models.subdaily_forcing``).
This script compares both with the hourly air temperature (element TOBS, an instantaneous
reading at the hour; the mean of an hour is taken as the mean of the readings at its two ends)
at the corridor's three SNOTEL stations, December 2025:

  day_window.csv     which 24 h window PRISM's daily maximum and minimum match: the station's
                     max and min over the PRISM day (13:00 UTC D-1 .. 12:00 UTC D), over the
                     Pacific calendar day D and over day D-1; correlation and mean difference
  shape.csv          the mean diurnal anomaly by Pacific hour (observed, and the cosine), as a
                     fraction of the day's half range, on wet and dry PRISM days
  hourly_error.csv   per station and wet/dry: RMSE of hourly temperature for the flat day and the
                     cosine day, both from PRISM at the station's 90 m cell, and for the cosine
                     built from the station's own daily mean, max and min (shape error only)
  hour_labels.csv    per station: correlation of Stage IV hourly precipitation at the station
                     cell with the station's hourly precipitation increments (element PREC),
                     lags -6..6 h; a peak at 0 says the two sets of hour labels agree
  rain_fraction.csv  per station: December precipitation (Stage IV, station cell) and the share
                     that falls as rain under the model's rain/snow ramp (0 to 4 degC) with the
                     flat day, the cosine day and the observed hourly temperature
  figures/diurnal_shape.png

Wet day: PRISM precipitation at the station cell >= 10 mm; dry: < 1 mm. SNOTEL air temperature
has known sensor biases; the shape and the window are what this checks, not the level.

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.soil_state_inputs import load_inputs  # noqa: E402
from src.data.fetch_snotel import fetch_hourly_element  # noqa: E402
from src.data.stage4_regrid import Stage4Hourly  # noqa: E402
from src.models.forecast import T_SNOW_HI, T_SNOW_LO  # noqa: E402
from src.models.subdaily_forcing import (LOCAL_UTC_OFFSET_H, diurnal_temperature,  # noqa: E402
                                         prism_day, prism_day_hours)

STATIONS = ("1085:WA:SNTL", "679:WA:SNTL", "942:WA:SNTL")
WET_MM, DRY_MM = 10.0, 1.0


def rain_share(p, t):
    f = np.clip((t - T_SNOW_LO) / (T_SNOW_HI - T_SNOW_LO), 0.0, 1.0)
    return float((p * f).sum() / p.sum()) if p.sum() > 0 else np.nan


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ref", default="data/processed/soil_state_enkf/cal2025_nosmap")
    ap.add_argument("--manifest", default="data/processed/soil_state_inputs.json")
    ap.add_argument("--first-day", default="2025-12-01")
    ap.add_argument("--last-day", default="2025-12-31")
    ap.add_argument("--stage4-dir", default="data/raw/stage4")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    (out / "figures").mkdir(parents=True, exist_ok=True)
    days = pd.date_range(a.first_day, a.last_day, freq="D")
    s = json.loads((Path(a.ref) / "summary.json").read_text())
    inp = load_inputs(a.manifest, str(days[0].date()), str(days[-1].date()), bbox=s["bbox_5070"],
                      smap=False)
    sites = inp.sites
    hours = pd.date_range(days[0] - pd.Timedelta(hours=11), days[-1] + pd.Timedelta(hours=12),
                          freq="h")
    # local standard time strings for AWDB, one day of margin on each side
    lst0 = (hours[0] + pd.Timedelta(hours=LOCAL_UTC_OFFSET_H) - pd.Timedelta(days=1))
    lst1 = (hours[-1] + pd.Timedelta(hours=LOCAL_UTC_OFFSET_H) + pd.Timedelta(days=1))

    win_rows, shape_rows, err_rows, rain_rows, label_rows = [], [], [], [], []
    for st in STATIONS:
        site = f"sm:{st}"
        if site not in sites.index:
            continue
        x, y = (float(v) for v in sites.loc[site, ["x", "y"]])
        r, c = int(round((inp.y0 - y) / inp.res)), int(round((x - inp.x0) / inp.res))
        tobs = fetch_hourly_element(st, "TOBS", f"{lst0:%Y-%m-%d %H:%M}", f"{lst1:%Y-%m-%d %H:%M}")
        tobs = ((tobs - 32.0) * 5.0 / 9.0).where(lambda v: v.between(-40, 40))
        # mean of the hour ending t (what the model's hourly temperature is), from the readings
        # at its two ends
        thour = ((tobs + tobs.shift(freq="h")) / 2.0).reindex(hours)
        prism = pd.DataFrame({v: [inp.field(v, d)[r, c] for d in days]
                              for v in ("tmean_c", "tmin_c", "tmax_c", "precip_mm")}, index=days)
        s4 = Stage4Hourly(a.stage4_dir, hours, np.array([x]), np.array([y]), inp.res,
                          np.ones((1, 1), bool))
        p_h = pd.Series([s4.hour(t)[0, 0] for t in hours], index=hours)

        # hour labels: Stage IV (hour ending t, UTC) against SNOTEL's accumulated precipitation
        acc = fetch_hourly_element(st, "PREC", f"{lst0:%Y-%m-%d %H:%M}", f"{lst1:%Y-%m-%d %H:%M}")
        inc = (acc.diff() * 25.4).where(lambda v: v.between(0, 50)).reindex(hours)
        for lag in range(-6, 7):
            x = p_h.shift(lag)            # positive lag: the station records after Stage IV
            ok = x.notna() & inc.notna()
            label_rows.append({"station": st, "lag_h": lag, "n_hours": int(ok.sum()),
                               "r": np.corrcoef(x[ok], inc[ok])[0, 1] if ok.sum() > 50
                               else np.nan})

        # which window PRISM's daily max and min belong to
        def stat(window_hours):
            v = tobs.reindex(window_hours)
            return (v.max(), v.min()) if v.notna().sum() >= 20 else (np.nan, np.nan)
        for name, shift_h in (("PRISM day (readings 13Z D-1 .. 12Z D)", 0),
                              ("Pacific day D (readings 08Z D .. 07Z D+1)", 19),
                              ("Pacific day D-1", -5)):
            mx, mn = zip(*[stat(prism_day_hours(d) + pd.Timedelta(hours=shift_h)) for d in days])
            mx, mn = pd.Series(mx, index=days), pd.Series(mn, index=days)
            for var, o in (("tmax_c", mx), ("tmin_c", mn)):
                ok = o.notna()
                win_rows.append({"station": st, "window": name, "variable": var,
                                 "n_days": int(ok.sum()),
                                 "r": np.corrcoef(o[ok], prism[var][ok])[0, 1],
                                 "mean_station_minus_prism": float((o[ok] - prism[var][ok]).mean())})

        # hourly temperature: flat, cosine (PRISM), cosine (station's own daily values)
        for d in days:
            hrs = prism_day_hours(d)
            ob = thour.reindex(hrs)
            if ob.notna().sum() < 22:
                continue
            kind = "wet" if prism.at[d, "precip_mm"] >= WET_MM else \
                "dry" if prism.at[d, "precip_mm"] < DRY_MM else "other"
            tm, tn, tx = (np.array([prism.at[d, v]]) for v in ("tmean_c", "tmin_c", "tmax_c"))
            cos_p = diurnal_temperature(tm, tn, tx, hrs)[:, 0]
            om, on, ox = ob.mean(), ob.min(), ob.max()
            cos_o = diurnal_temperature(np.array([om]), np.array([on]), np.array([ox]), hrs)[:, 0]
            ok = ob.notna().to_numpy()
            err_rows.append({"station": st, "day": d, "kind": kind,
                             "se_flat": float(((ob.to_numpy() - tm[0])[ok] ** 2).mean()),
                             "se_cos_prism": float(((ob.to_numpy() - cos_p)[ok] ** 2).mean()),
                             "se_cos_station": float(((ob.to_numpy() - cos_o)[ok] ** 2).mean()),
                             "se_flat_station": float(((ob.to_numpy() - om)[ok] ** 2).mean())})
            half = max((ox - on) / 2.0, 0.25)
            loc_h = (hrs + pd.Timedelta(hours=LOCAL_UTC_OFFSET_H)).hour
            for h, vo, vc in zip(loc_h, (ob.to_numpy() - om) / half, (cos_o - om) / half):
                shape_rows.append({"station": st, "kind": kind, "hour_pst": int(h),
                                   "obs": vo, "cosine": vc})
        # share of precipitation falling as rain, hour by hour at the station cell
        tf = pd.Series(prism["tmean_c"].reindex(prism_day(hours)).to_numpy(), index=hours)
        tc = pd.concat([pd.Series(diurnal_temperature(
            np.array([prism.at[d, "tmean_c"]]), np.array([prism.at[d, "tmin_c"]]),
            np.array([prism.at[d, "tmax_c"]]), prism_day_hours(d))[:, 0],
            index=prism_day_hours(d)) for d in days])
        to = thour
        ok = to.notna()
        rain_rows.append({"station": st, "precip_mm": float(p_h.sum()),
                          "hours_with_obs_T": int(ok.sum()),
                          "precip_mm_hours_with_obs_T": float(p_h[ok].sum()),
                          "rain_share_flat": rain_share(p_h[ok], tf[ok]),
                          "rain_share_cosine": rain_share(p_h[ok], tc[ok]),
                          "rain_share_station_T": rain_share(p_h[ok], to[ok]),
                          "mean_T_station_minus_prism_flat": float((to[ok] - tf[ok]).mean())})

    pd.DataFrame(win_rows).to_csv(out / "day_window.csv", index=False, float_format="%.4g")
    sh = pd.DataFrame(shape_rows)
    comp = sh.groupby(["kind", "hour_pst"])[["obs", "cosine"]].mean().reset_index()
    comp.to_csv(out / "shape.csv", index=False, float_format="%.4g")
    er = pd.DataFrame(err_rows)
    e = er.groupby(["station", "kind"]).agg(n_days=("day", "size"),
                                            rmse_flat=("se_flat", "mean"),
                                            rmse_cos_prism=("se_cos_prism", "mean"),
                                            rmse_flat_station=("se_flat_station", "mean"),
                                            rmse_cos_station=("se_cos_station", "mean"))
    for col in [c for c in e.columns if c.startswith("rmse")]:
        e[col] = np.sqrt(e[col])
    e.reset_index().to_csv(out / "hourly_error.csv", index=False, float_format="%.4g")
    pd.DataFrame(rain_rows).to_csv(out / "rain_fraction.csv", index=False, float_format="%.4g")
    pd.DataFrame(label_rows).to_csv(out / "hour_labels.csv", index=False, float_format="%.4g")

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 11, "axes.spines.top": False, "axes.spines.right": False,
                         "axes.grid": True, "grid.color": "#e6e6e6", "grid.linewidth": 0.6})
    fig, ax = plt.subplots(figsize=(7.5, 4.5))
    # hours in the order of the PRISM day: 05 PST (hour ending 13 UTC) to 04 PST next day
    start = int(12 + LOCAL_UTC_OFFSET_H + 1) % 24
    pos = lambda h: (np.asarray(h) - start) % 24
    cos = comp[comp["kind"] == "dry"].set_index("hour_pst")["cosine"]
    o = np.argsort(pos(cos.index))
    ax.plot(pos(cos.index)[o], cos.to_numpy()[o], color="#666666", lw=1.6, ls="--",
            label="cosine (model)")
    for kind, col in (("dry", "#257de0"), ("wet", "#f47230")):
        d = comp[comp["kind"] == kind].set_index("hour_pst")
        o = np.argsort(pos(d.index))
        ax.plot(pos(d.index)[o], d["obs"].to_numpy()[o], "o-", color=col, lw=1.6, ms=4,
                label=f"SNOTEL, {kind} days (station-days: {len(er[er['kind'] == kind])})")
    ticks = np.arange(0, 24, 3)
    ax.set_xticks(ticks)
    ax.set_xticklabels([f"{(t + start) % 24:02d}" for t in ticks])
    ax.set_xlabel("hour (PST), in the order of the PRISM day")
    ax.set_ylabel("(T - daily mean) / half daily range")
    ax.set_title("December 2025, 3 SNOTEL stations, PRISM-day windows", loc="left", fontsize=11)
    ax.legend(frameon=False, fontsize=9)
    fig.tight_layout()
    fig.savefig(out / "figures" / "diurnal_shape.png", dpi=120)
    plt.close(fig)

    with pd.option_context("display.width", 200, "display.max_columns", 20):
        print(pd.DataFrame(win_rows).round(3).to_string(index=False))
        print(e.round(2))
        print(pd.DataFrame(rain_rows).round(3).to_string(index=False))


if __name__ == "__main__":
    main()
