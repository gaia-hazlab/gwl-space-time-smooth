"""Tests for scripts/score_wt_ablation.py: the well metrics, the block bootstrap, the paired
differences and the gauge metrics. Written by the debugging review of 2026-12-07 (16 of 16 mutants
of the scorer killed). Produced with AI assistance (Claude Code)."""
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
_PATH = str(ROOT / "scripts" / "score_wt_ablation.py")
_spec = importlib.util.spec_from_file_location("score_wt_ablation", _PATH)
sw = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sw)


def test_crps_matches_the_cdf_integral_and_reduces_to_abs_error():
    rng = np.random.default_rng(0)
    x, y = rng.normal(3.0, 1.0, 16), 4.2
    t = np.linspace(-5, 12, 340001)
    F = np.searchsorted(np.sort(x), t, side="right") / len(x)
    want = np.sum((F - (t >= y)) ** 2) * (t[1] - t[0])
    assert sw.crps_ensemble(x, y) == pytest.approx(want, abs=1e-4)
    assert sw.crps_ensemble(np.full(16, 2.0), 5.0) == pytest.approx(3.0)      # no spread: |error|


def _run_dir(tmp, name, depth, wells, spread=0.5, n=16, seed=0, bad=None, assim=None):
    """A run directory holding member depths = depth[well] + spread * N(0,1)."""
    d = tmp / name
    d.mkdir()
    rng = np.random.default_rng(seed)
    rows = []
    for pas in ("da", "ol"):
        for win, off in (("year2025", 0.0), ("augsep2025", 0.25)):
            for s, dep in zip(wells.site_no, depth):
                x = dep + off + spread * rng.standard_normal(n)
                if bad == s:
                    x[3] = np.nan
                rows.append(pd.DataFrame(dict(site_no=s, member=np.arange(n), window=win, run=pas,
                                              wt_depth_mean=x)))
    pd.concat(rows).to_parquet(d / "well_scores_members.parquet")
    if assim:
        pd.DataFrame(dict(site=[f"well:{assim}", "sm:1:WA:SNTL"], kind=["well", "insitu"],
                          role=["assimilated", "assimilated"])).to_csv(d / "sites.csv", index=False)
    return d


def _wells(n_per_block=(40, 30, 20, 6, 1), seed=1):
    rng = np.random.default_rng(seed)
    blocks = np.repeat(np.arange(len(n_per_block)), n_per_block)
    return pd.DataFrame(dict(site_no=[f"w{i:03d}" for i in range(len(blocks))], block=blocks,
                             median_dtw_m=rng.uniform(1, 15, len(blocks))))


def test_well_table_sign_spread_and_exclusions(tmp_path):
    w = _wells()
    d = _run_dir(tmp_path, "a", w.median_dtw_m.to_numpy() + 2.0, w, bad="w005")
    t = sw.well_table(d, w)
    assert "w005" not in set(t.site_no) and len(t) == len(w) - 1         # a member is NaN: not scored
    m = sw.well_metrics(t)
    assert m["bias"] == pytest.approx(2.0, abs=0.05)                      # model deeper -> bias > 0
    assert m["spread_rms"] == pytest.approx(0.5, abs=0.03)                # ddof = 1 member SD
    assert m["spread_skill"] == pytest.approx(m["rmse"] / m["spread_rms"])
    raw = pd.read_parquet(d / "well_scores_members.parquet")
    x = raw[(raw.site_no == "w010") & (raw.window == "year2025") & (raw.run == "da")].wt_depth_mean
    row = t.set_index("site_no").loc["w010"]
    assert row.err == pytest.approx(x.mean() - w.set_index("site_no").median_dtw_m["w010"])
    assert row.spread == pytest.approx(x.std(ddof=1))


def test_boot_ci_resamples_whole_groups_with_replacement():
    groups = np.repeat([0, 1, 2, 3], [5, 5, 5, 5])
    vals = np.repeat([0.0, 1.0, 2.0, 3.0], 5)
    seen = []

    def stat(idx):
        seen.append(np.sort(idx))
        return vals[idx].mean()

    lo, hi = sw.boot_ci(stat, groups, np.random.default_rng(0), n=400)
    assert all(len(i) == 20 for i in seen)                                # equal blocks: same n
    assert all(np.all(np.bincount(i, minlength=20).reshape(4, 5).std(axis=1) == 0) for i in seen), \
        "rows of a block must enter together"
    assert any(np.bincount(i, minlength=20).max() > 1 for i in seen), "with replacement"
    assert lo < 1.5 < hi and hi - lo > 0.5                                # not degenerate
    # one group only: the interval collapses (nothing to resample)
    lo1, hi1 = sw.boot_ci(lambda i: vals[i].mean(), np.zeros(20, int), np.random.default_rng(0), n=50)
    assert lo1 == hi1


def test_paired_wells_pairs_on_the_same_draws(tmp_path):
    """alt = ref error + 1 m at every well. The paired bias difference is exactly +1 in every draw,
    so its interval has zero width; unpaired draws would give a wide one."""
    w = _wells()
    rng = np.random.default_rng(3)
    e = rng.normal(0, 3, len(w))
    ref = pd.DataFrame(dict(site_no=w.site_no, block=w.block, obs=w.median_dtw_m, err=e, crps=np.abs(e)))
    alt = ref.assign(err=e + 1.0, crps=np.abs(e) + 0.5)
    p, j = sw.paired_wells(ref, alt, np.random.default_rng(0))
    assert p["d_bias"] == pytest.approx(1.0) and np.ptp(p["d_bias_ci_block"]) < 1e-12
    assert p["d_crps"] == pytest.approx(0.5) and np.ptp(p["d_crps_ci_block"]) < 1e-12
    assert p["d_rmse"] == pytest.approx(np.sqrt(np.mean((e + 1) ** 2)) - np.sqrt(np.mean(e ** 2)))
    assert p["d_rmse_ci_block"][0] <= p["d_rmse"] <= p["d_rmse_ci_block"][1]
    assert p["wells_abs_err_smaller"] == int((np.abs(e + 1) < np.abs(e)).sum())
    assert p["n_wells"] == len(w)
    # sign convention: alt minus ref
    q, _ = sw.paired_wells(alt, ref, np.random.default_rng(0))
    assert q["d_bias"] == pytest.approx(-1.0)


def _scores(k_model, bfi_filter, bfi_model=0.6, n=4):
    return pd.DataFrame(dict(site_no=[f"12{i:06d}" for i in range(n)], name=[f"g{i}" for i in range(n)],
                             k_rec_obs=0.95, k_rec_model=k_model, BFI_obs=0.6, BFI_model=bfi_model,
                             BFI_model_filter=bfi_filter, Aug_Sep_Q_obs=1.0, Aug_Sep_Q_model=2.0,
                             Dec_Q_obs=10.0, Dec_Q_model=5.0, Q_obs_mm_yr=1000.0, Q_model_mm_yr=1000.0,
                             KGE_daily=0.3, r_daily=0.8, r_log_daily=0.7))


def test_gauge_metrics_and_paired_difference(tmp_path):
    for name, s in (("ref", _scores(0.99, 0.8, bfi_model=0.6)), ("alt", _scores(0.96, 0.7, bfi_model=0.1))):
        (tmp_path / name / "gauge_budget").mkdir(parents=True)
        s.to_csv(tmp_path / name / "gauge_budget" / "scores.csv", index=False)
    ref, alt = sw.gauge_table(tmp_path / "ref"), sw.gauge_table(tmp_path / "alt")
    assert ref.site_no.iloc[0] == "12000000"                               # ids stay strings
    assert ref.BFI_abs_err.iloc[0] == pytest.approx(0.2)                   # the filtered BFI, not BFI_model
    assert ref.augsep_abs_log_ratio.iloc[0] == pytest.approx(np.log(2.0))
    assert ref.dec_abs_log_ratio.iloc[0] == pytest.approx(np.log(2.0))
    p = sw.paired_gauges(ref, alt, np.random.default_rng(0))
    assert p["n_gauges"] == 4
    assert p["k_rec_abs_err"]["mean_diff"] == pytest.approx(-0.03) and p["k_rec_abs_err"]["improved"] == 4
    assert p["BFI_abs_err"]["mean_diff"] == pytest.approx(-0.1)
    assert p["neg_KGE_daily"]["improved"] == 0


def test_paired_gauges_leaves_out_a_gauge_without_a_value(tmp_path):
    for name, s in (("ref", _scores(0.99, 0.8, bfi_model=0.6)), ("alt", _scores(0.96, 0.7, bfi_model=0.1))):
        (tmp_path / name / "gauge_budget").mkdir(parents=True)
        s.to_csv(tmp_path / name / "gauge_budget" / "scores.csv", index=False)
    ref, alt = sw.gauge_table(tmp_path / "ref"), sw.gauge_table(tmp_path / "alt")
    alt.loc[0, "k_rec_abs_err"] = np.nan                    # no recession constant at one gauge
    alt.loc[1, "augsep_abs_log_ratio"] = np.inf             # zero model flow at another
    p = sw.paired_gauges(ref, alt, np.random.default_rng(0))
    assert p["k_rec_abs_err"]["n"] == 3 and p["augsep_abs_log_ratio"]["n"] == 3
    assert np.isfinite(p["k_rec_abs_err"]["mean_diff"]) and all(np.isfinite(p["k_rec_abs_err"]["ci"]))
    assert p["k_rec_abs_err"]["per_gauge"][ref.site_no.iloc[0]] is None
    json.dumps(p, allow_nan=False)                         # valid JSON, no NaN or inf


def _main(monkeypatch, tmp_path, runs, wells, extra=()):
    w = tmp_path / "wells.parquet"
    wells.to_parquet(w)
    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["x", "--runs", *[f"{k}={v}" for k, v in runs.items()],
                                      "--wells", str(w), "--out", str(out), *extra])
    sw.N_BOOT = 200
    sw.boot_ci.__defaults__ = (200,)
    sw.main()
    return json.loads((out / "ablation.json").read_text()), (out / "ablation_table.md").read_text()


def test_main_without_gauges_and_with_an_assimilated_well(monkeypatch, tmp_path):
    w = _wells()
    obs = w.median_dtw_m.to_numpy()
    a = _run_dir(tmp_path, "a", obs - 3.0, w, assim="w002")
    b = _run_dir(tmp_path, "b", obs - 1.0, w, seed=5)
    (b / "gauge_budget").mkdir()                                           # scorer still running: no scores.csv
    res, table = _main(monkeypatch, tmp_path, dict(a=a, b=b), w)
    assert res["wells_dropped_as_filter_training_wells"] == ["w002"]
    assert res["wells"]["a_da"]["n_wells"] == len(w) - 1 == res["paired_wells"]["b"]["n_wells"]
    assert res["paired_gauges"] == {} and "n/a" in table
    assert res["wells"]["a_da"]["bias"] == pytest.approx(-3.0, abs=0.1)    # model shallower -> bias < 0
    assert res["paired_wells"]["b"]["d_rmse"] < -1.5                       # b is better: negative
    lo, hi = res["paired_wells"]["b"]["d_rmse_ci_block"]
    assert lo <= res["paired_wells"]["b"]["d_rmse"] <= hi < 0
    assert res["dry_season_drop_m"]["a"]["median"] == pytest.approx(0.25, abs=0.2)
    header, sep = table.splitlines()[:2]
    assert header.count("|") == sep.count("|")                             # the markdown table is well formed


def test_jackknife_ci_of_a_mean_is_the_t_interval():
    from scipy import stats
    x = np.array([1.0, 2.0, 4.0, 7.0, 11.0])
    groups = np.arange(5)
    ci = sw.jackknife_ci(lambda i: x[i].mean(), groups)
    half = stats.t.ppf(0.975, 4) * x.std(ddof=1) / np.sqrt(5)
    np.testing.assert_allclose(ci[:2], [x.mean() - half, x.mean() + half], rtol=1e-12)
    # then the leave-one-group-out range
    np.testing.assert_allclose(ci[2:], [(x.sum() - x.max()) / 4, (x.sum() - x.min()) / 4], rtol=1e-12)
    # rows of one group leave together
    xx = np.repeat(x, 3)
    np.testing.assert_allclose(sw.jackknife_ci(lambda i: xx[i].mean(), np.repeat(groups, 3)), ci, rtol=1e-12)
    assert sw.jackknife_ci(lambda i: x[i].mean(), np.array([0, 0, 1, 1, 1])) is None
