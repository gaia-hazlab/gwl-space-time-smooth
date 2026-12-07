"""Thickness-floor trials (written with AI assistance, Claude Code).
Thicken convertible active cells thinner than tmin to tmin by moving layer interfaces.
Thickness comes from the nearest active cell BELOW that can spare it (so bottoms only move
down and no DRN/GHB/SFR elevation ends up below its cell bottom); fallback: nearest above.
Top of the column and the model bottom are fixed. For every cell whose thickness changed:
K_new = K * t_old/t_new (full-saturation transmissivity kept), K33_new = K33 * t_new/t_old
(half-cell vertical resistance t/(2 K33) kept, so every vertical conductance is unchanged
in MF6 without VARIABLECV). Cells that only shift keep K, K33 and thickness."""
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))   # harness.py sits next to this file
import re
import numpy as np
import harness as H


_BC = None
def bc_mask():
    global _BC
    if _BC is None:
        a = H.base_arrays()
        m = a['sfr'].copy()
        for f in ('ses.drn', 'ses.ghb'):
            txt = open(H.BASE / f).read()
            body = re.search(r'BEGIN period\s+1\s*\n(.*?)END period', txt, re.S | re.I).group(1)
            arr = np.loadtxt(body.splitlines(), usecols=(0, 1, 2), dtype=int)
            m[arr[:, 0] - 1, arr[:, 1] - 1, arr[:, 2] - 1] = True
        _BC = m
    return _BC


def floor_geometry(tmin, layers_conv_only=True):
    a = H.base_arrays()
    bc = bc_mask()
    top, botm, idm = a['top'], a['botm'], a['idomain']
    th = a['thick'].copy()
    act = idm > 0
    target = act & (th < tmin)
    if layers_conv_only:
        target &= a['icelltype'] > 0
    tnew = th.copy()
    nl = th.shape[0]
    stats = dict(n_target=int(target.sum()), n_below=0, n_above=0, n_partial=0)
    rr, cc = np.nonzero(target.any(0))
    for r, c in zip(rr, cc):
        t = tnew[:, r, c]
        ac = act[:, r, c]
        for i in np.nonzero(target[:, r, c])[0]:
            d = tmin - t[i]
            if d <= 0:
                continue
            j = None
            for jj in range(i + 1, nl):
                if ac[jj] and t[jj] - d >= tmin:
                    j = jj; stats['n_below'] += 1; break
            if j is None:
                for jj in range(i - 1, -1, -1):
                    if bc[jj, r, c]:
                        break   # raising this cell's bottom could put a BC elevation below it
                    if ac[jj] and t[jj] - d >= tmin:
                        j = jj; stats['n_above'] += 1; break
            if j is None:
                stats['n_partial'] += 1
                continue
            t[j] -= d
            t[i] += d
        tnew[:, r, c] = t
    nb = top[None] - np.cumsum(tnew, axis=0)
    # exact fixed bottom: last layer bottom unchanged by construction (sum preserved)
    ratio = np.where(th > 0, tnew / np.where(th > 0, th, 1), 1.0)
    changed = act & (np.abs(tnew - th) > 1e-9)
    k = np.where(changed, a['k'] / ratio, a['k'])
    k33 = np.where(changed, a['k33'] * ratio, a['k33'])
    shift = np.abs(nb - botm)[act]
    stats.update(n_changed=int(changed.sum()), max_bottom_shift_ft=float(shift.max()),
                 p99_bottom_shift_ft=float(np.percentile(shift, 99)),
                 n_cells_bottom_moved=int((shift > 1e-6).sum()),
                 model_bottom_max_change=float(np.abs(nb[-1] - botm[-1]).max()),
                 min_active_thick=float(tnew[act].min()))
    return nb, k, k33, stats


def make_modify(tmin, ims=None, conv_only=True):
    def mod(t):
        nb, k, k33, st = floor_geometry(tmin, conv_only)
        H.write_griddata(t, 'dis', {'botm': nb})
        H.write_griddata(t, 'npf', {'k': k, 'k33': k33})
        if ims:
            H.set_ims(t, **ims)
        t.notes.append('thickness floor stats: ' + json.dumps(st))
    return mod


if __name__ == '__main__':
    for tm in (1.0, 5.0, 10.0):
        print(tm, floor_geometry(tm)[3])
