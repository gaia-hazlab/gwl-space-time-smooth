"""Lateral saturated flow along the soil-bedrock contact, between Richards columns.

Vertical columns cannot move water sideways, so on a slope with a tight contact the water that
reaches the contact can only wait for the bedrock to take it, and the answer is set by the bedrock
conductivity (docs/slope_hydromechanics.md, first storm run). On real slopes the perched water
drains downslope along the contact: spurs drain and hollows fill. This module adds that flow,
in the way DHSVM does it (Wigmosta, Vail & Lettenmaier 1994), on top of our Richards columns:

  * Each column's perched saturated thickness h above the contact is read from the pressure head
    in its deepest soil cell, extrapolated hydrostatically to the contact.
  * Downslope discharge per unit contour width is Darcy flow under the Dupuit assumption with the
    hydraulic gradient equal to the surface gradient toward the D8 receiver:
        q = K_lat * h * tan(beta)        (m2/s),   K_lat = anisotropy * Ks(soil)
  * Over one exchange interval (an hour) a column loses q * w * dt / A of water per unit area and
    its receiver gains the same. A column whose receiver lies outside the domain, or is a channel
    cell, exports its outflow (baseflow to the channel network).
  * Only the net change is placed, as a prescribed sink in the next Richards step: through-flow
    enters and leaves the same saturated cells, a net loss comes from the saturated soil cells,
    and a net gain fills the column's empty pore space, in proportion to it. Where the gain
    exceeds the column's unfilled pore space, the excess leaves at the surface as return flow
    (exfiltration), which is what makes saturation-excess runoff in hollows.

The exchange is explicit (computed from the state at the start of the interval). Its stability
limit is the kinematic wave crossing a cell in one interval: c = K tan(beta) / n_e, about
0.1-1 m/h for these soils against 90 m cells, so hourly exchange is far inside it. The outflow in
one interval is capped at half the water above theta_r in the saturated cells.

Verification (tests/test_lateral_flow.py): steady flow on a planar hillslope with uniform
recharge against the kinematic solution h(x) = R x / (K tan beta), and conservation of water over
a random terrain with export and return flow.

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class LateralFlow:
    """receiver: (ncol,) index of the downslope column, -1 where water leaves the domain.
    tan_slope: (ncol,) gradient toward the receiver. width: contour width (m); area: cell area
    (m2). soil_depth: (ncol,) depth of the contact (m). anisotropy: K_lateral / K_vertical."""
    receiver: np.ndarray
    tan_slope: np.ndarray
    width: float
    area: float
    soil_depth: np.ndarray
    anisotropy: float = 1.0
    frozen: np.ndarray | None = None      # columns with lateral exchange switched off


    def exchange(self, psi, theta, par, is_soil, z_faces, dt):
        """Sink (ncol, nz) in 1/s for the next interval, and per-column depths (m) of outflow,
        inflow, export and return flow over it, plus the perched thickness h (m)."""
        ncol, nz = psi.shape
        z = np.asarray(z_faces)
        zc = 0.5 * (z[:-1] + z[1:])
        dz = np.diff(z)
        r = np.arange(ncol)
        kb = is_soil.sum(1) - 1                                  # deepest soil cell
        zcont = z[kb + 1]
        h = np.clip(psi[r, kb] + (zcont - zc[kb]), 0.0, zcont)
        h = np.where(psi[r, kb] > 0.0, h, 0.0)
        K = self.anisotropy * par["Ks"][:, 0]
        q = K * h * np.maximum(self.tan_slope, 0.0)              # m2/s
        out = q * self.width * dt / self.area                    # m over the interval
        sat = is_soil & (zc[None, :] >= (zcont - h)[:, None])
        avail = (np.maximum(theta - par["theta_r"], 0.0) * dz * sat).sum(1)
        out = np.minimum(out, 0.5 * avail)
        fz = np.zeros(ncol, bool) if self.frozen is None else self.frozen
        out = np.where(fz, 0.0, out)
        inflow = np.zeros(ncol)
        inside = self.receiver >= 0
        np.add.at(inflow, self.receiver[inside], out[inside])
        export = np.where(inside, 0.0, out)
        room = (np.maximum(par["theta_s"] - theta, 0.0) * dz * is_soil).sum(1)
        ret = np.maximum(inflow - out - 0.9 * room, 0.0)         # exfiltration at the surface
        ret = np.where(fz, inflow, ret)                          # frozen: all inflow exfiltrates
        gain = inflow - ret
        # where the water goes in the column
        w_out = np.where(sat, dz, 0.0)
        w_out = w_out / np.maximum(w_out.sum(1, keepdims=True), 1e-300)
        # inflow fills empty pore space, in proportion to it: a saturated cell takes none, so the
        # water table rises instead of pressure building in cells that are already full
        space = np.maximum(par["theta_s"] - theta, 0.0) * dz * is_soil
        tot_space = space.sum(1, keepdims=True)
        full = tot_space[:, 0] <= 1e-12               # no room anywhere: deepest soil cell
        space[full, kb[full]] = 1.0
        w_in = space / np.where(full[:, None], 1.0, tot_space)
        # Only the net change is placed: water passing through the perched layer enters and
        # leaves the same saturated cells. A net loss comes out of the saturated cells, a net
        # gain fills empty pore space (at most 0.9 of it, by the return-flow rule above).
        # Placing the gross inflow in empty space and the gross outflow in saturated cells
        # overfills the few unsaturated cells where outflow is large and room small.
        net = gain - out
        sink = (np.maximum(-net, 0.0)[:, None] * w_out
                - np.maximum(net, 0.0)[:, None] * w_in) / dt / dz[None, :]
        return sink, dict(outflow=out, inflow=inflow, export=export, return_flow=ret, h=h)


def run_coupled(col, lat, par, is_soil, psi0, rain, pet=None, et=None, dt=3600.0,
                keep=lambda k, psi: None, dump=None):
    """Hour-by-hour: exchange lateral flow, then advance every column one interval.
    rain, pet: (ncol, nt) in m/s. keep(k, psi) is called after each interval (for outputs).
    Returns psi at the end and per-column totals (m): rain, infiltration, runoff, drainage,
    et, lateral export, return flow, lateral inflow and outflow, storage change."""
    from src.models.richards1d import VanGenuchten
    soil = VanGenuchten(**par)
    psi = np.array(psi0, dtype="float64")
    nt = rain.shape[1]
    tot = {k: np.zeros(col.ncol) for k in ("rain", "infiltration", "runoff", "drainage", "et",
                                           "export", "return_flow", "inflow", "outflow",
                                           "balance_error")}
    s0 = col.storage(psi)
    faces = col_faces(col)

    def advance(psi, k, h):
        """One exchange of length h seconds inside hour k; returns psi and accumulates totals."""
        theta = soil.theta(psi)
        sink, fl = lat.exchange(psi, theta, par, is_soil, faces, h)
        o = col.run(psi, [0.0, h], rain[:, k:k + 1], sink=sink, et=et,
                    pet=None if pet is None else pet[:, k:k + 1], out_times=[h])
        return o, fl

    def hour(psi, k):
        """Advance hour k, splitting the exchange into 4, 16 or 64 intervals if the Richards
        step collapses. Raises the last RuntimeError if even 64 intervals fail."""
        for nsub in (1, 4, 16, 64):
            try:
                p, parts = psi, []
                for _ in range(nsub):
                    o, fl = advance(p, k, dt / nsub)
                    p = o["psi"][-1]
                    parts.append((o, fl))
                return p, parts
            except RuntimeError as e:
                if nsub == 64:
                    raise
                print(f"  hour {k}: exchange split into {4 * nsub} intervals ({e})", flush=True)

    if lat.frozen is None:
        lat.frozen = np.zeros(col.ncol, bool)
    max_frozen = max(10, col.ncol // 1000)
    for k in range(nt):
        # The exchange is explicit over the interval. Where a column fails even with 64
        # intervals, its lateral exchange is switched off for the rest of the run (its inflow
        # leaves as return flow), the hour is redone, and the column is logged and counted.
        while True:
            try:
                p, parts = hour(psi, k)
                break
            except RuntimeError as e:
                c = int(str(e).split("column ")[1].split()[0])
                if lat.frozen[c] or lat.frozen.sum() >= max_frozen:
                    raise
                if dump is not None:
                    sk, fl = lat.exchange(psi, soil.theta(psi), par, is_soil, faces, dt / 64)
                    np.savez(f"{dump}_col{c}_hour{k}.npz", psi=psi[c], sink=sk[c],
                             rain=rain[c, k], pet=np.nan if pet is None else pet[c, k],
                             is_soil=is_soil[c], outflow=fl["outflow"][c], inflow=fl["inflow"][c],
                             **{f"par_{n}": v[c] for n, v in par.items()})
                lat.frozen[c] = True
                print(f"  hour {k}: column {c} fails even with 64 intervals; lateral exchange "
                      f"off there from now ({int(lat.frozen.sum())} columns)", flush=True)
        psi = p
        tot["rain"] += rain[:, k] * dt
        for o, fl in parts:
            for a, b in (("infiltration", "infiltration"), ("runoff", "runoff"),
                         ("drainage", "drainage"), ("balance_error", "balance_error")):
                tot[a] += o[b][:, 0]
            tot["et"] += (o["transpiration"] + o["soil_evaporation"]
                          + o["surface_evaporation"])[:, 0]
            for a in ("export", "return_flow", "inflow", "outflow"):
                tot[a] += fl[a]
        keep(k, psi)
    tot["storage_change"] = col.storage(psi) - s0
    tot["frozen"] = lat.frozen.astype(float)
    return psi, tot


def col_faces(col):
    return np.r_[0.0, np.cumsum(col.dz)]


def d8_routing(dem, cell_m, channel=None):
    """Receiver (flat index, -1 = leaves the grid) and gradient toward it for a filled DEM.
    channel: boolean grid; channel cells export what they receive from the slopes."""
    from src.features.compute_terrain_domain import _d8_downstream_index
    dem = np.asarray(dem, dtype="float64")
    nxt = _d8_downstream_index(dem, cell_m)
    flat = dem.ravel()
    n = flat.size
    self_ = nxt == np.arange(n)
    rr, cc = np.divmod(np.arange(n), dem.shape[1])
    nr, nc = np.divmod(nxt, dem.shape[1])
    dist = cell_m * np.hypot(rr - nr, cc - nc)
    tan = np.where(self_, 0.0, (flat - flat[nxt]) / np.maximum(dist, 1e-9))
    rec = np.where(self_, -1, nxt)
    if channel is not None:
        rec = np.where(channel.ravel(), -1, rec)
    return rec, tan
