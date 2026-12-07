"""Split the corridor water-table wells into map-building and scoring sets, by 10 km block.

The well-based baseline map (``data/processed/baseline_wt_corridor_90m.zarr``) was built from every
shallow corridor well that ``scripts/well_baseline_corridor.py`` writes (1,916 of 1,917). Those are
also the only wells that can score the filter's water table inside the corridor, so a run started
from that map and scored on those wells is scored on its own training data. This script draws a
held-out set that the map never sees:

  * wells are grouped in 10 km x 10 km EPSG:5070 blocks, the blocks ``src.models.baseline_wt_domain``
    uses for its block cross-validation, because neighbouring wells share terrain and soil
    covariates and a random split leaks through them;
  * each block is held out with probability ``--holdout`` (default 0.3, the filter's site holdout)
    from ``numpy.random.default_rng(--seed)`` (default 0) over the sorted block ids.

Outputs, in ``--out``:
  ``wells_train.parquet``    the map-building wells, in the schema ``baseline_wt_domain --wells`` reads
  ``wells_heldout.parquet``  the scoring wells, with EPSG:5070 x, y
  ``split.json``             counts, the rule and the seed

    python scripts/wt_well_holdout.py --out /data/.../wells_split
    python -m src.models.baseline_wt_domain --wells <out>/wells_train.parquet --out <out>/baseline_train.zarr
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from pyproj import Transformer

ROOT = Path(__file__).resolve().parents[1]
BLOCK_M = 10_000.0


def block_ids(x, y, block_m=BLOCK_M):
    """The block id ``src.models.baseline_wt_domain`` uses: floor(x/10 km)*1000 + floor(y/10 km)."""
    return (np.floor(np.asarray(x) / block_m) * 1000 + np.floor(np.asarray(y) / block_m)).astype(int)


def split_blocks(blocks, frac, seed):
    """Boolean mask, True where the well's block is held out. Deterministic in (blocks, frac, seed)."""
    ub = np.unique(blocks)                                   # sorted
    held = np.random.default_rng(seed).random(len(ub)) < frac
    return np.isin(blocks, ub[held])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--wells", default="data/processed/well_baseline_corridor/sites_shallow_for_baseline.parquet")
    ap.add_argument("--holdout", type=float, default=0.3)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    w = pd.read_parquet(ROOT / a.wells if not Path(a.wells).is_absolute() else a.wells)
    x, y = Transformer.from_crs("EPSG:4326", "EPSG:5070", always_xy=True).transform(
        w.lon.to_numpy(), w.lat.to_numpy())
    w = w.assign(x=x, y=y, block=block_ids(x, y))
    hold = split_blocks(w.block.to_numpy(), a.holdout, a.seed)
    w[~hold].to_parquet(out / "wells_train.parquet", index=False)
    w[hold].to_parquet(out / "wells_heldout.parquet", index=False)
    info = dict(wells=int(len(w)), train=int((~hold).sum()), heldout=int(hold.sum()),
                blocks=int(w.block.nunique()), blocks_heldout=int(w.block[hold].nunique()),
                block_m=BLOCK_M, holdout_fraction_of_blocks=a.holdout, seed=a.seed,
                source=str(a.wells),
                rule="10 km EPSG:5070 blocks; a block is held out where "
                     "default_rng(seed).random(n_blocks) < holdout over the sorted block ids",
                note="Produced with AI assistance (Claude Code).")
    (out / "split.json").write_text(json.dumps(info, indent=2))
    print(json.dumps(info, indent=1))


if __name__ == "__main__":
    main()
