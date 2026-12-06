"""Export the soil-state analysis on chosen days as LandLab-ready rasters for a debris-flow run.

Reads a filter run's ``state_daily.zarr`` (ensemble mean and spread of root-zone theta and
water-table depth) and writes, for every requested day, through ``src.io.landlab_export``:

  * ``soil_moisture__saturation_fraction__<day>``: root-zone theta / theta_sat (SOLUS), with a
    ``_std`` sidecar from the ensemble spread of theta divided by theta_sat;
  * ``water_table__depth__<day>``: ONLY on cells mapped as unconsolidated deposits (lithology class 0),
    NaN elsewhere, with the ensemble spread as ``_std``.

Why the water table is masked: the panel review of 2026-12-03 found that outside unconsolidated
deposits the model's water table is a precipitation integrator around a terrain-based guess (5 m
mean), with one specific yield (0.30) that exceeds the porosity of the rock classes. Even on class 0
it is not validated: no corridor well has 2025 data. The manifest repeats this.

What these fields are NOT: the saturation of a 1 m root-zone bucket at daily steps. It is not pore
pressure at a failure plane, not the perched saturation on till or bedrock that triggers shallow
failures, and not resolved within a storm day. Convert depth to pore pressure only under a stated
assumption (``src/models/hydro_state.py``).

    pixi run python scripts/export_flood_state.py --run data/processed/soil_state_enkf/cal2025_nosmap \\
        --days 2025-12-08 2025-12-09 2025-12-10 2025-12-11
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

import numpy as np
import xarray as xr

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from src.io.landlab_export import DynamicField, export_dynamic_bundle  # noqa: E402
from run_near_surface_mechanics import static_inputs  # noqa: E402

log = logging.getLogger("export_flood_state")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True, help="filter run directory holding state_daily.zarr")
    ap.add_argument("--days", nargs="+", required=True)
    ap.add_argument("--manifest", default="data/processed/soil_state_inputs.json")
    ap.add_argument("--out", default=None, help="default <run>/landlab_export")
    ap.add_argument("--no-cog", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    run = Path(a.run)
    out = Path(a.out) if a.out else run / "landlab_export"

    st = xr.open_zarr(run / "state_daily.zarr", consolidated=False)
    xs, ys = st["x"].values, st["y"].values
    lit, soil, _, _, meta = static_inputs(a.manifest, xs, ys)
    tsat = xr.DataArray(soil["theta_sat"], dims=("y", "x"), coords={"y": ys, "x": xs})
    unconsolidated = xr.DataArray(lit == 0, dims=("y", "x"), coords={"y": ys, "x": xs})

    fields = []
    for d in a.days:
        s = st.sel(time=np.datetime64(d)).load()
        sat = (s["theta_mean"] / tsat).clip(0.0, 1.0).rio.write_crs("EPSG:5070")
        sat_sd = (s["theta_sd"] / tsat).rio.write_crs("EPSG:5070")
        fields.append(DynamicField("saturation_fraction", sat, epoch=d, sigma=sat_sd,
                                   extra={"definition": "1 m root-zone theta / SOLUS theta_sat, "
                                                        "ensemble mean; std = ensemble spread"}))
        wt = s["wt_depth_mean"].where(unconsolidated).rio.write_crs("EPSG:5070")
        wt_sd = s["wt_depth_sd"].where(unconsolidated).rio.write_crs("EPSG:5070")
        fields.append(DynamicField("water_table__depth", wt, epoch=d, sigma=wt_sd,
                                   extra={"mask": "lithology class 0 (unconsolidated) only",
                                          "status": "not validated: no corridor well with 2025 "
                                                    "data; terrain-based starting depth"}))
    man = export_dynamic_bundle(fields, out, write_cog=not a.no_cog)
    man["source_run"] = str(run)
    man["static_inputs"] = meta
    summary = json.loads((run / "summary.json").read_text()) if (run / "summary.json").exists() else {}
    man["source_window"] = summary.get("window")
    man["caveats"] = [
        "Saturation of a 1 m root-zone bucket at daily steps; not pore pressure at a failure plane "
        "and not perched saturation on till or bedrock.",
        "Water table exported on unconsolidated deposits only; elsewhere it is not a result "
        "(panel review 2026-12-03). Not validated anywhere in the corridor.",
        "Daily state at the end of the PRISM day (12Z); storm-hour peaks are not resolved.",
        "Produced with AI assistance (Claude Code).",
    ]
    (out / "landlab_export_manifest.json").write_text(json.dumps(man, indent=2, default=str))
    log.info("wrote %d fields to %s", len(man["fields"]), out)


if __name__ == "__main__":
    main()
