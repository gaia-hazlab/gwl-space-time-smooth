"""Variably saturated vertical flow (1-D Richards equation) in many soil columns at once.

This is the slope-hydrology core for debris-flow initiation, and the vadose zone for floods and
liquefaction. It reimplements, in a 1-D column, the methods ParFlow uses for the same physics
(Ashby & Falgout 1996; Jones & Woodward 2001; Kollet & Maxwell 2006), without running ParFlow:

  * **One unknown everywhere: pressure head psi (m).** Positive below the water table, negative
    (suction) above it, so the saturated and unsaturated zones are one equation and the water
    table is simply where psi = 0.
  * **Mixed form, with specific storage** (Celia et al. 1990; ParFlow's storage term):

        d/dt [ theta(psi) + S_s * S_w(psi) * psi ]  =  -dq/dz  -  sink,
        q = -K(psi) * (dpsi/dz - 1)          (z = depth, positive down; q positive downward)

    The water content is differenced directly (theta^{n+1} - theta^n), not through the capacity
    C = dtheta/dpsi, so water is conserved to the solver tolerance even across sharp wetting
    fronts. This is the property the head-form solvers lack.
  * **Implicit (backward Euler) time steps with Newton iterations** and an analytic Jacobian. In
    1-D the Jacobian is tridiagonal and is solved directly (Thomas algorithm), batched over columns.
    ParFlow's Newton-Krylov with multigrid is the multi-dimensional version of the same thing.
  * **Adaptive time step.** A step that does not converge is retried at half length; easy steps
    lengthen. Steps never cross a change in the forcing, so hourly (or shorter) rain is honoured.
  * **Ponding top boundary.** Rain enters as a flux until the surface saturates; from then on the
    surface head is held at the ponding limit and the excess becomes runoff, available to an
    overland-flow router (LandLab). This is ParFlow's overland-flow boundary reduced to a column
    with no surface storage (ponding depth 0 by default). Evaporation is limited the same way at a
    dry surface head.
  * Bottom: free drainage (unit gradient), a fixed head (water table or bedrock contact held at a
    pressure head), or no flow.
  * Evapotranspiration: root uptake and soil evaporation from ``src/models/root_uptake.py``
    (Kristensen & Jensen, Feddes, MODFLOW EVT/ETS1), recomputed from the state at every step.

Constitutive models: van Genuchten-Mualem (default) and Gardner exponential (exact solutions
exist for it, and the tests use them).

Units: any consistent set; metres and seconds are assumed in the docstrings. All soil parameters
can be scalars, per-layer (nz,), or per-cell (ncol, nz).

Verification (tests/test_richards1d.py): Gardner steady infiltration (closed form), Gardner
transient flow between two heads (exact eigenfunction series), Celia et al. (1990) infiltration
(mass balance and grid convergence), ponding and runoff accounting, layered steady state against
an ODE integration, and batched columns against single columns.

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

SE_MAX = 1.0 - 1e-12        # Mualem's dK/dSe is infinite at Se = 1; evaluate derivatives just below


# --------------------------------------------------------------------------------------------
# constitutive models
# --------------------------------------------------------------------------------------------

@dataclass
class VanGenuchten:
    """van Genuchten (1980) retention with Mualem (1976) conductivity.

    theta_r, theta_s: residual and saturated water content; alpha (1/m); n (> 1); Ks (m/s);
    l: pore-connectivity exponent (0.5 in Mualem's model).
    h_e: air-entry head (m, <= 0) of the Ippisch, Vogel & Bastian (2006) modification. With
    h_e < 0 the soil is saturated for psi >= h_e, retention is rescaled by S_c = Se(h_e), and the
    Mualem integral is normalised by its value at S_c. That removes the unbounded slope of K near
    saturation which the unmodified model has for n below about 2, and which stalls Newton's
    method in fine soils (n ~ 1.2) under a sharp wetting front. h_e = 0 is the unmodified model;
    Vogel et al. (2001) and HYDRUS use -0.02 m."""
    theta_r: object
    theta_s: object
    alpha: object
    n: object
    Ks: object
    l: object = 0.5
    h_e: object = 0.0

    def __post_init__(self):
        for k in ("theta_r", "theta_s", "alpha", "n", "Ks", "l", "h_e"):
            setattr(self, k, np.asarray(getattr(self, k), dtype="float64"))
        self.m = 1.0 - 1.0 / self.n
        self.Sc = (1.0 + np.abs(self.alpha * np.minimum(self.h_e, 0.0)) ** self.n) ** (-self.m)
        self._D = 1.0 - (1.0 - self.Sc ** (1.0 / self.m)) ** self.m   # Mualem integral at S_c

    def Se(self, psi):
        a = np.abs(self.alpha * np.minimum(psi, 0.0))
        return np.where(psi < self.h_e, (1.0 + a ** self.n) ** (-self.m) / self.Sc, 1.0)

    def theta(self, psi):
        return self.theta_r + (self.theta_s - self.theta_r) * self.Se(psi)

    def capacity(self, psi):
        """dtheta/dpsi (1/m); zero at and above the air-entry head."""
        a = np.abs(self.alpha * np.minimum(psi, 0.0))
        c = ((self.theta_s - self.theta_r) * self.alpha * self.n * self.m * a ** (self.n - 1.0)
             * (1.0 + a ** self.n) ** (-self.m - 1.0)) / self.Sc
        return np.where(psi < self.h_e, c, 0.0)

    def K(self, psi):
        se = np.minimum(self.Se(psi), 1.0)
        f = (1.0 - (1.0 - (se * self.Sc) ** (1.0 / self.m)) ** self.m) / self._D
        return self.Ks * se ** self.l * f * f

    def dK(self, psi):
        """dK/dpsi. Without air entry the exact value is infinite at Se = 1, so Se*S_c is capped
        just below 1."""
        se = np.minimum(self.Se(psi), 1.0)
        u = np.minimum(se * self.Sc, SE_MAX)
        g = 1.0 - u ** (1.0 / self.m)
        fn = 1.0 - g ** self.m
        dK_dSe = self.Ks / self._D ** 2 * (
            self.l * np.maximum(se, 1e-300) ** (self.l - 1.0) * fn * fn
            + 2.0 * se ** self.l * fn * g ** (self.m - 1.0) * u ** (1.0 / self.m - 1.0) * self.Sc)
        dSe_dpsi = self.capacity(psi) / (self.theta_s - self.theta_r)
        return np.where(psi < self.h_e, dK_dSe * dSe_dpsi, 0.0)


@dataclass
class Gardner:
    """Gardner (1958) exponential model with water content linear in K (Srivastava & Yeh 1991):
    K = Ks exp(alpha psi), theta = theta_r + (theta_s - theta_r) exp(alpha psi), for psi < 0.
    Richards' equation is then linear in K, which gives exact solutions for testing."""
    theta_r: object
    theta_s: object
    alpha: object
    Ks: object

    def __post_init__(self):
        for k in ("theta_r", "theta_s", "alpha", "Ks"):
            setattr(self, k, np.asarray(getattr(self, k), dtype="float64"))

    def Se(self, psi):
        return np.exp(self.alpha * np.minimum(psi, 0.0))

    def theta(self, psi):
        return self.theta_r + (self.theta_s - self.theta_r) * self.Se(psi)

    def capacity(self, psi):
        return np.where(psi < 0.0, (self.theta_s - self.theta_r) * self.alpha * self.Se(psi), 0.0)

    def K(self, psi):
        return self.Ks * self.Se(psi)

    def dK(self, psi):
        return np.where(psi < 0.0, self.alpha * self.K(psi), 0.0)


# --------------------------------------------------------------------------------------------
# the solver
# --------------------------------------------------------------------------------------------

def graded_faces(segments, base=None, growth=1.2, dz_max=1.0):
    """Cell faces from (count, thickness) segments, top down, e.g. the 2 cm surface layering of
    Cristea & Burges: [(11, 0.02), (12, 0.05), (5, 0.1)]. If ``base`` is deeper than the
    segments, cells below them grow by ``growth`` per cell up to ``dz_max`` until the base."""
    dz = [t for n, t in segments for _ in range(int(n))]
    z = list(np.r_[0.0, np.cumsum(dz)])
    if base is not None and base > z[-1] + 1e-12:
        t = dz[-1]
        while z[-1] < base - 1e-12:
            t = min(t * growth, dz_max)
            z.append(min(z[-1] + t, base))
        if z[-1] - z[-2] < 0.5 * (z[-2] - z[-3]):                # merge a sliver at the base
            del z[-2]
    return np.asarray(z)


def thomas(a, b, c, d):
    """Batched tridiagonal solve. a: sub-diagonal (a[:, 0] unused), b: diagonal, c: super-diagonal
    (c[:, -1] unused), d: right-hand side; all (ncol, nz)."""
    n = b.shape[-1]
    cp = np.empty_like(b)
    dp = np.empty_like(b)
    cp[:, 0] = c[:, 0] / b[:, 0]
    dp[:, 0] = d[:, 0] / b[:, 0]
    for i in range(1, n):
        den = b[:, i] - a[:, i] * cp[:, i - 1]
        cp[:, i] = c[:, i] / den
        dp[:, i] = (d[:, i] - a[:, i] * dp[:, i - 1]) / den
    x = np.empty_like(b)
    x[:, -1] = dp[:, -1]
    for i in range(n - 2, -1, -1):
        x[:, i] = dp[:, i] - cp[:, i] * x[:, i + 1]
    return x


@dataclass
class RichardsColumns:
    """``ncol`` vertical columns sharing one depth grid.

    z_faces: depths of the cell faces (m), increasing from 0 (the surface) to the column base.
    soil: a VanGenuchten or Gardner model; parameters broadcast to (ncol, nz).
    Ss: specific storage (1/m). top: "flux" (rain with ponding and evaporation limits) or "head"
    (surface pressure head held at top_head; rain is then ignored). bottom: "free", "head" or "noflow"; bottom_head: pressure head at
    the base for "head". pond_max: surface pressure head held once ponded (m, default 0).
    psi_dry: surface head that limits evaporation. kmean: face conductivity, "arithmetic"
    (default), "geometric" or "upstream" (ParFlow's upstream-weighted relative permeability)."""
    z_faces: np.ndarray
    soil: object
    ncol: int = 1
    Ss: float = 1e-5
    top: str = "flux"
    top_head: float = 0.0
    bottom: str = "free"
    bottom_head: object = 0.0
    pond_max: float = 0.0
    psi_dry: float = -1.0e4
    switch_tol: float = 1e-3        # dead band on the ponding/flux switch (relative); see step()
    kmean: str = "arithmetic"
    engine: str = "numba"           # "numba" (compiled, parallel over columns) or "numpy" (reference)
    tol_water: float = 1e-10        # converged when every cell's water residual over the step (m)
                                    # is below this ...
    tol_psi: float = 1e-7           # ... or max |dpsi| (m) is below this and the residual is
                                    # below 1000 * tol_water
    max_iter: int = 25
    max_dpsi: float = 5.0           # cap on one Newton update (m), for dry starts
    dt_min: float = 1e-3
    dt_max: float = 3600.0
    stats: dict = field(default_factory=lambda: {"steps": 0, "rejected": 0, "newton": 0,
                                                 "picard": 0})

    def __post_init__(self):
        z = np.asarray(self.z_faces, dtype="float64")
        self.dz = np.diff(z)                                   # (nz,)
        self.zc = 0.5 * (z[:-1] + z[1:])                       # cell centres (depth)
        self.dc = np.diff(self.zc)                             # centre-to-centre distances (nz-1,)
        self.nz = self.dz.size
        shape = (self.ncol, self.nz)
        self.bottom_head = np.broadcast_to(np.asarray(self.bottom_head, dtype="float64"),
                                           (self.ncol,)).copy()
        # soil parameters as full (ncol, nz) arrays, so any subset of columns can be taken
        self._params = {k: np.ascontiguousarray(np.broadcast_to(v, shape))
                        for k, v in vars(self.soil).items()
                        if k in ("theta_r", "theta_s", "alpha", "n", "Ks", "l", "h_e")}
        full = type(self.soil)(**self._params)
        self.soil = full

        def k_at(head, layer):
            h = np.broadcast_to(np.asarray(head, dtype="float64").reshape(-1, 1), shape)
            return full.K(np.array(h))[:, layer].copy()

        self._Kpond = k_at(self.pond_max, 0)
        self._Kdry = k_at(self.psi_dry, 0)
        self._Ktop = k_at(self.top_head, 0)
        self._Kbot = k_at(self.bottom_head, -1)
        if self.engine == "numba":
            gard = isinstance(full, Gardner)
            pr = self._params
            self._P = np.ascontiguousarray(np.stack([
                pr["theta_r"], pr["theta_s"], pr["alpha"],
                np.full(shape, 2.0) if gard else pr["n"], pr["Ks"],
                np.full(shape, 0.5) if gard else pr["l"],
                np.zeros(shape) if gard else pr["h_e"]]))
            self._model = 1 if gard else 0

    def _ctx(self, idx):
        """Soil and boundary values for the columns ``idx``."""
        soil = type(self.soil)(**{k: v[idx] for k, v in self._params.items()})
        return dict(soil=soil, Kpond=self._Kpond[idx], Kdry=self._Kdry[idx], Ktop=self._Ktop[idx],
                    Kbot=self._Kbot[idx], bhead=self.bottom_head[idx])

    # ---- face conductivity and its derivatives --------------------------------------------
    def _kface(self, Ka, Kb, dKa, dKb, upper_wins=None):
        if self.kmean == "arithmetic":
            return 0.5 * (Ka + Kb), 0.5 * dKa, 0.5 * dKb
        if self.kmean == "geometric":
            g = np.sqrt(Ka * Kb)
            safe = np.maximum(g, 1e-300)
            return g, 0.5 * Kb * dKa / safe, 0.5 * Ka * dKb / safe
        if self.kmean == "upstream":
            return (np.where(upper_wins, Ka, Kb), np.where(upper_wins, dKa, 0.0),
                    np.where(upper_wins, 0.0, dKb))
        raise ValueError(self.kmean)

    def _surface_flux(self, psi1, K1, dK1, psi_s, Ks_):
        """Downward flux through the surface face for a surface head psi_s, and d/dpsi1."""
        h = 0.5 * self.dz[0]
        Kf = 0.5 * (Ks_ + K1)
        grad = (psi1 - psi_s) / h - 1.0
        return -Kf * grad, -0.5 * dK1 * grad - Kf / h

    # ---- residual and Jacobian -------------------------------------------------------------
    def _assemble(self, psi, psi_n, th_n, dt, rain, sink, ctx, mode=None, picard=False):
        """Residual R (water per unit time in each cell, m/s), the tridiagonal Jacobian
        (sub, diag, super) and the boundary fluxes. dt: (n, 1)."""
        s = ctx["soil"]
        sw_n = th_n / s.theta_s
        th = s.theta(psi)
        C = s.capacity(psi)
        K = s.K(psi)
        dK = np.zeros_like(psi) if picard else s.dK(psi)
        sw = th / s.theta_s
        Ss = self.Ss
        dz = self.dz[None, :]

        # storage: mixed form. The stored water w = theta + Ss * S_w * psi is differenced directly
        # (w^{n+1} - w^n), so the step conserves exactly what storage() measures.
        R = dz * (th - th_n + Ss * (sw * psi - sw_n * psi_n)) / dt + sink * dz
        Jd = dz * (C + Ss * (sw + psi * C / s.theta_s)) / dt

        # interior faces (downward flux q between cell i above and i+1 below)
        pa, pb = psi[:, :-1], psi[:, 1:]
        grad = (pb - pa) / self.dc[None, :] - 1.0
        Kf, dKa, dKb = self._kface(K[:, :-1], K[:, 1:], dK[:, :-1], dK[:, 1:], upper_wins=grad < 0)
        q = -Kf * grad
        dq_da = -dKa * grad + Kf / self.dc[None, :]
        dq_db = -dKb * grad - Kf / self.dc[None, :]
        R[:, :-1] += q                                   # out of the upper cell
        R[:, 1:] -= q                                    # into the lower cell
        Jd[:, :-1] += dq_da
        Jd[:, 1:] -= dq_db
        sup = np.zeros_like(psi)
        sub = np.zeros_like(psi)
        sup[:, :-1] = dq_db
        sub[:, 1:] = -dq_da

        # top
        p1, K1, dK1 = psi[:, 0], K[:, 0], dK[:, 0]
        extra = {}
        if self.top == "head":
            q_top, dq_top = self._surface_flux(p1, K1, dK1, self.top_head, ctx["Ktop"])
            rain = q_top                                   # no runoff bookkeeping
        else:
            # The boundary type is fixed for the whole Newton solve (mode: 0 = rain flux,
            # 1 = ponded, surface held at pond_max, 2 = dry, surface held at psi_dry) and checked
            # after convergence in step(). Switching inside Newton makes it cycle between the two.
            q_cap, dq_cap = self._surface_flux(p1, K1, dK1, self.pond_max, ctx["Kpond"])
            q_dry, dq_dry = self._surface_flux(p1, K1, dK1, self.psi_dry, ctx["Kdry"])
            if mode is None:
                mode = np.where((rain > 0) & (rain > q_cap), 1,
                                np.where((rain < 0) & (rain < q_dry), 2, 0))
            q_top = np.where(mode == 1, q_cap, np.where(mode == 2, q_dry, rain))
            dq_top = np.where(mode == 1, dq_cap, np.where(mode == 2, dq_dry, 0.0))
            extra = dict(mode=mode, q_cap=q_cap, q_dry=q_dry)
        R[:, 0] -= q_top
        Jd[:, 0] -= dq_top

        # bottom
        pN, KN, dKN = psi[:, -1], K[:, -1], dK[:, -1]
        if self.bottom == "free":
            q_bot, dq_bot = KN, dKN
        elif self.bottom == "head":
            h = 0.5 * self.dz[-1]
            Kf = 0.5 * (KN + ctx["Kbot"])
            grad = (ctx["bhead"] - pN) / h - 1.0
            q_bot, dq_bot = -Kf * grad, -0.5 * dKN * grad + Kf / h
        elif self.bottom == "noflow":
            q_bot, dq_bot = np.zeros_like(pN), np.zeros_like(pN)
        else:
            raise ValueError(self.bottom)
        R[:, -1] += q_bot
        Jd[:, -1] += dq_bot
        fl = dict(q_top=q_top, q_bot=q_bot, runoff=np.maximum(rain - q_top, 0.0) * (rain > 0),
                  **extra)
        return R, sub, Jd, sup, fl

    def storage(self, psi, soil=None):
        """Water in each column (m): sum of dz * (theta + Ss * S_w * psi)."""
        soil = soil or self.soil
        th = soil.theta(psi)
        return (self.dz[None, :] * (th + self.Ss * th / soil.theta_s * psi)).sum(-1)

    # ---- one step for a set of columns -----------------------------------------------------
    def _solve(self, psi_n, th_n, dt, rain, sink, ctx, mode, picard, iters):
        """Newton (or Picard) iterations, each column judged on its own. Returns psi, ok (n,)."""
        psi = psi_n.copy()
        done = np.zeros(psi.shape[0], bool)
        bad = np.zeros(psi.shape[0], bool)
        for _ in range(iters):
            R, a, b, c, _ = self._assemble(psi, psi_n, th_n, dt, rain, sink, ctx, mode, picard)
            # a column whose residual is already below tol_water is accepted as it stands, before
            # any update: an update altered by the damping below would move it off the solution
            res = np.abs(R).max(-1) * dt[:, 0]
            done |= (res < self.tol_water) & ~bad
            if (done | bad).all():
                break
            d = thomas(a, b, c, -R)
            # an update that would carry a cell across saturation (psi = h_e, which is 0 without
            # air entry) from more than 0.1 mm below it goes halfway to saturation instead;
            # closer than that it may cross. With air entry (h_e < 0) the capacity and dK jump
            # at h_e, and Newton can cycle across the kink in either direction, so crossings
            # from above (a draining surface) are held the same way.
            he = ctx["soil"].h_e
            cross = (psi < he - 1e-4) & (psi + d > he)
            cross |= (he < 0.0) & (psi > he + 1e-4) & (psi + d < he)
            d = np.where(cross, 0.5 * (he - psi), d)
            big = np.abs(d).max(-1, keepdims=True)
            d = d * np.minimum(1.0, self.max_dpsi / np.maximum(big, 1e-300))
            d[done | bad] = 0.0
            psi = psi + d
            self.stats["newton"] += 1
            bad |= ~np.isfinite(psi).all(-1)
            psi[bad] = psi_n[bad]
            # a tiny undamped update with a small residual also counts as converged
            small = (np.abs(d).max(-1) < self.tol_psi) & (res < 1e3 * self.tol_water) & \
                    ~cross.any(-1) & (big[:, 0] <= self.max_dpsi)
            done |= small & ~bad
            if (done | bad).all():
                break
        return psi, done & ~bad

    def step(self, psi_n, dt, rain, sink, ctx):
        """One backward-Euler step for a set of columns, each with its own dt (n,).
        Returns (psi, ok (n,), fluxes). Columns that fail keep psi_n."""
        dt = np.asarray(dt, dtype="float64").reshape(-1, 1)
        th_n = ctx["soil"].theta(psi_n)
        n = psi_n.shape[0]
        mode = None
        if self.top != "head":
            mode = self._assemble(psi_n, psi_n, th_n, dt, rain, sink, ctx)[4]["mode"]
        psi = psi_n.copy()
        ok = np.zeros(n, bool)
        todo = np.arange(n)
        for _ in range(4):                                     # boundary-type passes
            sub = lambda a: a[todo]                            # noqa: E731
            cs = {k: (v[todo] if isinstance(v, np.ndarray) else v) for k, v in ctx.items()
                  if k != "soil"}
            cs["soil"] = type(ctx["soil"])(**{k: getattr(ctx["soil"], k)[todo]
                                              for k in self._params})
            m = None if mode is None else mode[todo]
            p, good = self._solve(sub(psi_n), sub(th_n), sub(dt), sub(rain), sub(sink), cs, m,
                                  False, self.max_iter)
            if (~good).any():                                  # Picard for the Newton failures
                f = ~good
                cf = {k: (v[f] if isinstance(v, np.ndarray) else v) for k, v in cs.items()
                      if k != "soil"}
                cf["soil"] = type(cs["soil"])(**{k: getattr(cs["soil"], k)[f] for k in self._params})
                pf, gf = self._solve(sub(psi_n)[f], sub(th_n)[f], sub(dt)[f], sub(rain)[f],
                                     sub(sink)[f], cf, None if m is None else m[f], True,
                                     4 * self.max_iter)
                p[f], good[f] = pf, gf
                self.stats["picard"] += int(gf.sum())
            psi[todo] = p
            ok[todo] = good
            if self.top == "head":
                break
            # check the boundary type against the converged state; redo the columns where wrong
            fl = self._assemble(psi, psi_n, th_n, dt, rain, sink, ctx, mode)[4]
            # A dead band of switch_tol (relative) stops a column whose surface sits exactly at
            # saturation, with rain equal to the infiltration capacity, from flipping between the
            # two types forever. Inside the band a ponded column may infiltrate up to switch_tol
            # more than the rain; the water balance still closes against the applied flux.
            tol = 1.0 + self.switch_tol
            want = mode.copy()
            want[(mode == 0) & (rain > 0) & (rain > tol * fl["q_cap"])] = 1
            want[(mode == 1) & (fl["q_cap"] > tol * rain)] = 0
            want[(mode == 0) & (rain < 0) & (rain < tol * fl["q_dry"])] = 2
            want[(mode == 2) & (fl["q_dry"] * tol < rain)] = 0
            wrong = np.flatnonzero((want != mode) & ok)
            if wrong.size == 0:
                break
            mode = want
            todo = wrong
            ok[todo] = False
        else:
            ok[todo] = False
        psi[~ok] = psi_n[~ok]
        fl = self._assemble(psi, psi_n, th_n, dt, rain, sink, ctx, mode)[4]
        return psi, ok, fl

    def run(self, psi0, t_edges, rain, sink=0.0, dt0=60.0, out_times=None, et=None, pet=None):
        """Integrate over piecewise-constant forcing. Every column keeps its own time step:
        a column that fails to converge retries at half length without holding the others back.

        t_edges: (nt+1,) times at which the forcing changes (s). rain: (ncol, nt) or (nt,) rates
        (m/s) on each interval. sink: (1/s), broadcast to (ncol, nz). out_times: times to save
        psi (default: every t_edge after the first; each must be a t_edge or lie between them).
        Returns dict with psi (nout, ncol, nz), times, and per-interval totals (m) per column:
        infiltration, runoff, drainage (out of the base), sink, storage_change, balance_error.

        et: an ETModel (src/models/root_uptake.py) and pet: (ncol, nt) or (nt,) potential ET
        (m/s) on each interval. The ET sink is evaluated from the state at the start of every
        step. With et, the totals also hold transpiration, soil_evaporation (below the surface)
        and surface_evaporation (taken at the surface, out of the rain or limited by the dry
        surface head); infiltration is then net of surface evaporation, and sink includes the
        root uptake and soil evaporation."""
        psi = np.array(np.broadcast_to(psi0, (self.ncol, self.nz)), dtype="float64")
        rain = np.asarray(rain, dtype="float64")
        if rain.ndim == 1:
            rain = np.broadcast_to(rain[None, :], (self.ncol, rain.size))
        sink = np.ascontiguousarray(np.broadcast_to(np.asarray(sink, dtype="float64"),
                                                    (self.ncol, self.nz)))
        t_edges = np.asarray(t_edges, dtype="float64")
        out_times = t_edges[1:] if out_times is None else np.asarray(out_times, dtype="float64")
        stops = np.unique(np.concatenate([t_edges, out_times]))
        nt = t_edges.size - 1
        tot = {k: np.zeros((self.ncol, nt)) for k in (
            "infiltration", "runoff", "drainage", "storage_change", "sink", "balance_error",
            "transpiration", "soil_evaporation", "surface_evaporation")}
        if et is None:
            prep = dict(kind=0, E=np.zeros((9, 1, self.nz)), ec=np.zeros((1, 2)),
                        par=np.zeros(8))
            pet = np.zeros((self.ncol, nt))
        else:
            from src.models.root_uptake import et_rates
            prep = et.prepare(self)
            pet = np.asarray(pet, dtype="float64")
            pet = np.broadcast_to(pet[None, :] if pet.ndim == 1 else pet, (self.ncol, nt))
        dtc = np.full(self.ncol, float(dt0))
        saved, oi, t = [], 0, t_edges[0]
        while oi < out_times.size and out_times[oi] <= t:
            saved.append(psi.copy()); oi += 1
        for t_next in stops[stops > t]:
            k = min(int(np.searchsorted(t_edges, t, side="right") - 1), nt - 1)
            r = np.ascontiguousarray(rain[:, k])
            span = t_next - t
            w0 = self.storage(psi)
            tc = np.zeros(self.ncol)                          # time reached within this interval
            acc = {key: np.zeros(self.ncol) for key in ("inf", "run", "dr", "sink", "tp", "es",
                                                         "esurf")}
            pk = np.ascontiguousarray(pet[:, k])
            if self.engine == "numba":
                st = np.zeros((self.ncol, 4), dtype=np.int64)
                status = np.zeros(self.ncol, dtype=np.int64)
                _numba_kernels()["advance"](
                    self._model, psi, float(span), dtc, r, sink, self._P, self.dz, self.dc,
                    float(self.Ss), 1 if self.top == "head" else 0, float(self.top_head),
                    self._Ktop, float(self.pond_max), self._Kpond, float(self.psi_dry), self._Kdry,
                    {"free": 0, "head": 1, "noflow": 2}[self.bottom], self.bottom_head, self._Kbot,
                    {"arithmetic": 0, "geometric": 1, "upstream": 2}[self.kmean],
                    float(self.tol_psi), float(self.tol_water), int(self.max_iter),
                    float(self.max_dpsi), float(self.dt_min), float(self.dt_max),
                    float(self.switch_tol), acc["inf"], acc["run"], acc["dr"], st, status,
                    int(prep["kind"]), prep["E"], prep["ec"], prep["par"], pk, acc["sink"],
                    acc["tp"], acc["es"], acc["esurf"])
                for key, col in (("steps", 0), ("rejected", 1), ("newton", 2), ("picard", 3)):
                    self.stats[key] += int(st[:, col].sum())
                if status.any():
                    c0 = int(np.flatnonzero(status)[0])
                    raise RuntimeError(f"time step below dt_min in column {c0} in the interval "
                                       f"starting at t = {t:.1f} s")
                tc[:] = span
            while True:
                act = np.flatnonzero(tc < span - 1e-9)
                if act.size == 0:
                    break
                h = np.minimum(dtc[act], span - tc[act])
                ctx = self._ctx(act)
                sk, ra = sink[act], r[act]
                if prep["kind"]:
                    s_et, esd, tp, es = et_rates(prep, ctx["soil"].theta(psi[act]), psi[act],
                                                 pk[act], h, idx=act)
                    sk, ra = sk + s_et, ra - esd
                else:
                    tp = es = np.zeros(act.size)
                new, ok, fl = self.step(psi[act], h, ra, sk, ctx)
                good, fail = act[ok], act[~ok]
                psi[good] = new[ok]
                tc[good] += h[ok]
                acc["inf"][good] += fl["q_top"][ok] * h[ok]
                acc["run"][good] += fl["runoff"][ok] * h[ok]
                acc["dr"][good] += fl["q_bot"][ok] * h[ok]
                acc["sink"][good] += (sk[ok] * self.dz[None, :]).sum(-1) * h[ok]
                acc["tp"][good] += tp[ok] * h[ok]
                acc["es"][good] += es[ok] * h[ok]
                acc["esurf"][good] += (r[good] - fl["q_top"][ok] - fl["runoff"][ok]) * h[ok]
                dtc[good] = np.minimum(self.dt_max, 1.5 * h[ok])
                dtc[fail] = 0.5 * h[~ok]
                self.stats["steps"] += int(ok.sum())
                self.stats["rejected"] += int((~ok).sum())
                if fail.size and dtc[fail].min() < self.dt_min:
                    c0 = fail[np.argmin(dtc[fail])]
                    raise RuntimeError(f"time step below dt_min in column {c0} at t = "
                                       f"{t + tc[c0]:.1f} s")
            dS = self.storage(psi) - w0
            tot["infiltration"][:, k] += acc["inf"]
            tot["runoff"][:, k] += acc["run"]
            tot["drainage"][:, k] += acc["dr"]
            tot["sink"][:, k] += acc["sink"]
            tot["transpiration"][:, k] += acc["tp"]
            tot["soil_evaporation"][:, k] += acc["es"]
            tot["surface_evaporation"][:, k] += acc["esurf"]
            tot["storage_change"][:, k] += dS
            tot["balance_error"][:, k] += dS - (acc["inf"] - acc["dr"] - acc["sink"])
            t = t_next
            while oi < out_times.size and out_times[oi] <= t + 1e-9:
                saved.append(psi.copy()); oi += 1
        return dict(psi=np.array(saved), times=out_times, **tot)


# --------------------------------------------------------------------------------------------
# compiled engine: the same algorithm, one column per thread (numba)
# --------------------------------------------------------------------------------------------
# The NumPy engine above is the reference; tests/test_richards1d.py requires the two to agree.
# In NumPy the tridiagonal sweep is a Python loop over depth, which dominates the cost when the
# columns step out of phase; compiled, each column runs its own adaptive loop in parallel.

_NB = {}


def _numba_kernels():
    if _NB:
        return _NB
    import numba as nb

    @nb.njit(cache=True, inline="always")
    def props(model, psi, tr, ts, al, n, ks, l, he, picard):
        if model == 0:                                      # van Genuchten-Mualem (Ippisch)
            m = 1.0 - 1.0 / n
            sc = (1.0 + (al * (-he)) ** n) ** (-m) if he < 0.0 else 1.0
            D = 1.0 - (1.0 - sc ** (1.0 / m)) ** m
            if psi < he:
                a = al * (-psi)
                x = a ** n
                se = (1.0 + x) ** (-m) / sc
                C = (ts - tr) * al * n * m * a ** (n - 1.0) * (1.0 + x) ** (-m - 1.0) / sc
            else:
                se = 1.0
                C = 0.0
            th = tr + (ts - tr) * se
            sk = min(se, 1.0)
            g = 1.0 - (sk * sc) ** (1.0 / m)
            f = (1.0 - g ** m) / D
            K = ks * sk ** l * f * f
            dK = 0.0
            if psi < he and not picard:
                u = min(sk * sc, SE_MAX)
                gc = 1.0 - u ** (1.0 / m)
                fc = 1.0 - gc ** m
                dkdse = ks / (D * D) * (l * max(sk, 1e-300) ** (l - 1.0) * fc * fc
                                        + 2.0 * sk ** l * fc * gc ** (m - 1.0)
                                        * u ** (1.0 / m - 1.0) * sc)
                dK = dkdse * C / (ts - tr)
        else:                                               # Gardner
            se = np.exp(al * min(psi, 0.0))
            th = tr + (ts - tr) * se
            C = (ts - tr) * al * se if psi < 0.0 else 0.0
            K = ks * se
            dK = al * K if (psi < 0.0 and not picard) else 0.0
        return th, C, K, dK

    @nb.njit(cache=True)
    def assemble(model, psi, psin, thn, dt, rain, sink, P, dz, dc, Ss, top, top_head, Ktop,
                 pond, Kpond, dry, Kdry, bottom, bhead, Kbot, kmean, mode, picard,
                 R, a, b, c, K, dK):
        nz = psi.size
        tr, ts, al, nn, ks, ll, he = P[0], P[1], P[2], P[3], P[4], P[5], P[6]
        for i in range(nz):
            th, C, Ki, dKi = props(model, psi[i], tr[i], ts[i], al[i], nn[i], ks[i], ll[i], he[i],
                                   picard)
            K[i] = Ki
            dK[i] = dKi
            sw = th / ts[i]
            swn = thn[i] / ts[i]
            R[i] = dz[i] * (th - thn[i] + Ss * (sw * psi[i] - swn * psin[i])) / dt + sink[i] * dz[i]
            b[i] = dz[i] * (C + Ss * (sw + psi[i] * C / ts[i])) / dt
            a[i] = 0.0
            c[i] = 0.0
        for i in range(nz - 1):
            grad = (psi[i + 1] - psi[i]) / dc[i] - 1.0
            if kmean == 0:
                Kf = 0.5 * (K[i] + K[i + 1]); dKa = 0.5 * dK[i]; dKb = 0.5 * dK[i + 1]
            elif kmean == 1:
                Kf = np.sqrt(K[i] * K[i + 1]); sf = max(Kf, 1e-300)
                dKa = 0.5 * K[i + 1] * dK[i] / sf; dKb = 0.5 * K[i] * dK[i + 1] / sf
            else:
                if grad < 0.0:
                    Kf = K[i]; dKa = dK[i]; dKb = 0.0
                else:
                    Kf = K[i + 1]; dKa = 0.0; dKb = dK[i + 1]
            q = -Kf * grad
            dqa = -dKa * grad + Kf / dc[i]
            dqb = -dKb * grad - Kf / dc[i]
            R[i] += q
            R[i + 1] -= q
            b[i] += dqa
            b[i + 1] -= dqb
            c[i] = dqb
            a[i + 1] = -dqa
        h = 0.5 * dz[0]
        # surface fluxes for the ponded and dry heads
        Kf = 0.5 * (Kpond + K[0]); g = (psi[0] - pond) / h - 1.0
        qcap = -Kf * g; dqcap = -0.5 * dK[0] * g - Kf / h
        Kf = 0.5 * (Kdry + K[0]); g = (psi[0] - dry) / h - 1.0
        qdry = -Kf * g; dqdry = -0.5 * dK[0] * g - Kf / h
        if top == 1:
            Kf = 0.5 * (Ktop + K[0]); g = (psi[0] - top_head) / h - 1.0
            qtop = -Kf * g; dqtop = -0.5 * dK[0] * g - Kf / h
            r_eff = qtop
        else:
            if mode == 1:
                qtop = qcap; dqtop = dqcap
            elif mode == 2:
                qtop = qdry; dqtop = dqdry
            else:
                qtop = rain; dqtop = 0.0
            r_eff = rain
        R[0] -= qtop
        b[0] -= dqtop
        hb = 0.5 * dz[nz - 1]
        if bottom == 0:
            qbot = K[nz - 1]; dqbot = dK[nz - 1]
        elif bottom == 1:
            Kf = 0.5 * (K[nz - 1] + Kbot); g = (bhead - psi[nz - 1]) / hb - 1.0
            qbot = -Kf * g; dqbot = -0.5 * dK[nz - 1] * g + Kf / hb
        else:
            qbot = 0.0; dqbot = 0.0
        R[nz - 1] += qbot
        b[nz - 1] += dqbot
        runoff = max(r_eff - qtop, 0.0) if r_eff > 0.0 else 0.0
        return qtop, qbot, runoff, qcap, qdry

    @nb.njit(cache=True)
    def thomas1(a, b, c, d, cp, dp, x):
        n = b.size
        cp[0] = c[0] / b[0]
        dp[0] = d[0] / b[0]
        for i in range(1, n):
            den = b[i] - a[i] * cp[i - 1]
            cp[i] = c[i] / den
            dp[i] = (d[i] - a[i] * dp[i - 1]) / den
        x[n - 1] = dp[n - 1]
        for i in range(n - 2, -1, -1):
            x[i] = dp[i] - cp[i] * x[i + 1]

    @nb.njit(cache=True)
    def solve(model, psin, thn, dt, rain, sink, P, dz, dc, Ss, top, top_head, Ktop, pond, Kpond,
              dry, Kdry, bottom, bhead, Kbot, kmean, mode, picard, iters, tol_psi, tol_water,
              max_dpsi, psi, W):
        R, a, b, c, K, dK, cp, dp, d, mR = W[0], W[1], W[2], W[3], W[4], W[5], W[6], W[7], W[8], W[9]
        nz = psi.size
        for i in range(nz):
            psi[i] = psin[i]
        nit = 0
        for _ in range(iters):
            assemble(model, psi, psin, thn, dt, rain, sink, P, dz, dc, Ss, top, top_head, Ktop,
                     pond, Kpond, dry, Kdry, bottom, bhead, Kbot, kmean, mode, picard, R, a, b, c, K, dK)
            rmax = 0.0
            for i in range(nz):
                rmax = max(rmax, abs(R[i]))
                mR[i] = -R[i]
            if rmax * dt < tol_water:                 # accepted as it stands, before any update
                return True, nit
            thomas1(a, b, c, mR, cp, dp, d)
            big = 0.0
            crossed = False
            for i in range(nz):
                he = P[6, i]                          # saturation head (h_e; 0 without air entry)
                if (psi[i] < he - 1e-4 and psi[i] + d[i] > he) or \
                        (he < 0.0 and psi[i] > he + 1e-4 and psi[i] + d[i] < he):
                    d[i] = 0.5 * (he - psi[i])
                    crossed = True
                big = max(big, abs(d[i]))
            sc = min(1.0, max_dpsi / max(big, 1e-300))
            dmax = 0.0
            finite = True
            for i in range(nz):
                psi[i] += d[i] * sc
                dmax = max(dmax, abs(d[i] * sc))
                if not np.isfinite(psi[i]):
                    finite = False
            nit += 1
            if not finite:
                return False, nit
            if dmax < tol_psi and rmax * dt < 1e3 * tol_water and not crossed and sc == 1.0:
                return True, nit
        return False, nit

    from src.models.root_uptake import et_column as _etc
    et_column = nb.njit(cache=True)(_etc)

    @nb.njit(cache=True, parallel=True)
    def advance(model, psi, span, dtc, rain, sink, P, dz, dc, Ss, top, top_head, Ktop, pond,
                Kpond, dry, Kdry, bottom, bhead, Kbot, kmean, tol_psi, tol_water, max_iter,
                max_dpsi, dt_min, dt_max, switch_tol, out_inf, out_run, out_dr, stats, status,
                etkind, E, ec, par, pet, out_sink, out_tp, out_es, out_esurf):
        ncol, nz = psi.shape
        for j in nb.prange(ncol):
            W = np.empty((10, nz))
            sk = np.empty(nz)
            jj = np.int64(0)
            if E.shape[1] > 1:
                jj = np.int64(j)
            Ej = E[:, jj]
            ecj = ec[jj]
            Pj = np.empty((P.shape[0], nz))
            for k in range(P.shape[0]):
                for i in range(nz):
                    Pj[k, i] = P[k, j, i]
            psin = psi[j].copy()
            thn = np.empty(nz)
            new = np.empty(nz)
            tc = 0.0
            dt = dtc[j]
            while tc < span - 1e-9:
                h = min(dt, span - tc)
                for i in range(nz):
                    thn[i] = props(model, psin[i], Pj[0, i], Pj[1, i], Pj[2, i], Pj[3, i],
                                   Pj[4, i], Pj[5, i], Pj[6, i], True)[0]
                # evapotranspiration sink from the state at the start of the step
                esd, tp, es = et_column(etkind, thn, psin, pet[j], h, Ej, ecj, par, sk)
                for i in range(nz):
                    sk[i] += sink[j, i]
                r = rain[j] - esd
                # initial boundary type from the state at the start of the step
                q = assemble(model, psin, psin, thn, h, r, sk, Pj, dz, dc, Ss, top,
                             top_head, Ktop[j], pond, Kpond[j], dry, Kdry[j], bottom, bhead[j],
                             Kbot[j], kmean, 0, False, W[0], W[1], W[2], W[3], W[4], W[5])
                mode = 1 if (r > 0.0 and r > q[3]) else (2 if (r < 0.0 and r < q[4]) else 0)
                ok = False
                for _p in range(4):
                    good, nit = solve(model, psin, thn, h, r, sk, Pj, dz, dc, Ss, top,
                                      top_head, Ktop[j], pond, Kpond[j], dry, Kdry[j], bottom,
                                      bhead[j], Kbot[j], kmean, mode, False, max_iter, tol_psi,
                                      tol_water, max_dpsi, new, W)
                    stats[j, 2] += nit
                    if not good:
                        good, nit = solve(model, psin, thn, h, r, sk, Pj, dz, dc, Ss, top,
                                          top_head, Ktop[j], pond, Kpond[j], dry, Kdry[j],
                                          bottom, bhead[j], Kbot[j], kmean, mode, True,
                                          4 * max_iter, tol_psi, tol_water, max_dpsi, new, W)
                        stats[j, 2] += nit
                        if good:
                            stats[j, 3] += 1
                    if not good:
                        break
                    q = assemble(model, new, psin, thn, h, r, sk, Pj, dz, dc, Ss, top,
                                 top_head, Ktop[j], pond, Kpond[j], dry, Kdry[j], bottom, bhead[j],
                                 Kbot[j], kmean, mode, False, W[0], W[1], W[2], W[3], W[4], W[5])
                    if top == 1:
                        ok = True
                        break
                    want = mode
                    tol = 1.0 + switch_tol
                    if mode == 0 and r > 0.0 and r > tol * q[3]:
                        want = 1
                    elif mode == 1 and q[3] > tol * r:
                        want = 0
                    elif mode == 0 and r < 0.0 and r < tol * q[4]:
                        want = 2
                    elif mode == 2 and q[4] * tol < r:
                        want = 0
                    if want == mode:
                        ok = True
                        break
                    mode = want
                if ok:
                    for i in range(nz):
                        psin[i] = new[i]
                    out_inf[j] += q[0] * h
                    out_run[j] += q[2] * h
                    out_dr[j] += q[1] * h
                    tot = 0.0
                    for i in range(nz):
                        tot += sk[i] * dz[i]
                    out_sink[j] += tot * h
                    out_tp[j] += tp * h
                    out_es[j] += es * h
                    out_esurf[j] += (rain[j] - q[0] - q[2]) * h
                    tc += h
                    dt = min(dt_max, 1.5 * h)
                    stats[j, 0] += 1
                else:
                    stats[j, 1] += 1
                    dt = 0.5 * h
                    if dt < dt_min:
                        status[j] = 1
                        break
            for i in range(nz):
                psi[j, i] = psin[i]
            dtc[j] = dt

    _NB["advance"] = advance
    return _NB
