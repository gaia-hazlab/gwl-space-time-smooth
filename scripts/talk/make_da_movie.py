"""Talk movie: how ensemble Kalman data assimilation corrects the water table, on the synthetic twin
experiment of tests/test_soil_state_enkf.py (wet regime).

A model run with its own forcing perturbations and starting water table is the truth. Sixteen
sites, on a 7 km lattice over a 30 x 30 km grid of 1 km cells, measure soil moisture (sigma 0.01)
and depth to water (sigma 0.05 m) every second day. A 24-member ensemble runs once without
observations (open loop) and once assimilating them. Each frame is one day:

  truth | open-loop ensemble mean | assimilated ensemble mean       (water-table depth, m)
  the 24 members at one cell with no sensor, open loop and assimilated, against the truth
  RMSE of water-table depth over cells without a sensor, open loop and assimilated

The numbers are those of the test (same seeds and settings); nothing here is real data.

    PYTHONPATH=. python scripts/talk/make_da_movie.py [--dpi 288] [--frames 0 45 89]

White background, a full 16:9 slide; 288 dpi gives 3840 x 2160. Writes
data/processed/talk/da_movie_light_<4k|hd>.mp4 (ffmpeg through `pixi exec`).

Produced with AI assistance (Claude Code)."""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from src.models.soil_state_enkf import FilterConfig, Obs, PerturbationSpec, SoilStateEnKF
from src.models.water_budget import budget_constants

OUT = Path("data/processed/talk")
NO_PARAMS = dict(theta_fc_sigma=0.0, drain_tau_log_sigma=0.0, sy_log_sigma=0.0)


def run(seed=7, n_days=90, pet_mm=1.5, precip_mean_mm=5.0):
    """The wet-regime twin of tests/test_soil_state_enkf.py::_twin, recording every day."""
    rng = np.random.default_rng(seed)
    shape, res = (30, 30), 1000.0
    wp = 0.08 + 0.04 * rng.random(shape)
    fc, sat = wp + 0.18, wp + 0.38
    hand = 3 + 15 * rng.random(shape)
    c = budget_constants(wp, fc, sat, 3.0, shape, root_depth_m=1.0, dt_days=1.0, hand_m=hand,
                         slope_tan=0.1)
    precip = rng.gamma(0.5, 2 * precip_mean_mm, (n_days, 1, 1)) * np.ones(shape)
    tmean = 8 + 3 * rng.standard_normal((n_days, 1, 1)) * np.ones(shape)
    pet = pet_mm * np.ones((n_days, *shape))
    spec = PerturbationSpec(coarse_m=8000.0, seed=seed, **NO_PARAMS)
    truth = SoilStateEnKF(c, np.ones(shape, bool), res, 0.0, 0.0, FilterConfig(n_members=1),
                          PerturbationSpec(coarse_m=8000.0, seed=99, **NO_PARAMS))
    cfg = FilterConfig(n_members=24, loc_c_m={"insitu": 6000.0, "smap": 6000.0, "well": 6000.0})
    ol = SoilStateEnKF(c, np.ones(shape, bool), res, 0.0, 0.0, cfg, spec)
    da = SoilStateEnKF(c, np.ones(shape, bool), res, 0.0, 0.0, cfg,
                       PerturbationSpec(coarse_m=8000.0, seed=seed, **NO_PARAMS))
    obs_rc = [(r, q) for r in range(2, 30, 7) for q in range(2, 30, 7)]
    mask = np.zeros(shape, bool)
    for r, q in obs_rc:
        mask[r, q] = True
    orng = np.random.default_rng(seed + 1)
    rec = dict(truth=[], ol=[], da=[], ol_m=[], da_m=[], obs_day=[], precip=precip[:, 0, 0])
    probe = (12, 12)                       # no sensor; 3 cells from the nearest
    assert not mask[probe]
    for d in range(n_days):
        for m in (truth, ol, da):
            m.forecast(precip[d], tmean[d], pet[d])
        obs_today = d % 2 == 0
        if obs_today:
            obs = []
            for r, q in obs_rc:
                cell = np.array([r * shape[1] + q])
                th = truth.theta[0, r, q] + 0.01 * orng.standard_normal()
                wd = truth.wt_depth[0, r, q] + 0.05 * orng.standard_normal()
                obs.append(Obs("insitu", "theta", th, 0.01, cell, q * res, -r * res))
                obs.append(Obs("well", "wt_depth", wd, 0.05, cell, q * res, -r * res))
            da.assimilate(obs)
        rec["truth"].append(truth.wt_depth[0].copy())
        rec["ol"].append(ol.wt_depth.mean(0))
        rec["da"].append(da.wt_depth.mean(0))
        rec["ol_m"].append(ol.wt_depth[:, probe[0], probe[1]].copy())
        rec["da_m"].append(da.wt_depth[:, probe[0], probe[1]].copy())
        rec["obs_day"].append(obs_today)
    rec = {k: np.array(v) for k, v in rec.items()}
    rec.update(mask=mask, probe=probe, obs_rc=np.array(obs_rc))
    e = lambda f: np.sqrt(((f - rec["truth"])[:, ~mask] ** 2).mean(1))  # noqa: E731
    rec["rmse_ol"], rec["rmse_da"] = e(rec["ol"]), e(rec["da"])
    return rec


ORANGE = ["#fef1ea", "#fde4d6", "#f9b994", "#f68f5c", "#f47230", "#cf5519", "#9c3e10", "#6b2a0a"]
INK, INK2, EDGE = "#191919", "#555555", "#9c9c9c"
C_OL, C_DA, C_RED = "#8c8c8c", "#257de0", "#b5302a"


def render(rec, frames=None, dpi=288):
    """Draw one PNG per day at slide size (13.3334 x 7.5 in; 288 dpi = 3840 x 2160), so matplotlib
    points are slide points: nothing under 14 pt, titles and axis labels 18 pt or more."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import LinearSegmentedColormap
    from matplotlib.ticker import MaxNLocator
    plt.rcParams.update({"font.size": 16, "font.family": "Liberation Sans", "text.color": INK,
                         "axes.labelcolor": INK, "xtick.color": INK2, "ytick.color": INK2,
                         "xtick.labelsize": 15, "ytick.labelsize": 15, "axes.edgecolor": EDGE})
    cmap = LinearSegmentedColormap.from_list("depth", ORANGE)
    fr = OUT / f"da_frames_light_{dpi}"
    fr.mkdir(parents=True, exist_ok=True)
    n = len(rec["truth"])
    vmin, vmax = np.percentile(rec["truth"], [2, 98])
    lo = min(rec["ol_m"].min(), rec["da_m"].min(), rec["truth"][:, 12, 12].min()) - 0.1
    hi = max(rec["ol_m"].max(), rec["da_m"].max(), rec["truth"][:, 12, 12].max()) + 0.1
    days = np.arange(1, n + 1)
    for d in (range(n) if frames is None else frames):
        fig = plt.figure(figsize=(13.3334, 7.5), dpi=dpi, facecolor="white")
        fig.text(0.03, 0.935, "How data assimilation finds the water table", fontsize=26,
                 fontweight="bold")
        fig.text(0.03, 0.885, "Synthetic twin: a known truth, 16 sensors every 2nd day, 24 members",
                 fontsize=16, color=INK2)
        fig.text(0.97, 0.935, f"day {d + 1:2d}", fontsize=26, ha="right", family="Liberation Mono")
        titles = ("truth", "no data (open loop)", "with data (assimilated)")
        for i, (key, title) in enumerate(zip(("truth", "ol", "da"), titles, strict=True)):
            ax = fig.add_axes([0.04 + 0.26 * i, 0.43, 0.225, 0.40])
            im = ax.imshow(rec[key][d], cmap=cmap, vmin=vmin, vmax=vmax, origin="upper",
                           extent=(0, 30, 30, 0))
            ax.set_title(title, fontsize=19, fontweight="bold")
            ax.set_xticks([]); ax.set_yticks([])
            for sp in ax.spines.values():
                sp.set_edgecolor(EDGE)
            if key == "da":
                ax.scatter(rec["obs_rc"][:, 1] + 0.5, rec["obs_rc"][:, 0] + 0.5, marker="^", s=90,
                           c=C_DA if rec["obs_day"][d] else "#d9d9d9", edgecolors="white", lw=1.2)
            if key != "truth":
                err = np.sqrt(((rec[key][d] - rec["truth"][d])[~rec["mask"]] ** 2).mean())
                ax.text(0.03, 0.04, f"error {err:.2f} m", transform=ax.transAxes, fontsize=16,
                        bbox=dict(facecolor="white", alpha=0.85, lw=0))
            ax.plot(12.5, 12.5, "o", mfc="none", mec=C_RED, ms=16, mew=2.5)
        cax = fig.add_axes([0.81, 0.45, 0.013, 0.36])
        cb = fig.colorbar(im, cax=cax, extend="both")   # open-loop mean runs past the truth range
        cb.outline.set_edgecolor(EDGE)
        cb.set_label("depth to water, m (dark = deep)", fontsize=17)
        cb.ax.tick_params(labelsize=15)
        cb.ax.yaxis.set_major_locator(MaxNLocator(5))
        fig.text(0.04, 0.385, "red circle: no sensor   ·   blue triangles: sensors reporting today"
                 "   ·   each sensor corrects cells within ~6 km", fontsize=15, color=INK2)
        ax = fig.add_axes([0.07, 0.11, 0.52, 0.205])
        ax.plot(days[:d + 1], rec["ol_m"][:d + 1], color=C_OL, lw=0.8, alpha=0.6)
        ax.plot(days[:d + 1], rec["da_m"][:d + 1], color=C_DA, lw=0.8, alpha=0.6)
        ax.plot(days[:d + 1], rec["truth"][:d + 1, 12, 12], color=INK, lw=3)
        ax.plot([], [], color=C_OL, lw=2.5, label="open loop")
        ax.plot([], [], color=C_DA, lw=2.5, label="assimilated")
        ax.plot([], [], color=INK, lw=3, label="truth")
        ax.set_xlim(1, n); ax.set_ylim(hi, lo)
        ax.yaxis.set_major_locator(MaxNLocator(3))
        ax.set_xlabel("day", fontsize=17, labelpad=2); ax.set_ylabel("depth, m", fontsize=17)
        ax.set_title("24 members at the red-circle cell", fontsize=18, loc="left")
        ax.legend(loc="lower right", fontsize=15, ncol=3, handlelength=1.4, columnspacing=1.0,
                  frameon=True, facecolor="white", edgecolor="none", framealpha=0.85)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        ax = fig.add_axes([0.69, 0.11, 0.28, 0.205])
        ax.plot(days[:d + 1], rec["rmse_ol"][:d + 1], color=C_OL, lw=2.5, label="open loop")
        ax.plot(days[:d + 1], rec["rmse_da"][:d + 1], color=C_DA, lw=2.5, label="assimilated")
        ax.set_xlim(1, n); ax.set_ylim(0, max(rec["rmse_ol"].max(), rec["rmse_da"].max()) * 1.1)
        ax.yaxis.set_major_locator(MaxNLocator(3))
        ax.set_xlabel("day", fontsize=17, labelpad=2); ax.set_ylabel("RMSE, m", fontsize=17)
        ax.set_title("error away from sensors", fontsize=18, loc="left")
        ax.legend(frameon=False, fontsize=15, handlelength=1.4)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        fig.text(0.97, 0.006, "synthetic test, not field data · made with AI assistance (Claude Code)",
                 fontsize=14, color=INK2, ha="right", va="bottom")
        fig.savefig(fr / f"d{d:03d}.png", facecolor="white")
        plt.close(fig)
    if frames is not None:
        return
    out = OUT / f"da_movie_light_{'4k' if dpi >= 288 else 'hd'}.mp4"
    cmd = ["pixi", "exec", "ffmpeg", "-y", "-framerate", "6", "-i", str((fr / "d%03d.png").resolve()),
           "-c:v", "libx264", "-preset", "slow", "-profile:v", "high", "-level", "5.1",
           "-pix_fmt", "yuv420p", "-crf", "18", "-movflags", "+faststart", str(out.resolve())]
    subprocess.run(cmd, check=True, cwd="/tmp", capture_output=True)
    return out


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--frames", type=int, nargs="+", metavar="DAY",
                    help="draw only these days (0-based), no movie")
    ap.add_argument("--dpi", type=int, default=288, help="288: 3840 x 2160; 144: 1920 x 1080")
    args = ap.parse_args()
    rec = run()
    n = len(rec["truth"])
    bad = [f for f in args.frames or [] if not 0 <= f < n]
    if bad:
        ap.error(f"--frames: days {bad} are outside 0..{n - 1}")
    h = len(rec["truth"]) // 2
    print(f"second-half mean RMSE of water-table depth on cells without a sensor: open loop "
          f"{rec['rmse_ol'][h:].mean():.3f} m, assimilated {rec['rmse_da'][h:].mean():.3f} m")
    out = render(rec, args.frames, args.dpi)
    if out:
        print("wrote", out)


if __name__ == "__main__":
    main()
