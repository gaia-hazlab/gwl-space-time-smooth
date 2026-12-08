"""Native MODFLOW 6 groundwater model of the Rainier-Tacoma corridor (issue #295).

The model is cut from the USGS southeast Puget Sound model (SIR 2024-5026, archive
doi:10.5066/P9LU1PMQ; 13 layers of 500 ft cells, one hydrogeologic unit per layer) and differs
from a faithful conversion in two ways, both chosen to make MODFLOW 6 solve it cleanly:

1. Thin cells are merged. The archive keeps pinched-out units as 0.1-0.2 ft cells (28% of the
   active cells). Each one is merged into an adjacent cell of the same column, a real (thick)
   one where the run of active cells has one. The merged cell spans both. Its horizontal K is
   the mean weighted by saturated thickness at the regional heads, so the regional
   transmissivity of the column is kept; its vertical K is the thickness-weighted harmonic mean,
   so the vertical resistance of the column is kept; its storage is thickness-weighted; its cell
   type is the host's. The thin cell keeps a zero thickness and becomes a MODFLOW 6 vertical
   pass-through cell (IDOMAIN = -1).
2. The lateral cut. Cells outside the corridor box are removed. Each face between a kept cell
   and a removed active cell becomes a general-head boundary (GHB) whose head is the regional
   head of the removed cell and whose conductance is the face conductance of the regional model
   at the regional heads (harmonic mean of the two transmissivities). A GHB at the first kept
   cell is a specified head one cell further out, so the kept cell's head can still respond
   when parameters change during calibration; a CHD on the kept cell would pin it.

Lengths are in feet and time in days, as in the archive. Written with AI assistance (Claude Code).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

DRY_ABS = 1.0e20


def cell_tops(top: np.ndarray, botm: np.ndarray) -> np.ndarray:
    return np.concatenate([top[None], botm[:-1]])


@dataclass
class Merge:
    """Result of ``merge_thin_cells``. ``host[k, i, j]`` is the layer of the cell that holds
    original cell (k, i, j) after merging (-1 where the cell was inactive); ``idomain`` is 1 for
    kept cells, -1 for merged-away cells, 0 for inactive ones."""

    botm: np.ndarray
    idomain: np.ndarray
    host: np.ndarray
    kh: np.ndarray
    kv: np.ndarray
    icelltype: np.ndarray
    ss: np.ndarray | None
    sy: np.ndarray | None
    threshold_ft: float
    n_merged: int
    n_thin_before: int
    n_thin_after: int
    columns_changed: int
    notes: dict = field(default_factory=dict)


def _column_groups(active_col: np.ndarray, thick_col: np.ndarray, threshold: float,
                   confined_col: np.ndarray | None = None) -> list[list[int]]:
    """Group the active layers of one column into runs of adjacent layers.

    A run of adjacent thin cells (thinner than ``threshold``) that holds a confined cell
    (``confined_col``) and is at least ``threshold`` thick in total becomes one cell of its own: a
    confined stack. Every other thin cell, and every group thinner than ``threshold``, is merged
    into an adjacent group, thinnest first, preferring a group that holds a thick cell or is a
    confined stack, then the thicker one (ties go down), until no thin group has an adjacent
    group. Layers separated by an inactive layer are never merged."""
    layers = np.nonzero(active_col)[0].tolist()
    if not layers:
        return []
    thin = thick_col < threshold
    conf = np.zeros(len(thick_col), bool) if confined_col is None else np.asarray(confined_col, bool)
    runs: list[list[int]] = []
    for k in layers:
        if runs and runs[-1][-1] + 1 == k and thin[k] and thin[runs[-1][-1]]:
            runs[-1].append(k)
        else:
            runs.append([k])
    # keep a thin run as one group only if it is a confined stack that reaches the threshold
    groups: list[list[int]] = []
    for r in runs:
        if len(r) > 1 and conf[r].any() and float(thick_col[r].sum()) >= threshold:
            groups.append(r)
        else:
            groups.extend([k] for k in r)
    if len(groups) < 2:
        return groups
    while True:
        t = [float(thick_col[g].sum()) for g in groups]
        solid = [bool((~thin[g]).any()) or (bool(conf[g].any()) and t[n] >= threshold)
                 for n, g in enumerate(groups)]
        best = None
        for n, g in enumerate(groups):
            if solid[n] and t[n] >= threshold:
                continue
            nbrs = [m for m in (n - 1, n + 1) if 0 <= m < len(groups)
                    and (groups[m][-1] + 1 == g[0] if m < n else g[-1] + 1 == groups[m][0])]
            if not nbrs:
                continue
            if best is None or t[n] < t[best[0]]:
                other = max(nbrs, key=lambda m: (solid[m], t[m], m))
                best = (n, other)
        if best is None:
            return groups
        n, other = best
        a, b = sorted((n, other))
        groups[a:b + 1] = [groups[a] + groups[b]]


def merge_thin_cells(top: np.ndarray, botm: np.ndarray, active: np.ndarray, kh: np.ndarray,
                     kv: np.ndarray, icelltype: np.ndarray, threshold_ft: float,
                     ss: np.ndarray | None = None, sy: np.ndarray | None = None,
                     kh_weight_thickness: np.ndarray | None = None) -> Merge:
    """Merge active cells thinner than ``threshold_ft`` into an adjacent active cell of the same
    column (see ``_column_groups`` and the module docstring). The host of a group is its thickest
    part, and the merged cell takes the host's cell type (``icelltype`` per layer or per cell),
    except that a confined stack of thin cells is confined.

    Horizontal K keeps the group's transmissivity: sum(K_i w_i) over the merged cell's saturated
    thickness (its full thickness when confined, sum(w_i) when convertible), with weights w_i =
    ``kh_weight_thickness`` (default: full cell thickness, which gives the thickness-weighted
    mean). Passing each cell's saturated thickness at the regional heads (full thickness for a
    confined cell) keeps the regional transmissivity: a convertible cell that is dry in the
    regional solution then adds none. A group whose weights are all zero falls back to full
    thickness. Vertical K is the thickness-weighted harmonic mean over full thickness; storage is
    thickness-weighted."""
    nlay, nrow, ncol = botm.shape
    tops = cell_tops(top, botm)
    thick = tops - botm
    wthick = thick if kh_weight_thickness is None else np.asarray(kh_weight_thickness, float)
    icell = np.broadcast_to(np.asarray(icelltype).reshape(-1, 1, 1) if np.ndim(icelltype) == 1
                            else icelltype, botm.shape).astype(int)
    new_botm = botm.astype(float).copy()
    idomain = active.astype(int)
    host = np.where(active, np.arange(nlay)[:, None, None], -1)
    kh2, kv2, ic2 = kh.astype(float).copy(), kv.astype(float).copy(), icell.copy()
    ss2 = None if ss is None else ss.astype(float).copy()
    sy2 = None if sy is None else sy.astype(float).copy()
    thin = active & (thick < threshold_ft)
    n_merged, cols = 0, 0
    for i, j in zip(*np.nonzero(thin.any(axis=0))):
        groups = _column_groups(active[:, i, j], thick[:, i, j], threshold_ft, icell[:, i, j] == 0)
        changed = False
        for g in groups:
            if len(g) == 1:
                continue
            changed = True
            t = thick[g, i, j]
            T = float(t.sum())
            h = g[int(np.argmax(t))]
            ka, kb = g[0], g[-1]
            top_g, bot_g = float(tops[ka, i, j]), float(botm[kb, i, j])
            for k in g:
                new_botm[k, i, j] = top_g if k < h else bot_g
                host[k, i, j] = h
                if k != h:
                    idomain[k, i, j] = -1
                    n_merged += 1
            # a stack of thin cells that holds a confined cell stays confined
            all_thin = bool((t < threshold_ft).all())
            ic2[h, i, j] = 0 if all_thin and bool((icell[g, i, j] == 0).any()) else int(icell[h, i, j])
            if T > 0:
                w = wthick[g, i, j]
                w = t if not w.sum() > 0 else w
                # transmissivity at the weights' heads is kept: divide by the merged cell's
                # saturated thickness, its full thickness when confined
                kh2[h, i, j] = float((kh[g, i, j] * w).sum()) / (T if ic2[h, i, j] == 0 else float(w.sum()))
                kv2[h, i, j] = T / float((t / kv[g, i, j]).sum())
                if ss2 is not None:
                    ss2[h, i, j] = float((ss[g, i, j] * t).sum()) / T
                if sy2 is not None:
                    sy2[h, i, j] = float((sy[g, i, j] * t).sum()) / T
        cols += changed
    new_thick = cell_tops(top, new_botm) - new_botm
    leftover = (idomain == 1) & (new_thick < threshold_ft)
    return Merge(botm=new_botm, idomain=idomain, host=host, kh=kh2, kv=kv2, icelltype=ic2, ss=ss2,
                 sy=sy2, threshold_ft=float(threshold_ft), n_merged=n_merged,
                 n_thin_before=int(thin.sum()), n_thin_after=int(leftover.sum()),
                 columns_changed=cols, notes={"leftover_thin": leftover})


def saturated_thickness(h: np.ndarray, top: np.ndarray, bot: np.ndarray, convertible: np.ndarray) -> np.ndarray:
    """Saturated thickness at head ``h``: full thickness in confined cells, ``clip(h - bot)`` in
    convertible ones."""
    b = top - bot
    return np.where(convertible, np.clip(h - bot, 0.0, b), b)


def lateral_boundary(keep: np.ndarray, active: np.ndarray, heads: np.ndarray, top: np.ndarray,
                     botm: np.ndarray, kh: np.ndarray, icelltype: np.ndarray, delr: float,
                     delc: float) -> list[dict]:
    """One GHB per face between a kept cell and an active cell that is not kept, on the regional
    (unmerged) geometry. The head is the regional head of the removed cell, the conductance the
    regional face conductance at the regional heads: width x harmonic mean of the two
    transmissivities / centre distance. Faces where either side is dry or flagged carry none.
    Each record is ``{"cell": (k, i, j), "outside": (k, i2, j2), "bhead": h, "cond": c}``."""
    nlay, nrow, ncol = botm.shape
    tops = cell_tops(top, botm)
    conv = np.broadcast_to(np.asarray(icelltype).reshape(-1, 1, 1) if np.ndim(icelltype) == 1
                           else icelltype, botm.shape) > 0
    ok = active & (np.abs(heads) < DRY_ABS)
    T = kh * saturated_thickness(np.where(ok, heads, botm), tops, botm, conv)
    out = []
    for di, dj, width, dist in ((1, 0, delr, delc), (-1, 0, delr, delc), (0, 1, delc, delr), (0, -1, delc, delr)):
        k, i, j = np.nonzero(keep)
        i2, j2 = i + di, j + dj
        inside = (i2 >= 0) & (i2 < nrow) & (j2 >= 0) & (j2 < ncol)
        k, i, j, i2, j2 = k[inside], i[inside], j[inside], i2[inside], j2[inside]
        face = active[k, i2, j2] & ~keep[k, i2, j2] & ok[k, i2, j2] & ok[k, i, j]
        for kk, a, b, a2, b2 in zip(k[face], i[face], j[face], i2[face], j2[face]):
            t1, t2 = T[kk, a, b], T[kk, a2, b2]
            if t1 <= 0 or t2 <= 0:
                continue
            out.append({"cell": (int(kk), int(a), int(b)), "outside": (int(kk), int(a2), int(b2)),
                        "bhead": float(heads[kk, a2, b2]),
                        "cond": float(width * 2.0 * t1 * t2 / ((t1 + t2) * dist))})
    return out


def error_stats(sim: np.ndarray, obs: np.ndarray) -> dict:
    """Mean error, MAE and RMSE of ``sim - obs`` (positive = model too high)."""
    d = np.asarray(sim, float) - np.asarray(obs, float)
    if d.size == 0:
        return {"n": 0}
    return {"n": int(d.size), "mean_error_ft": float(d.mean()), "mae_ft": float(np.abs(d).mean()),
            "rmse_ft": float(np.sqrt((d ** 2).mean())), "median_error_ft": float(np.median(d))}


def stats_by_group(sim: np.ndarray, obs: np.ndarray, group: np.ndarray) -> dict:
    out = {"all": error_stats(sim, obs)}
    for g in sorted(set(np.asarray(group).tolist())):
        sel = np.asarray(group) == g
        out[str(g)] = error_stats(np.asarray(sim)[sel], np.asarray(obs)[sel])
    return out
