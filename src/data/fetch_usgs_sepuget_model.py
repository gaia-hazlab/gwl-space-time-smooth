"""Fetch the USGS southeast Puget Sound groundwater model archive and report its footprint
against the Rainier-Tacoma test corridor (issue #295).

Model: Long, Wright, Fuhrig and Bright (2024), USGS SIR 2024-5026 chapters D-E,
doi:10.3133/sir20245026v2. MODFLOW-NWT, 416 rows x 433 columns of 500 ft cells, 13 layers.
Archive: Wright, Long and Fuhrig, doi:10.5066/P9LU1PMQ (ScienceBase item
``62d823d6d34e83b67d134f25``).

Two steps, each a subcommand:

    pixi run python -m src.data.fetch_usgs_sepuget_model fetch
    pixi run python -m src.data.fetch_usgs_sepuget_model footprint

``fetch`` downloads the files listed in ``ARCHIVE_FILES`` and checks each against the MD5 that
ScienceBase publishes. ``output.zip`` (10,590,945,451 bytes, the archived NWT heads and listing
files for every simulation) is not in the list: ScienceBase serves it only through a
request-download page, and it is over the 5 GB limit set for this task.

``footprint`` reads the grid corners from ``modelgeoref.txt`` and the active-area polygon from
``georef.zip``, reprojects both from NAD83 Washington State Plane South (US survey feet,
EPSG:2286) to EPSG:5070, and writes the outline (GeoJSON), the overlap numbers (JSON) and a
PNG overlay.

Downloaded files are untrusted data. Nothing in the archive is executed; the model input files
are read with FloPy in ``scripts/convert_sepuget_to_mf6.py``.

Written with AI assistance (Claude, acting as the gaia Scientific Coder agent).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import zipfile
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

ITEM_ID = "62d823d6d34e83b67d134f25"
ITEM_URL = f"https://www.sciencebase.gov/catalog/item/{ITEM_ID}"
FILE_URL = f"https://www.sciencebase.gov/catalog/file/get/{ITEM_ID}?f=__disk__"

# name -> (bytes, md5 published by ScienceBase, path token of the download URL)
ARCHIVE_FILES: dict[str, tuple[int, str, str]] = {
    "readme.txt": (47_959, "86c5f851dd4470f7edca369da76280c4",
                   "9f%2F59%2F6d%2F9f596d00e419ed87d41a605cf15be08994a844fb"),
    "modelgeoref.txt": (1_026, "b5aee7acdcfff39def11087a4490a170",
                        "9b%2Fa4%2F5f%2F9ba45fa4fbbe0b774772b3c55ffde71590570064"),
    "sir2024-5026-D-E_usgsdatarelease.xml": (14_672, "3933a07ce92e36de7ac99ec4b0880345",
                                             "f2%2Fc4%2F1e%2Ff2c41e7d4f38f7364a1c1d3fd5aac7026712ba77"),
    "georef.zip": (169_869, "dca10ee0237220b0c2f7379381105e27",
                   "c1%2Fef%2F59%2Fc1ef59454b134fe0d81183d48a19e8a86176474b"),
    "model.zip": (652_162_670, "c4d12b8cead800d87b8afa0e8a3a8b3f",
                  "5a%2F38%2F01%2F5a3801c9db009ae5d9b3bf7f5ca2b07dcd480803"),
    "ancillary.zip": (159_799_382, "f0e5080ed39f531baa6923014db0835d",
                      "ac%2F3b%2F5a%2Fac3b5adcf9526d188c61db49ef8b895ffe30f43a"),
}

RAW_DIR = Path("data/raw/usgs_sepuget_model")
MODEL_CRS = "EPSG:2286"   # NAD83 / Washington South (ftUS); matches georef/sir2024_5026_v2.prj
TARGET_CRS = "EPSG:5070"
FT_US = 1200.0 / 3937.0   # metres per US survey foot
NROW, NCOL, CELL_FT = 416, 433, 500.0

# Rainier summit to Tacoma, EPSG:5070 metres (xmin, ymin, xmax, ymax)
CORRIDOR_BBOX = (-2_000_000.0, 2_900_000.0, -1_925_000.0, 2_985_000.0)

# (lon, lat), NAD83/WGS84. Gauge positions are the NWIS site-service values (2026-12-03);
# town and summit positions are approximate centre points.
PLACES: dict[str, tuple[float, float]] = {
    "Tacoma": (-122.4443, 47.2529),
    "Orting": (-122.2043, 47.0979),
    "Enumclaw": (-121.9915, 47.2043),
    "Newaukum Cr gauge 12108500": (-122.059559, 47.2756564),
    "Paradise": (-121.7354, 46.7860),
    "Rainier summit": (-121.7603, 46.8523),
}


def md5sum(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


def fetch(raw_dir: Path = RAW_DIR, names: list[str] | None = None) -> None:
    """Download the archive files into ``raw_dir`` and verify size and MD5. Existing files that
    already verify are kept."""
    import requests

    raw_dir.mkdir(parents=True, exist_ok=True)
    for name in names or list(ARCHIVE_FILES):
        size, md5, token = ARCHIVE_FILES[name]
        dest = raw_dir / name
        if dest.exists() and dest.stat().st_size == size and md5sum(dest) == md5:
            logger.info("%s already present, MD5 ok", name)
            continue
        logger.info("downloading %s (%.1f MB)", name, size / 1e6)
        with requests.get(FILE_URL + token, stream=True, timeout=120) as r:
            r.raise_for_status()
            with open(dest, "wb") as f:
                for block in r.iter_content(1 << 20):
                    f.write(block)
        got = md5sum(dest)
        if dest.stat().st_size != size or got != md5:
            raise RuntimeError(f"{name}: got {dest.stat().st_size} bytes, md5 {got}; "
                               f"expected {size} bytes, md5 {md5}")
        logger.info("%s MD5 ok", name)


def safe_extract(zip_path: Path, dest: Path, members: list[str] | None = None) -> None:
    """Extract ``members`` (default all) of a zip into ``dest``, refusing any entry whose path
    would land outside ``dest``."""
    dest = dest.resolve()
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            if members is not None and info.filename not in members:
                continue
            target = (dest / info.filename).resolve()
            if not target.is_relative_to(dest):
                raise RuntimeError(f"{zip_path}: unsafe member path {info.filename!r}")
            z.extract(info, dest)


def parse_georef_corners(text: str) -> dict[str, tuple[float, float]]:
    """Corner coordinates (feet) from the archive's ``modelgeoref.txt``."""
    corners = {}
    for m in re.finditer(r"^(upper_left|upper_right|lower_right|lower_left)\s+([-\d.]+)\s*ft\s+([-\d.]+)\s*ft",
                         text, flags=re.M):
        corners[m.group(1)] = (float(m.group(2)), float(m.group(3)))
    if len(corners) != 4:
        raise ValueError(f"expected 4 grid corners, found {sorted(corners)}")
    return corners


def check_grid_corners(corners: dict[str, tuple[float, float]], tol_ft: float = 0.01) -> None:
    """The corners must describe an unrotated NROW x NCOL grid of CELL_FT cells."""
    (x0, y1), (x1, _), (_, y0) = corners["upper_left"], corners["upper_right"], corners["lower_left"]
    if abs((x1 - x0) - NCOL * CELL_FT) > tol_ft or abs((y1 - y0) - NROW * CELL_FT) > tol_ft:
        raise ValueError(f"corners span {x1 - x0:.2f} x {y1 - y0:.2f} ft, "
                         f"expected {NCOL * CELL_FT:.0f} x {NROW * CELL_FT:.0f} ft")
    for a, b, k in (("upper_left", "lower_left", 0), ("upper_right", "lower_right", 0),
                    ("upper_left", "upper_right", 1), ("lower_left", "lower_right", 1)):
        if abs(corners[a][k] - corners[b][k]) > tol_ft:
            raise ValueError("grid is rotated; the footprint code assumes it is not")


def grid_outline(corners: dict[str, tuple[float, float]], densify: int = 50):
    """Grid rectangle as a shapely polygon in the model CRS, with ``densify`` points per side
    so the straight State Plane edges stay accurate after reprojection."""
    import numpy as np
    from shapely.geometry import Polygon

    ring = [corners[k] for k in ("upper_left", "upper_right", "lower_right", "lower_left", "upper_left")]
    pts = []
    for (xa, ya), (xb, yb) in zip(ring[:-1], ring[1:]):
        t = np.linspace(0.0, 1.0, densify, endpoint=False)
        pts += list(zip(xa + t * (xb - xa), ya + t * (yb - ya)))
    return Polygon(pts)


def overlap_report(grid_5070, active_5070, bbox=CORRIDOR_BBOX, places=PLACES) -> dict:
    """Corridor coverage fractions and place membership. Geometries are in EPSG:5070."""
    from pyproj import Transformer
    from shapely.geometry import Point, box

    corridor = box(*bbox)
    to5070 = Transformer.from_crs("EPSG:4269", TARGET_CRS, always_xy=True)
    rows = {}
    for name, (lon, lat) in places.items():
        x, y = to5070.transform(lon, lat)
        p = Point(x, y)
        rows[name] = {"x_5070": round(x, 1), "y_5070": round(y, 1),
                      "in_corridor": bool(corridor.contains(p)),
                      "in_grid_rectangle": bool(grid_5070.contains(p)),
                      "in_active_area": bool(active_5070.contains(p))}
    return {
        "corridor_bbox_5070": list(bbox),
        "corridor_area_km2": corridor.area / 1e6,
        "grid_rectangle_area_km2": grid_5070.area / 1e6,
        "active_area_km2": active_5070.area / 1e6,
        "corridor_fraction_in_grid_rectangle": corridor.intersection(grid_5070).area / corridor.area,
        "corridor_fraction_in_active_area": corridor.intersection(active_5070).area / corridor.area,
        "active_area_fraction_in_corridor": corridor.intersection(active_5070).area / active_5070.area,
        "note": "Areas are EPSG:5070 (Albers equal-area) planar areas.",
        "places": rows,
    }


def footprint(raw_dir: Path = RAW_DIR, out_dir: Path = Path("data/processed"),
              fig_dir: Path = Path("docs/figures")) -> dict:
    import geopandas as gpd

    corners = parse_georef_corners((raw_dir / "modelgeoref.txt").read_text(errors="replace"))
    check_grid_corners(corners)
    georef_dir = raw_dir / "georef"
    safe_extract(raw_dir / "georef.zip", georef_dir)
    shp = gpd.read_file(georef_dir / "sir2024_5026_v2.shp")
    if shp.crs is None or shp.crs.to_epsg(min_confidence=20) != 2286:
        raise RuntimeError(f"georef shapefile CRS is {shp.crs}, expected EPSG:2286")
    active = shp.loc[shp["Area"] == "Active"].dissolve()

    grid_5070 = gpd.GeoSeries([grid_outline(corners)], crs=MODEL_CRS).to_crs(TARGET_CRS).iloc[0]
    active_5070 = active.to_crs(TARGET_CRS).geometry.iloc[0]
    report = overlap_report(grid_5070, active_5070)

    out_dir.mkdir(parents=True, exist_ok=True)
    outline = gpd.GeoDataFrame(
        {"name": ["grid_rectangle", "active_area"],
         "source": ["modelgeoref.txt corners", "georef.zip sir2024_5026_v2.shp, Area == Active"]},
        geometry=[grid_5070, active_5070], crs=TARGET_CRS)
    geojson = out_dir / "usgs_sepuget_model_outline_5070.geojson"
    outline.to_file(geojson, driver="GeoJSON")
    (out_dir / "usgs_sepuget_model_footprint.json").write_text(json.dumps(report, indent=2) + "\n")
    fig_dir.mkdir(parents=True, exist_ok=True)
    _plot(grid_5070, active_5070, report, fig_dir / "usgs_sepuget_model_footprint.png")
    logger.info("corridor fraction inside active area: %.3f (grid rectangle: %.3f)",
                report["corridor_fraction_in_active_area"], report["corridor_fraction_in_grid_rectangle"])
    for name, row in report["places"].items():
        logger.info("  %-28s active=%s rectangle=%s", name, row["in_active_area"], row["in_grid_rectangle"])
    return report


def _plot(grid_5070, active_5070, report: dict, path: Path) -> None:
    import geopandas as gpd
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from shapely.geometry import box

    fig, ax = plt.subplots(figsize=(7.5, 7.5))
    gpd.GeoSeries([active_5070]).plot(ax=ax, facecolor="#9ecae1", edgecolor="#2171b5", linewidth=1.0)
    gpd.GeoSeries([grid_5070]).boundary.plot(ax=ax, color="#2171b5", linewidth=1.0, linestyle="--")
    gpd.GeoSeries([box(*report["corridor_bbox_5070"])]).boundary.plot(ax=ax, color="#d94801", linewidth=2.0)
    for name, row in report["places"].items():
        ax.plot(row["x_5070"], row["y_5070"], "o", color="black", markersize=4)
        ax.annotate(name, (row["x_5070"], row["y_5070"]), xytext=(5, 4), textcoords="offset points", fontsize=8)
    handles = [
        plt.Rectangle((0, 0), 1, 1, facecolor="#9ecae1", edgecolor="#2171b5", label="USGS model, active cells"),
        plt.Line2D([], [], color="#2171b5", linestyle="--", label="USGS model grid (416 x 433 cells of 500 ft)"),
        plt.Line2D([], [], color="#d94801", linewidth=2, label="Rainier-Tacoma test corridor"),
    ]
    ax.legend(handles=handles, loc="lower left", fontsize=8, frameon=True)
    ax.set_aspect("equal")
    ax.set_xlabel("EPSG:5070 x (m)")
    ax.set_ylabel("EPSG:5070 y (m)")
    ax.ticklabel_format(style="plain")
    ax.tick_params(labelsize=7)
    ax.set_title("USGS SE Puget Sound model (SIR 2024-5026) and the test corridor\n"
                 f"{100 * report['corridor_fraction_in_active_area']:.1f}% of the corridor box "
                 "lies inside the model's active area", fontsize=10)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="download and verify the archive files")
    f.add_argument("--raw-dir", type=Path, default=RAW_DIR)
    f.add_argument("--only", nargs="*", choices=list(ARCHIVE_FILES), help="subset of files")
    g = sub.add_parser("footprint", help="outline, corridor overlap and PNG")
    g.add_argument("--raw-dir", type=Path, default=RAW_DIR)
    g.add_argument("--out-dir", type=Path, default=Path("data/processed"))
    g.add_argument("--fig-dir", type=Path, default=Path("docs/figures"))
    args = p.parse_args()
    if args.cmd == "fetch":
        fetch(args.raw_dir, args.only)
    else:
        footprint(args.raw_dir, args.out_dir, args.fig_dir)


if __name__ == "__main__":
    main()
