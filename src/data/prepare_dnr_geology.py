"""Flatten the WA DNR 1:100,000 surface-geology geodatabase into one polygon layer for
``src.data.rasterize_geology``.

The 2026 DNR release (``ger_portal_surface_geology_100k.zip``, GeMS-style schema) has no
``LITHOLOGY`` field. Unit polygons live in ``SURFACE_100K_MAP_UNIT`` (unit code in
``MAP_UNIT_100K``); age, name and GeMS geomaterial live in the non-spatial description table
``SURFACE_100K_DMU``, joined on ``MAP_UNIT_100K_QUAD_UNIT`` == ``DMU_FEATURE_QUAD_UNIT``.
``rasterize_geology`` reads the first layer of whatever file it gets, so this script writes a
single-layer GeoPackage holding the polygons plus the joined DMU columns, clipped to the domain
bounding box (with a small buffer) and reprojected to EPSG:5070.

Known issue in the source, kept visible rather than fixed: ``MAP_UNIT_100K_SYMBOL`` (the
generalized legend text) is wrong for some units, e.g. 457 of 478 ``Qgo`` (Vashon recessional
outwash) polygons in the domain carry "Mesozoic metavolcanic rocks". The crosswalk therefore
keys on the unit code, not on that text.

    pixi run python -m src.data.prepare_dnr_geology \
        --gdb data/raw/geology/extracted/WGS_100K_SURFACE_GEOLOGY.gdb \
        --output data/raw/geology/wa_dnr_geol.gpkg
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

POLY_LAYER = "SURFACE_100K_MAP_UNIT"
DMU_LAYER = "SURFACE_100K_DMU"
DMU_COLS = ["DMU_100K_NAME", "DMU_100K_AGE", "DMU_100K_GEOMATERIAL", "DMU_100K_GEOMATERIAL_CONF"]


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--gdb", type=Path, required=True)
    p.add_argument("--output", type=Path, default=Path("data/raw/geology/wa_dnr_geol.gpkg"))
    p.add_argument("--buffer-m", type=float, default=2000.0,
                   help="Buffer (m, EPSG:5070) around the domain bbox kept in the clip.")
    args = p.parse_args()

    import geopandas as gpd
    import pyogrio
    from shapely.geometry import box

    from src.config.domain import DOMAIN

    x0, y0, x1, y1 = DOMAIN.bounds()
    clip = box(x0, y0, x1, y1).buffer(args.buffer_m, join_style=2)

    # The OpenFileGDB bbox filter returned 0 features on this file (2026-12-03), so read
    # everything (54k polygons) and filter in memory.
    mu = gpd.read_file(args.gdb, layer=POLY_LAYER)
    n_all = len(mu)
    if mu.crs is None:
        raise ValueError(f"{POLY_LAYER} has no CRS")
    mu = mu.to_crs(5070)
    mu = mu[mu.intersects(clip)].copy()
    mu = gpd.clip(mu, clip)
    logger.info("%s: %d polygons statewide, %d in the buffered domain", POLY_LAYER, n_all, len(mu))

    dmu = pyogrio.read_dataframe(args.gdb, layer=DMU_LAYER, read_geometry=False)
    dup = dmu["DMU_FEATURE_QUAD_UNIT"].duplicated(keep="first")
    if dup.any():
        logger.warning("DMU has %d duplicate join keys; keeping the first: %s", int(dup.sum()),
                       sorted(dmu.loc[dup, "DMU_FEATURE_QUAD_UNIT"].unique()))
    dmu = dmu.loc[~dup, ["DMU_FEATURE_QUAD_UNIT", *DMU_COLS]]
    out = mu.merge(dmu, left_on="MAP_UNIT_100K_QUAD_UNIT", right_on="DMU_FEATURE_QUAD_UNIT", how="left")
    if len(out) != len(mu):
        raise RuntimeError("DMU join changed the polygon count")
    miss = out["DMU_FEATURE_QUAD_UNIT"].isna()
    if miss.any():
        logger.warning("%d polygons have no DMU row: %s", int(miss.sum()),
                       sorted(out.loc[miss, "MAP_UNIT_100K_QUAD_UNIT"].unique()))
    if out["MAP_UNIT_100K"].isna().any():
        raise ValueError("polygons with empty MAP_UNIT_100K in the domain")

    out = out.drop(columns=["DMU_FEATURE_QUAD_UNIT"])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    out.to_file(args.output, driver="GPKG", layer="map_units_domain")
    logger.info("wrote %s (%d polygons, %d distinct MAP_UNIT_100K)", args.output, len(out),
                out["MAP_UNIT_100K"].nunique())


if __name__ == "__main__":
    main()
