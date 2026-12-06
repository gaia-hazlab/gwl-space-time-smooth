"""Does storm-minimum FS rank the WA DNR storm reports better than slope alone?

Paired cluster bootstrap of AUC(storm-minimum FS) - AUC(slope): each resample draws whole
clusters of reports (single linkage at 1 km, so reports from one hillside move together) and
scores both fields on the same draw. Prints the difference, its 95% interval and the share of
resamples with no gain, for each run tag under data/processed/storm_fs/.

    PYTHONPATH=. python scripts/paired_auc_storm.py ne_1d_rock1e-07 ne_lat100_rock1e-07

Produced with AI assistance (Claude Code)."""
import os
import sys
from pathlib import Path

import numpy as np
import xarray as xr
from scipy.cluster.hierarchy import fcluster, linkage

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
os.chdir(ROOT)                    # data paths here and in score_storm_inventory are repo-relative
from score_storm_inventory import STORM, auc, storm_reports  # noqa: E402

if len(sys.argv) < 2:
    sys.exit("usage: python scripts/paired_auc_storm.py TAG [TAG ...]  "
             "(run tags under data/processed/storm_fs/)")
rep = storm_reports()
rng = np.random.default_rng(0)
for tag in sys.argv[1:]:
    ds = xr.open_zarr(ROOT / "data" / "processed" / "storm_fs" / tag / "hourly.zarr")
    x, y = ds.x.values, ds.y.values
    x0, y1 = x.min() - 45, y.max() + 45
    ix = np.floor((x - x0) / 90).astype(int); iy = np.floor((y1 - y) / 90).astype(int)
    shape = (iy.max() + 1, ix.max() + 1)
    ins = (rep.x >= x0) & (rep.x < x0 + 90 * shape[1]) & (rep.y <= y1) & (rep.y > y1 - 90 * shape[0])
    r = rep[ins]
    rx = np.floor((r.x.values - x0) / 90).astype(int); ry = np.floor((y1 - r.y.values) / 90).astype(int)
    out = {}
    for name, v in (("fs", ds.fs_min.sel(time=STORM).min("time").values), ("slope", -ds.slope.values)):
        v = np.where(np.isfinite(v), v, np.nan)
        img = np.full(shape, np.nan); img[iy, ix] = v
        out[name] = (img[ry, rx], v[np.isfinite(v)])
    ok = np.isfinite(out["fs"][0]) & np.isfinite(out["slope"][0])
    pf, ps = out["fs"][0][ok], out["slope"][0][ok]
    if ok.sum() < 2:
        print(f"{tag}: {int(ok.sum())} report(s) in finite cells; need at least 2, skipped")
        continue
    d0 = auc(pf, out["fs"][1]) - auc(ps, out["slope"][1])
    xy = np.c_[r.x.values, r.y.values][ok]
    lab = fcluster(linkage(xy, "single"), 1000, "distance")      # 1 km clusters
    groups = [np.flatnonzero(lab == g) for g in np.unique(lab)]
    n = ok.sum(); ds_ = []
    for _ in range(5000):
        k = np.concatenate([groups[j] for j in rng.integers(0, len(groups), len(groups))])
        ds_.append(auc(pf[k], out["fs"][1]) - auc(ps[k], out["slope"][1]))
    ds_ = np.array(ds_)
    print(f"{tag}: n={n} clusters={len(groups)} dAUC={d0:+.3f} 95% [{np.quantile(ds_,0.025):+.3f}, {np.quantile(ds_,0.975):+.3f}]  P(d<=0)={np.mean(ds_<=0):.3f}")
