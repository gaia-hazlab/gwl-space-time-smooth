"""Talk movie: how the ensemble Kalman filter corrects the water table, on the synthetic twin
experiment of tests/test_soil_state_enkf.py (wet regime).

A model run with its own forcing perturbations and starting water table is the truth. Sixteen
sites, on a 7 km lattice over a 30 x 30 km grid of 1 km cells, measure soil moisture (sigma 0.01)
and depth to water (sigma 0.05 m) every second day. A 24-member ensemble runs once without
observations (open loop) and once assimilating them (filter). Each frame is one day:

  truth | open-loop ensemble mean | filter ensemble mean       (water-table depth, m)
  the 24 members at one cell with no sensor, open loop and filter, against the truth
  RMSE of water-table depth over cells without a sensor, open loop and filter

The numbers are those of the test (same seeds and settings); nothing here is real data.

    PYTHONPATH=. python scripts/talk/make_da_movie.py

Writes data/processed/talk/da_movie.mp4 (ffmpeg through `pixi exec`).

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


def render(rec):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 13, "text.color": "#e8e8e8", "axes.labelcolor": "#e8e8e8",
                         "xtick.color": "#bdbdbd", "ytick.color": "#bdbdbd",
                         "axes.edgecolor": "#6a6a6a"})
    fr = OUT / "da_frames"
    fr.mkdir(parents=True, exist_ok=True)
    n = len(rec["truth"])
    vmin, vmax = np.percentile(rec["truth"], [2, 98])
    lo = min(rec["ol_m"].min(), rec["da_m"].min(), rec["truth"][:, 12, 12].min()) - 0.1
    hi = max(rec["ol_m"].max(), rec["da_m"].max(), rec["truth"][:, 12, 12].max()) + 0.1
    days = np.arange(1, n + 1)
    for d in range(n):
        fig = plt.figure(figsize=(16, 9), dpi=120, facecolor="#0e0e10")
        fig.text(0.03, 0.94, "Data assimilation: how the filter finds the water table",
                 fontsize=22, fontweight="bold")
        fig.text(0.03, 0.905, "Synthetic twin experiment: a known truth, 16 sites measuring soil moisture and depth to water every 2nd day, 24 ensemble members",
                 fontsize=12, color="#bdbdbd")
        fig.text(0.97, 0.94, f"day {d + 1:2d}", fontsize=22, ha="right", family="DejaVu Sans Mono")
        titles = ("truth", "model without data (open-loop mean)", "model + data (filter mean)")
        for i, (key, title) in enumerate(zip(("truth", "ol", "da"), titles)):
            ax = fig.add_axes([0.04 + 0.295 * i, 0.43, 0.26, 0.41], facecolor="#0e0e10")
            im = ax.imshow(rec[key][d], cmap="viridis_r", vmin=vmin, vmax=vmax, origin="upper",
                           extent=(0, 30, 30, 0))
            ax.set_title(title, fontsize=14, color="#ffffff")
            ax.set_xticks([]); ax.set_yticks([])
            if key == "da":
                ax.scatter(rec["obs_rc"][:, 1] + 0.5, rec["obs_rc"][:, 0] + 0.5, marker="^", s=60,
                           c="#ffd166" if rec["obs_day"][d] else "#6a6a6a", edgecolors="black")
            if key != "truth":
                err = np.sqrt(((rec[key][d] - rec["truth"][d])[~rec["mask"]] ** 2).mean())
                ax.text(0.03, 0.04, f"error {err:.2f} m", transform=ax.transAxes, fontsize=13,
                        color="#ffffff", bbox=dict(facecolor="#0e0e10", alpha=0.7, lw=0))
            ax.plot(12.5, 12.5, "o", mfc="none", mec="#ff6b6b", ms=14, mew=2)
        cax = fig.add_axes([0.915, 0.45, 0.012, 0.37])
        cb = fig.colorbar(im, cax=cax)
        cb.set_label("depth to water, m", fontsize=11)
        fig.text(0.04, 0.395, "Red circle: a cell with no sensor. Yellow triangles: sensors reporting today. The filter corrects cells within about 6 km of a sensor (its localization radius).",
                 fontsize=11, color="#bdbdbd")
        ax = fig.add_axes([0.06, 0.1, 0.55, 0.24], facecolor="#0e0e10")
        ax.plot(days[:d + 1], rec["ol_m"][:d + 1], color="#9e9ac8", lw=0.7, alpha=0.6)
        ax.plot(days[:d + 1], rec["da_m"][:d + 1], color="#4fc3f7", lw=0.7, alpha=0.6)
        ax.plot(days[:d + 1], rec["truth"][:d + 1, 12, 12], color="#ffffff", lw=2.5)
        ax.plot([], [], color="#9e9ac8", label="open-loop members")
        ax.plot([], [], color="#4fc3f7", label="filter members")
        ax.plot([], [], color="#ffffff", lw=2.5, label="truth")
        ax.set_xlim(1, n); ax.set_ylim(hi, lo)
        ax.set_xlabel("day"); ax.set_ylabel("depth to water, m")
        ax.set_title("at the red-circle cell (no sensor)", fontsize=13, color="#ffffff", loc="left")
        ax.legend(loc="lower right", frameon=False, fontsize=11, ncol=3)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        ax = fig.add_axes([0.68, 0.1, 0.29, 0.24], facecolor="#0e0e10")
        ax.plot(days[:d + 1], rec["rmse_ol"][:d + 1], color="#9e9ac8", lw=2, label="open loop")
        ax.plot(days[:d + 1], rec["rmse_da"][:d + 1], color="#4fc3f7", lw=2, label="filter")
        ax.set_xlim(1, n); ax.set_ylim(0, max(rec["rmse_ol"].max(), rec["rmse_da"].max()) * 1.1)
        ax.set_xlabel("day"); ax.set_ylabel("RMSE, m")
        ax.set_title("water-table error, cells with no sensor", fontsize=13, color="#ffffff", loc="left")
        ax.legend(frameon=False, fontsize=11)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        fig.text(0.97, 0.004, "synthetic test (tests/test_soil_state_enkf.py), not field data · made with AI assistance (Claude Code)",
                 fontsize=8, color="#8a8a8a", ha="right", va="bottom")
        fig.savefig(fr / f"d{d:03d}.png", facecolor=fig.get_facecolor())
        plt.close(fig)
    cmd = ["pixi", "exec", "ffmpeg", "-y", "-framerate", "6", "-i", str((fr / "d%03d.png").resolve()),
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", str((OUT / "da_movie.mp4").resolve())]
    subprocess.run(cmd, check=True, cwd="/tmp", capture_output=True)


def main():
    rec = run()
    h = len(rec["truth"]) // 2
    print(f"second-half mean RMSE of water-table depth on cells without a sensor: open loop "
          f"{rec['rmse_ol'][h:].mean():.3f} m, filter {rec['rmse_da'][h:].mean():.3f} m")
    render(rec)
    print("wrote", OUT / "da_movie.mp4")


if __name__ == "__main__":
    main()
