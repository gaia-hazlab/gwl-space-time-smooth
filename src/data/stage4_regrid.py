"""Stage IV hourly precipitation on the 90 m grid, by area-weighted (conservative) remapping.

Stage IV (NCEP/EMC multi-sensor analysis) is on the HRAP polar stereographic grid, about 4.76 km
cells. ``ST4.YYYYMMDDHH.01h.grib`` holds the accumulation over the hour ENDING at HH UTC (the GRIB
header's reference time is HH-1, its valid time HH). Missing values are 9999.

Remapping. Each 90 m cell takes the area-weighted mean of the Stage IV cells it overlaps. The
overlap fractions are estimated by placing ``sub`` x ``sub`` points in every 90 m cell (default 5,
an 18 m spacing) and finding the Stage IV cell of each point; the 90 m cell's weight on a Stage IV
cell is the share of its points that fall in it. The result is a fixed sparse matrix W (rows: 90 m
cells; columns: Stage IV cells of a window around the grid) whose rows sum to one. Because W is
linear and fixed, the sum over the hours of a day of the remapped hourly fields equals the remapped
daily sum, up to floating-point round-off; ``tests/test_hourly_step.py`` checks it, and the hourly
driver checks it on every day of the real data.

Mass. W conserves mass when, for every Stage IV cell j inside the grid, the 90 m area that W assigns
to it, sum_i W_ij * (90 m)^2, equals its true area. ``source_cell_areas`` computes that true area in
the target projection (EPSG:5070 is equal-area) from the cell's four corners, so the check is a
direct comparison; the sub-sampling error is reported by ``mass_check``.

Most 90 m cells sit inside one Stage IV cell, so the field is blocky at 4.76 km: remapping
conserves mass, it does not add detail.

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import scipy.sparse as sp

MISSING_MIN = 9999.0           # Stage IV missing value


def stage4_path(directory, t_end):
    """File holding the accumulation of the hour ending ``t_end`` (UTC)."""
    t = pd.Timestamp(t_end)
    return Path(directory) / f"ST4.{t:%Y%m%d%H}.01h.grib"


def block_hours(t_end, n=6):
    """The n hours (labelled by their ends) of the n-hour block holding the hour ending ``t_end``.
    Blocks end at multiples of n hours UTC (00, 06, 12, 18 for n = 6, the Stage IV 6 h files)."""
    end = pd.Timestamp(t_end).ceil(f"{n}h")
    return pd.date_range(end - pd.Timedelta(hours=n - 1), end, freq="h")


def grid_of(path):
    """(crs, transform, shape) of a Stage IV GRIB file."""
    import rasterio
    with rasterio.open(path) as r:
        return r.crs, r.transform, r.shape


def area_weights(xs, ys, res, src_crs, src_transform, src_shape, sub=5, dst_crs="EPSG:5070",
                 margin=1, chunk_rows=64):
    """Sparse (len(ys) * len(xs), n_window) matrix of area fractions, and the source window.

    ``xs``/``ys`` are the 90 m cell centres in ``dst_crs`` (row-major grid, ys decreasing).
    Returns ``(W, (r0, r1, c0, c1))``: column k of W is source cell (r0 + k // (c1 - c0),
    c0 + k % (c1 - c0)). A point that falls outside the source grid raises."""
    from pyproj import Transformer
    tr = Transformer.from_crs(dst_crs, src_crs, always_xy=True)
    inv = ~src_transform
    xs = np.asarray(xs, float)
    ys = np.asarray(ys, float)
    ny, nx = len(ys), len(xs)
    off = ((np.arange(sub) + 0.5) / sub - 0.5) * res
    rows_all, cols_all = [], []
    for y0 in range(0, ny, chunk_rows):
        yb = ys[y0:y0 + chunk_rows]
        # (rows, sub, cols, sub) sub-points of this block of cells
        X = (xs[None, None, :, None] + off[None, None, None, :]) * np.ones((len(yb), sub, 1, 1))
        Y = (yb[:, None, None, None] + off[None, :, None, None]) * np.ones((1, 1, nx, sub))
        u, v = tr.transform(X.ravel(), Y.ravel())
        c, r = inv * (np.asarray(u), np.asarray(v))
        rows_all.append(np.floor(r).astype(np.int64).reshape(X.shape))
        cols_all.append(np.floor(c).astype(np.int64).reshape(X.shape))
    R = np.concatenate(rows_all, axis=0)
    C = np.concatenate(cols_all, axis=0)
    if R.min() < 0 or C.min() < 0 or R.max() >= src_shape[0] or C.max() >= src_shape[1]:
        raise ValueError("the target grid extends beyond the Stage IV grid")
    r0, r1 = int(R.min()) - margin, int(R.max()) + 1 + margin
    c0, c1 = int(C.min()) - margin, int(C.max()) + 1 + margin
    r0, c0 = max(r0, 0), max(c0, 0)
    r1, c1 = min(r1, src_shape[0]), min(c1, src_shape[1])
    wc = c1 - c0
    cell = (np.arange(ny)[:, None, None, None] * nx + np.arange(nx)[None, None, :, None]) \
        * np.ones((1, sub, 1, sub), dtype=np.int64)
    src = (R - r0) * wc + (C - c0)
    W = sp.coo_matrix((np.full(cell.size, 1.0 / sub ** 2), (cell.ravel(), src.ravel())),
                      shape=(ny * nx, (r1 - r0) * wc)).tocsr()
    W.sum_duplicates()
    return W, (r0, r1, c0, c1)


def source_cell_areas(src_crs, src_transform, window, dst_crs="EPSG:5070", densify=4):
    """True area (m^2, in ``dst_crs``) of every source cell in ``window``, from its outline
    (corners plus ``densify`` points per edge) projected into ``dst_crs``. Shape (r1-r0, c1-c0)."""
    from pyproj import Transformer
    tr = Transformer.from_crs(src_crs, dst_crs, always_xy=True)
    r0, r1, c0, c1 = window
    t = np.linspace(0.0, 1.0, densify + 1)[:-1]
    # outline of the unit cell, counter-clockwise in (col, row) units
    ec = np.concatenate([t, np.ones_like(t), 1 - t, np.zeros_like(t)])
    er = np.concatenate([np.zeros_like(t), t, np.ones_like(t), 1 - t])
    rr, cc = np.meshgrid(np.arange(r0, r1), np.arange(c0, c1), indexing="ij")
    col = cc[..., None] + ec
    row = rr[..., None] + er
    u, v = src_transform * (col, row)
    x, y = tr.transform(np.asarray(u).ravel(), np.asarray(v).ravel())
    x = np.asarray(x).reshape(col.shape)
    y = np.asarray(y).reshape(col.shape)
    a = 0.5 * np.abs(np.sum(x * np.roll(y, -1, axis=-1) - np.roll(x, -1, axis=-1) * y, axis=-1))
    return a


def mass_check(W, res, areas, interior):
    """Relative error of the 90 m area W assigns to each source cell, on ``interior`` cells (those
    entirely inside the target grid). Returns (max |rel err|, mean rel err, n cells)."""
    eff = np.asarray(W.sum(axis=0)).ravel() * res ** 2
    a = np.asarray(areas, float).ravel()
    m = np.asarray(interior, bool).ravel()
    rel = eff[m] / a[m] - 1.0
    return float(np.abs(rel).max()), float(rel.mean()), int(m.sum())


def interior_cells(src_crs, src_transform, window, xs, ys, res, dst_crs="EPSG:5070"):
    """Boolean (r1-r0, c1-c0): source cells whose four corners lie inside the outer edge of the
    90 m grid (cell centres ``xs``, ``ys``, spacing ``res``)."""
    from pyproj import Transformer
    tr = Transformer.from_crs(src_crs, dst_crs, always_xy=True)
    r0, r1, c0, c1 = window
    rr, cc = np.meshgrid(np.arange(r0, r1 + 1), np.arange(c0, c1 + 1), indexing="ij")
    u, v = src_transform * (cc, rr)
    x, y = tr.transform(np.asarray(u, float).ravel(), np.asarray(v, float).ravel())
    x = np.asarray(x).reshape(rr.shape)
    y = np.asarray(y).reshape(rr.shape)
    h = res / 2
    inside = (x > np.min(xs) - h) & (x < np.max(xs) + h) & (y > np.min(ys) - h) & \
        (y < np.max(ys) + h)
    return inside[:-1, :-1] & inside[1:, :-1] & inside[:-1, 1:] & inside[1:, 1:]


def read_window(path, window):
    """One file's window as float64, NaN where Stage IV is missing (>= 9999 or negative)."""
    import rasterio
    r0, r1, c0, c1 = window
    with rasterio.open(path) as r:
        a = r.read(1, window=((r0, r1), (c0, c1))).astype("float64")
    a[(a >= MISSING_MIN) | (a < 0)] = np.nan
    return a


class Stage4Hourly:
    """Stage IV hourly precipitation for a list of hours, remapped to a 90 m grid on demand.

    All windows are read once (they are small). ``hour(t)`` is the remapped accumulation of the
    hour ending ``t`` (mm per hour); ``day_sum(hours)`` remaps the sum of several hours;
    ``block_mean(t, n)`` is the mean hour of the n-hour block (ending at a multiple of n hours
    UTC) that holds the hour ending ``t``. Cells outside ``valid`` get 0, as in
    ``soil_state_inputs.Inputs.forcing``. A missing Stage IV value in the window raises, unless
    ``allow_missing``: then it is counted in ``n_missing`` and read as 0 mm, which W does not
    renormalise (none in the December 2025 corridor)."""

    def __init__(self, directory, hours, xs, ys, res, valid, sub=5, allow_missing=False):
        hours = pd.DatetimeIndex(hours)
        files = [stage4_path(directory, t) for t in hours]
        absent = [f.name for f in files if not f.exists()]
        if absent:
            raise FileNotFoundError(f"{len(absent)} Stage IV files missing, e.g. {absent[:3]}")
        self.crs, self.transform, self.src_shape = grid_of(files[0])
        self.W, self.window = area_weights(xs, ys, res, self.crs, self.transform, self.src_shape,
                                           sub=sub)
        self.valid = np.asarray(valid, bool)
        self.res = float(res)
        self.sub = sub
        stack = np.stack([read_window(f, self.window) for f in files])
        self.n_missing = int(np.isnan(stack).sum())
        if self.n_missing and not allow_missing:
            bad = [t for t, a in zip(hours, stack) if np.isnan(a).any()]
            raise ValueError(f"{self.n_missing} missing Stage IV values in {len(bad)} hours, "
                             f"first {bad[0]}; pass allow_missing=True to read them as 0 mm")
        self.win = {t: np.nan_to_num(a, nan=0.0) for t, a in zip(hours, stack)}
        self.hours = hours

    def _remap(self, a):
        g = np.asarray(self.W @ a.ravel()).reshape(self.valid.shape)
        return np.where(self.valid, g, 0.0)

    def hour(self, t_end):
        return self._remap(self.win[pd.Timestamp(t_end)])

    def day_sum(self, hours):
        return self._remap(np.sum([self.win[pd.Timestamp(t)] for t in hours], axis=0))

    def block_mean(self, t_end, n=6):
        return self.day_sum(block_hours(t_end, n)) / n

    def mass_check(self, xs, ys):
        """Area check of W on the Stage IV cells entirely inside the grid's footprint."""
        areas = source_cell_areas(self.crs, self.transform, self.window)
        interior = interior_cells(self.crs, self.transform, self.window, xs, ys, self.res)
        return mass_check(self.W, self.res, areas, interior)
