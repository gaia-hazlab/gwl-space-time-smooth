"""Figures for the dv/v OSSE (scripts/osse_dvv.py). Every figure is labelled "synthetic OSSE".

    pixi run python scripts/osse_dvv_figures.py --out DIR      # DIR as given to osse_dvv.py

Reads the files the setup, nature, run and score stages wrote under DIR and writes PNGs to
DIR/figures. Figures are drawn at slide size (13.333 x 7.5 in, 144 dpi) with text of 14 pt or more.
The stations and points shown in the time-series panels are picked by fixed rules written in the
code (largest nature signal; qualifying points nearest a station), not by how the filter did.

Written with AI assistance (Claude Code), task C of the overnight run of 2026-12-07.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import osse_dvv as osse  # noqa: E402
from src.viz.fonts import register_inter  # noqa: E402

BLUE = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]
ORANGE = ["#fde4d6", "#f9b994", "#f68f5c", "#f47230", "#cf5519", "#9c3e10", "#6b2a0a"]
GREY = ["#f2f2f2", "#d4d4d4", "#b0b0b0", "#8c8c8c", "#666666", "#444444", "#222222"]
EXP_STYLE = {"E1": (GREY[4], "--", "E1 open loop"), "E2": (BLUE[5], "-", "E2 wells only"),
             "E3": (ORANGE[4], "-", "E3 wells + dv/v"), "E4": (ORANGE[2], ":", "E4 dv/v only"),
             "E5": (GREY[6], "-.", "E5 wells + dv/v, mis-specified"),
             "E3r": (BLUE[2], "--", "E3r wells + dv/v, member-referenced (exploratory)")}
TAG = "synthetic OSSE"
SIZE = (13.333, 7.5)
DPI = 144


def _style():
    register_inter(size=15)
    plt.rcParams.update({"axes.titlesize": 17, "axes.labelsize": 15, "xtick.labelsize": 14,
                         "ytick.labelsize": 14, "legend.fontsize": 14, "figure.titlesize": 20,
                         "axes.spines.top": False, "axes.spines.right": False})


def _fig(**kw):
    """A slide-size figure with a strip kept free at the bottom for the "synthetic OSSE" tag."""
    fig, ax = plt.subplots(figsize=SIZE, **kw)
    fig.set_layout_engine("constrained", rect=(0, 0.04, 1, 0.96))
    return fig, ax


def _save(fig, out: Path, name: str):
    fig.text(0.995, 0.005, TAG, ha="right", va="bottom", fontsize=14, color=GREY[5], style="italic")
    p = out / "figures" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(p, dpi=DPI)
    plt.close(fig)
    print(p)


def _grid_origin(st):
    """Cell-centre origin (x0, y0) of the 90 m grid, from the stations' coordinates and indices."""
    x0 = float(np.median(st.x_5070 - st.col * 90.0))
    y0 = float(np.median(st.y_5070 + st.row * 90.0))
    return x0, y0


def fig_map(out, st, w, pts, snaps):
    day = "2025-12-14"
    wt = snaps[day].astype(float)
    ny, nx = wt.shape
    x0, y0 = _grid_origin(st)
    # km east of column 0's centre and north of row 0's centre (row 0 is the northern edge)
    X = lambda x: (np.asarray(x) - x0) / 1e3
    Y = lambda y: (np.asarray(y) - y0) / 1e3
    ext = (-0.045, (nx - 0.5) * 0.09, -(ny - 0.5) * 0.09, 0.045)
    fig, ax = _fig()
    im = ax.imshow(wt, extent=ext, cmap="Blues_r", vmin=0, vmax=np.nanpercentile(wt, 95), origin="upper")
    cb = fig.colorbar(im, ax=ax, shrink=0.8)
    cb.set_label(f"nature water-table depth on {day} (m)")
    q = (pts.d_well_km > osse.X_KM) & (pts.d_sta_km < osse.Y_KM)
    ax.scatter(X(pts.x[~q]), Y(pts.y[~q]), s=6, color=GREY[3], label=f"withheld points ({(~q).sum()})")
    ax.scatter(X(pts.x[q]), Y(pts.y[q]), s=26, color=ORANGE[3], edgecolor="k", lw=0.4,
               label=f"qualifying withheld points ({q.sum()})")
    real = w[w.source == "real 2025-26 site"]
    extra = w[w.source != "real 2025-26 site"]
    ax.scatter(X(extra.x), Y(extra.y), s=40, marker="s", facecolor="none", edgecolor=BLUE[6], lw=1.2,
               label=f"synthetic deep-well sites, E2d/E3d ({len(extra)})")
    ax.scatter(X(real.x), Y(real.y), s=220, marker="*", color=BLUE[6], edgecolor="w",
               label="the one real well site (assimilated in E2, E3, E5)")
    for _, r in real.iterrows():
        ax.add_patch(plt.Circle((X(r.x), Y(r.y)), osse.X_KM, fill=False, ls="--", color=BLUE[6], lw=1.2))
    ax.plot([], [], ls="--", color=BLUE[6], lw=1.2, label=f"X = {osse.X_KM:g} km from the real well")
    ax.scatter(X(st.x_5070), Y(st.y_5070), s=90, marker="^", color=ORANGE[5], edgecolor="w", lw=0.8,
               label=f"seismic stations ({len(st)})")
    ax.set_xlabel("east (km)")
    ax.set_ylabel("north (km)")
    ax.set_aspect("equal")
    ax.set_xlim(ext[0], ext[1])
    ax.set_ylim(ext[2], ext[3])
    ax.legend(loc="upper right", bbox_to_anchor=(-0.12, 1.0), fontsize=14, frameon=False)
    ax.set_title("Synthetic OSSE geometry, DA test zone")
    _save(fig, out, "osse_map.png")


def fig_dvv_series(out, st, nat, dvv):
    days = pd.DatetimeIndex(nat["days"])
    b = osse.ASSIM_BAND
    clean = nat["clean"][:, :, b]
    sm = np.asarray((days >= osse.SCORE_START) & (days <= osse.SCORE_END))
    pick = np.argsort(clean[sm].std(0))[::-1][:3]              # fixed rule: largest nature signal
    fig, axes = _fig(nrows=len(pick), ncols=1, sharex=True)
    for ax, i in zip(axes, pick):
        ax.axvspan(pd.Timestamp(osse.ARTEFACT["start"]), pd.Timestamp(osse.ARTEFACT["end"]),
                   color=GREY[1], lw=0)
        ax.plot(days, 100 * clean[:, i], color="k", lw=2, label="nature, clean")
        od = nat["obs_day"]
        ax.plot(days[od], 100 * nat["obs_dvv"][od, i, b], "o", ms=4, color=GREY[4],
                label="synthetic observation")
        for e in ("E2", "E3", "E3r"):
            if e not in dvv:
                continue
            d = dvv[e]
            diag = d["analysis_diag"].fillna(False).astype(bool) if "analysis_diag" in d else False
            d = d[(d.station == i) & (d.band == b) & ~diag]          # forecasts, not analysis records
            c, ls, lab = EXP_STYLE[e]
            ax.plot(days[d.day.to_numpy()], 100 * d.prior_mean, ls, color=c, lw=1.8,
                    label=f"{e} forecast" + (" (exploratory)" if osse.EXPERIMENTS[e].get("exploratory") else ""))
        ax.set_ylabel("dv/v (%)")
        ax.set_title(f"{st.network[i]}.{st.station[i]}, 4-8 Hz", loc="left", fontsize=15)
    axes[0].legend(loc="lower left", ncol=2, fontsize=14)
    fig.suptitle("Synthetic OSSE: 4-8 Hz dv/v at the three stations with the largest nature signal\n"
                 "(grey band = synthetic source artefact)", fontsize=17)
    _save(fig, out, "osse_dvv_series.png")


def fig_wt_series(out, pts, nat, runs):
    days = pd.DatetimeIndex(nat["days"])
    q = ((pts.d_well_km > osse.X_KM) & (pts.d_sta_km < osse.Y_KM)).to_numpy()
    idx = np.flatnonzero(q)[np.argsort(pts.d_sta_km.to_numpy()[q])][:3]   # fixed rule: nearest a station
    fig, axes = _fig(nrows=1, ncols=len(idx))
    for ax, j in zip(np.atleast_1d(axes), idx):
        ax.axvspan(pd.Timestamp(osse.SCORE_START), days[-1], color=GREY[0], lw=0)
        ax.plot(days, nat["wt_pts"][:, j], color="k", lw=2.2, label="nature")
        for e in ("E1", "E2", "E3", "E3r"):
            if e not in runs:
                continue
            ens = runs[e]["ens_wt"][:, :, j].astype(float)
            c, ls, lab = EXP_STYLE[e]
            m, s = ens.mean(1), ens.std(1, ddof=1)
            ax.plot(days, m, ls, color=c, lw=1.8, label=lab)
            if e in ("E2", "E3"):
                ax.fill_between(days, m - s, m + s, color=c, alpha=0.18, lw=0)
        ax.invert_yaxis()
        ax.set_title(f"withheld point {j}: {pts.d_sta_km[j]:.1f} km to a station,\n"
                     f"{pts.d_well_km[j]:.0f} km to the well", fontsize=14)
        ax.tick_params(axis="x", labelrotation=30)
    np.atleast_1d(axes)[0].set_ylabel("water-table depth (m)")
    h, lab = np.atleast_1d(axes)[0].get_legend_handles_labels()
    fig.legend(h, lab, loc="outside lower center", ncol=3, fontsize=14)
    fig.suptitle("Synthetic OSSE: water table at the three qualifying points nearest a station\n"
                 "(band = ensemble mean ±1 sd; grey background = scoring days)", fontsize=17)
    _save(fig, out, "osse_wt_series.png")


def fig_crps_distance(out):
    p = out / "crps_by_station_distance.csv"
    if not p.exists():
        return
    d = pd.read_csv(p)
    fig, ax = _fig()
    labels = [f"{lo:g}-{hi:g}" for lo, hi in zip(*[d[d.exp == d.exp.iloc[0]][k] for k in ("d_sta_lo", "d_sta_hi")])]
    xs = np.arange(len(labels))
    for e, (c, ls, lab) in EXP_STYLE.items():
        x = d[d.exp == e]
        if len(x):
            ax.plot(xs, x.crps, ls, marker="o", color=c, lw=2, ms=7, label=lab)
    n = d[d.exp == d.exp.iloc[0]].n.to_numpy()
    ax.set_xticks(xs, [f"{lab} km\n(n={k})" for lab, k in zip(labels, n)])
    ax.axvline(2.5 + 0.0, color=GREY[3], lw=1, ls=":")
    ax.text(2.45, ax.get_ylim()[1], f"Y = {osse.Y_KM:g} km ", ha="right", va="top", fontsize=14, color=GREY[5])
    ax.set_xlabel("distance to the nearest seismic station")
    ax.set_ylabel("mean CRPS of water-table depth (m)")
    ax.set_title(f"Synthetic OSSE: CRPS at withheld points more than {osse.X_KM:g} km from the well, "
                 "scoring days 2025-11-15 to 2026-01-31", fontsize=16)
    ax.legend()
    _save(fig, out, "osse_crps_distance.png")


def fig_gain_offset(out, st, nat, runs):
    sm_days = pd.DatetimeIndex(nat["days"])
    sm = np.asarray((sm_days >= osse.SCORE_START) & (sm_days <= osse.SCORE_END))
    sig = nat["clean"][sm][:, :, osse.ASSIM_BAND].std(0)
    strong = sig > 2e-4
    fig, (a1, a2) = _fig(nrows=1, ncols=2)
    marks = {"E3": ("o", ORANGE[4]), "E5": ("s", GREY[6]), "E5a": ("^", BLUE[4]), "E5b": ("v", BLUE[6]),
             "E3r": ("D", BLUE[2])}
    lim = [0.03, 6]
    for e, (mk, c) in marks.items():
        if e not in runs:
            continue
        opn = osse.EXPERIMENTS[e]["op"]
        ge = nat[f"g_eff_{opn}"]
        g = runs[e]["g_mean"][-1]
        a1.scatter(ge[strong], g[strong], marker=mk, s=70, color=c, edgecolor="k", lw=0.4,
                   label=f"{e} ({osse.FILTER_OP[opn]['n_s']:.3g} n_s, {osse.FILTER_OP[opn]['vs30_factor']:g} Vs30)"
                   + (", exploratory" if osse.EXPERIMENTS[e].get("exploratory") else ""))
        a1.scatter(ge[~strong], g[~strong], marker=mk, s=30, facecolor="none", edgecolor=c, lw=0.8)
    t = np.geomspace(*lim, 50)
    a1.plot(t, t, color="k", lw=1)
    a1.fill_between(t, 0.7 * t, 1.3 * t, color=GREY[1], lw=0, label="±30 %")
    a1.set_xscale("log"); a1.set_yscale("log")
    a1.set_xlim(lim); a1.set_ylim(lim)
    a1.set_xlabel("effective true gain g_eff")
    a1.set_ylabel("estimated gain, last day (ensemble mean)")
    a1.set_title("Gain (filled: nature signal sd > 0.02 %)", fontsize=15)
    a1.legend(fontsize=12, loc="upper left")
    vmax = 0.0
    for e in ("E3", "E3r"):                  # each against its own effective offset (osse._o_eff)
        if e not in runs:
            continue
        oe = osse._o_eff(nat, e, sm_days) + nat["thermal"][-1]
        o = runs[e]["o_mean"][-1][:, osse.ASSIM_BAND]
        mk, c = marks[e]
        a2.scatter(100 * oe, 100 * o, marker=mk, s=60, color=c, edgecolor="k", lw=0.4,
                   label=e + (" (exploratory)" if osse.EXPERIMENTS[e].get("exploratory") else ""))
        vmax = max(vmax, 100 * np.nanmax(np.abs(np.r_[oe, o])) * 1.1)
    if vmax > 0:
        a2.plot([-vmax, vmax], [-vmax, vmax], color="k", lw=1)
        a2.set_xlim(-vmax, vmax); a2.set_ylim(-vmax, vmax)
        a2.set_xlabel("effective offset + thermal term on the last day (%)")
        a2.set_ylabel("estimated offset, last day (%)")
        a2.set_title("Offset, 4-8 Hz", fontsize=15)
        a2.legend(fontsize=12, loc="upper left")
    fig.suptitle("Synthetic OSSE: estimated gain and offset against their effective true values", fontsize=17)
    _save(fig, out, "osse_gain_offset.png")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    _style()
    st, w, pts = osse._load_setup(out)
    nat = np.load(out / "nature.npz")
    snaps = np.load(out / "nature_snapshots.npz")
    runs = {e: np.load(out / f"run_{e}.npz") for e in osse.EXPERIMENTS if (out / f"run_{e}.npz").exists()}
    dvv = {e: pd.read_parquet(out / f"dvv_{e}.parquet") for e in runs if (out / f"dvv_{e}.parquet").exists()}
    fig_map(out, st, w, pts, snaps)
    fig_dvv_series(out, st, nat, dvv)
    fig_wt_series(out, pts, nat, runs)
    fig_crps_distance(out)
    fig_gain_offset(out, st, nat, runs)
    meta = dict(source="scripts/osse_dvv_figures.py", label=TAG, experiments=list(runs))
    (out / "figures" / "figures.json").write_text(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main()
