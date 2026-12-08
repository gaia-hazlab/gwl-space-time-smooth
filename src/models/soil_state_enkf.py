"""Ensemble Kalman filter for the soil state: root-zone storage and water-table depth.

The forecast model is the single owner chosen in #309 (option a): ``forecast.snow_step`` for snow
and ``water_budget.water_budget_step`` for the root zone and water table, stepped at ``dt_days``
(one day by default; one hour for the hourly runs, ``docs/hourly_step.md``). The step is fixed when
the filter is built, because the budget constants are per step; ``forecast`` refuses another one.
The ensemble comes from perturbed forcing (precipitation, temperature, PET), spatially correlated
on a coarse grid and AR(1) in time; from perturbed model parameters (field capacity, drainage time,
specific yield), fixed in time and correlated over a shorter scale; and from a spread in the initial
water-table depth. Forcing noise alone gives no spread on dry days: every member drains to the same
field capacity within days, and the filter then ignores the data (panel review, 2026-12-03). The
parameter fields keep members apart between storms.

After each step the caller assimilates whatever observations fall in it, one at a time, with the
serial square-root filter of Whitaker & Hamill (2002) and Gaspari-Cohn localization. Observation
operators are linear in the state:

  - ``theta``: mean root-zone theta (S / z) over a set of cells. A station uses one cell; a SMAP
    pixel uses every cell in its footprint.
  - ``wt_depth``: water-table depth below land surface (wt0 - h) at one cell.

Both variables sit in one state vector, so a well can move theta and a soil-moisture sensor could
move the water table, through the ensemble cross-covariance. ``update_vars`` restricts that. By
default soil-moisture observations (in situ, SMAP) update the root zone only: with 16-32 members the
theta-h correlation is mostly sampling noise, and the observations are rescaled anomalies that carry
no information on the water-table level. Wells update both.

What this filter does NOT solve, stated so it is not mistaken for solved:
  - Observation bias. Point sensors, SMAP (0-5 cm) and wells each see a different quantity from the
    model's 1 m bucket and its baseline water table. They are rescaled to the open-loop model's
    mean and standard deviation per site before assimilation (``rescale_to_model``), so the
    filter corrects anomalies, not climatology. That is the standard practice in land DA, and it
    means the analysis inherits the model's climatology.
  - SMAP sees the top 5 cm; the state is a 1 m bucket. The mismatch is absorbed in R, not modelled.
  - The well datum and screen depth (#9, #284) are bypassed by assimilating depth-to-water
    anomalies, not heads.
  - No parameter estimation. Field capacity, drainage time and specific yield are perturbed per
    member to carry their uncertainty, but they are not in the state vector and observations do not
    update them.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from src.models.forecast import snow_step
from src.models.water_budget import BudgetConstants, water_budget_step


# --------------------------------------------------------------------------------------------------
# Ensemble generation
# --------------------------------------------------------------------------------------------------

@dataclass
class PerturbationSpec:
    """Forcing perturbations. Defaults are nominal and stated as such, not tuned."""
    precip_log_sigma: float = 0.3      # multiplicative, lognormal, mean-preserving
    tmean_sigma_c: float = 1.0         # additive
    pet_rel_sigma: float = 0.15        # multiplicative, lognormal, mean-preserving
    tau_days: float = 3.0              # AR(1) memory of every perturbation field, in days
    coarse_m: float = 25_000.0         # spatial correlation scale of the perturbation fields
    wt0_sigma_m: float = 1.0           # initial spread of the water-table depth
    # Parameter perturbations: drawn once per member, fixed in time, correlated over param_coarse_m.
    # Nominal, not calibrated. Zero turns one off. They use their own random stream, so the forcing
    # noise is the same with or without them.
    theta_fc_sigma: float = 0.03       # additive, field capacity in m3/m3
    drain_tau_log_sigma: float = 0.5   # multiplicative, lognormal, drainage e-folding time
    sy_log_sigma: float = 0.3          # multiplicative, lognormal, specific yield
    param_coarse_m: float = 10_000.0
    seed: int = 0


class CorrelatedNoise:
    """N(0, 1) fields of shape (n_members, ny, nx), correlated over ``coarse_m`` and AR(1) in time."""

    def __init__(self, n_members, shape, res_m, coarse_m, tau_days, rng, dt_days=1.0):
        self.shape = tuple(shape)
        self.cshape = tuple(max(2, int(np.ceil(n * res_m / coarse_m)) + 1) for n in shape)
        self.phi = float(np.exp(-dt_days / max(tau_days, 1e-6)))
        self.rng = rng
        self.state = rng.standard_normal((n_members, *self.cshape))
        self.Ay, self.Ax = (_hat_matrix(n, c) for n, c in zip(self.shape, self.cshape))

    def field(self):
        """The current nodes interpolated to the grid, without advancing in time."""
        return self.Ay @ (self.state @ self.Ax.T)

    def advance(self):
        """One AR(1) step of the coarse nodes, without interpolating to the grid."""
        self.state = self.phi * self.state + np.sqrt(1 - self.phi ** 2) * \
            self.rng.standard_normal(self.state.shape)

    def step(self):
        self.advance()
        # separable linear interpolation, (m, cy, cx) -> (m, ny, nx), as two matrix products
        return self.Ay @ (self.state @ self.Ax.T)


def _hat_matrix(n, c):
    """(n, c) linear-interpolation weights from c evenly spaced nodes onto n points, each row scaled
    so that independent N(0, 1) nodes give unit variance at every point (interpolation alone
    would shrink it between nodes)."""
    pos = np.linspace(0, c - 1, n)
    i0 = np.clip(np.floor(pos).astype(int), 0, c - 2)
    w1 = pos - i0
    A = np.zeros((n, c))
    A[np.arange(n), i0] = 1 - w1
    A[np.arange(n), i0 + 1] += w1
    return A / np.sqrt((A ** 2).sum(axis=1, keepdims=True))


class ForcingPerturber:
    """Turns one step of deterministic forcing into ``n_members`` perturbed copies.

    The noise fields are AR(1) in time with coefficient exp(-noise_dt_days / tau_days), where
    ``noise_dt_days`` is the model time between two draws. ``advance=False`` reuses the last draw:
    an hourly run that draws once per day (``noise_dt_days=1``) and holds the draw for 24 steps
    gives every member exactly the multiplicative precipitation factor, temperature offset and PET
    factor that a daily run with the same seed gives it on that day."""

    def __init__(self, n_members, shape, res_m, spec: PerturbationSpec, rng, noise_dt_days=1.0,
                 hold=True):
        mk = lambda: CorrelatedNoise(n_members, shape, res_m, spec.coarse_m, spec.tau_days, rng,
                                     dt_days=noise_dt_days)
        self.p, self.t, self.e = mk(), mk(), mk()
        self.spec = spec
        self.hold = hold               # keep the draw for advance=False (three member-size fields)
        self._draw = None

    def skip(self, n_draws):
        """Advance the noise by ``n_draws`` draws without making fields: after it, the next call
        gives what call number ``n_draws + 1`` would have given. A restart from a checkpoint uses
        it to continue the noise of the run that wrote the checkpoint."""
        for _ in range(int(n_draws)):
            self.p.advance()
            self.t.advance()
            self.e.advance()
        self._draw = None

    def __call__(self, precip, tmean, pet, advance=True):
        s = self.spec
        sp, se = s.precip_log_sigma, s.pet_rel_sigma
        if advance or self._draw is None:
            if not advance and not self.hold:
                raise ValueError("advance=False needs a perturber built with hold=True")
            # same draws, in the same order, as one call per day always made
            draw = (np.exp(sp * self.p.step() - 0.5 * sp ** 2),
                    s.tmean_sigma_c * self.t.step(),
                    np.exp(se * self.e.step() - 0.5 * se ** 2))
            self._draw = draw if self.hold else None
        else:
            draw = self._draw
        fp, dt, fe = draw
        return precip[None] * fp, tmean[None] + dt, pet[None] * fe


# --------------------------------------------------------------------------------------------------
# Observations
# --------------------------------------------------------------------------------------------------

@dataclass
class Obs:
    """One observation on one day. ``cells`` are flat indices into the (ny, nx) grid."""
    kind: str                  # 'insitu', 'smap', 'well' -- for bookkeeping and per-kind settings
    var: str                   # 'theta' or 'wt_depth'
    value: float
    sigma: float               # observation-error standard deviation, in the units of ``var``
    cells: np.ndarray
    x: float                   # EPSG:5070 metres, for localization
    y: float
    site: str = ""


def gaspari_cohn(r_over_c):
    """Gaspari & Cohn (1999) fifth-order compact taper; zero beyond 2c."""
    r = np.abs(np.asarray(r_over_c, dtype="float64"))
    w = np.zeros_like(r)
    a = r <= 1
    b = (r > 1) & (r < 2)
    ra = r[a]
    w[a] = -0.25 * ra**5 + 0.5 * ra**4 + 0.625 * ra**3 - 5 / 3 * ra**2 + 1
    rb = r[b]
    w[b] = rb**5 / 12 - 0.5 * rb**4 + 0.625 * rb**3 + 5 / 3 * rb**2 - 5 * rb + 4 - 2 / (3 * rb)
    return w


def rescale_to_model(obs, model, fit=None):
    """Match an observation series' mean and std to the model's at the same site and times.

    ``obs`` and ``model`` are aligned 1-D arrays (NaN where missing). Returns the rescaled
    observations and the scale factor applied to anomalies (model std / obs std), which also
    scales the observation-error sigma. ``fit`` (boolean, same length) restricts the values the
    mean and std are estimated from; the result is applied to every value. Fewer than 5
    overlapping values: returns NaNs.
    """
    obs = np.asarray(obs, float)
    model = np.asarray(model, float)
    ok = np.isfinite(obs) & np.isfinite(model)
    if fit is not None:
        ok &= np.asarray(fit, bool)
    if ok.sum() < 5:
        return np.full_like(obs, np.nan), np.nan
    so, sm = obs[ok].std(), model[ok].std()
    k = sm / so if so > 0 else 0.0
    return model[ok].mean() + k * (obs - obs[ok].mean()), k


# --------------------------------------------------------------------------------------------------
# The filter
# --------------------------------------------------------------------------------------------------

@dataclass
class FilterConfig:
    n_members: int = 32
    loc_c_m: dict = field(default_factory=lambda: {"insitu": 15_000.0, "smap": 10_000.0,
                                                   "well": 5_000.0})
    update_vars: dict = field(default_factory=lambda: {"insitu": ("S",), "smap": ("S",),
                                                       "well": ("S", "h")})
    rtps_alpha: float = 0.5           # relaxation to prior spread (Whitaker & Hamill 2012)
    gross_error_k: float = 5.0


class SoilStateEnKF:
    """Holds the ensemble state on a (ny, nx) grid and advances / updates it one step at a time.

    ``consts`` comes from ``water_budget.budget_constants`` for the (ny, nx) grid; every field must
    broadcast against (n_members, ny, nx). ``valid`` masks cells that carry a state.

    ``dt_days`` is the step ``consts`` were built for (``budget_constants(..., dt_days=...)``): the
    per-step drainage, recession and capillary rates live in the constants and cannot be read back
    from them, so the step is stated here and ``forecast`` checks it. ``noise_dt_days`` is the model
    time between two draws of the forcing noise; ``None`` means one draw per step. It must be a
    whole number of steps. An hourly run with ``noise_dt_days=1`` draws on its 1st, 25th, 49th ...
    step, so a run that starts at a day boundary shares the daily run's noise.
    """

    def __init__(self, consts: BudgetConstants, valid, res_m, x0, y0, cfg: FilterConfig,
                 spec: PerturbationSpec, snow_params=None, dt_days=1.0, noise_dt_days=None):
        self.dt_days = float(dt_days)
        if not np.isfinite(self.dt_days) or self.dt_days <= 0:
            raise ValueError("dt_days must be a positive number of days")
        noise_dt = self.dt_days if noise_dt_days is None else float(noise_dt_days)
        self.steps_per_draw = int(round(noise_dt / self.dt_days))
        if self.steps_per_draw < 1 or abs(self.steps_per_draw * self.dt_days - noise_dt) > 1e-9:
            raise ValueError(f"noise_dt_days={noise_dt} is not a whole number of {self.dt_days}-day "
                             "steps")
        self.n_steps = 0
        self.c, self.cfg, self.spec = consts, cfg, spec
        self.valid = np.asarray(valid, bool)
        self.shape = self.valid.shape
        self.res = float(res_m)
        self.x0, self.y0 = float(x0), float(y0)       # centre of cell (0, 0); y decreases with row
        self.rng = np.random.default_rng(spec.seed)
        n = cfg.n_members
        self.params = self._member_params(consts, spec, n)
        # each member starts at its own field capacity, so S has an initial spread
        self.S = self.params["Sfc"].copy()
        self.h = spec.wt0_sigma_m * self.rng.standard_normal((n, 1, 1)) * np.ones(self.shape)
        self.swe = np.zeros((n, *self.shape))
        self.perturb = ForcingPerturber(n, self.shape, self.res, spec, self.rng,
                                        noise_dt_days=noise_dt, hold=self.steps_per_draw > 1)
        self.snow_params = snow_params or {}
        self.z = float(np.asarray(consts.z))
        import os
        self.n_threads = int(os.environ.get("SOIL_STATE_THREADS", min(16, os.cpu_count() or 1)))
        self._fill_invalid()

    def _member_params(self, c, spec, n):
        """Per-member (n, ny, nx) field capacity, drainage fraction, specific yield and groundwater
        recession. With every sigma at zero these equal the shared constants."""
        rng = np.random.default_rng([spec.seed, 1])
        shp = (n, *self.shape)

        def z():
            return CorrelatedNoise(n, self.shape, self.res, spec.param_coarse_m, 1.0, rng).field()

        Swp = np.broadcast_to(c.Swp, self.shape)[None]
        Ssat = np.broadcast_to(c.Ssat, self.shape)[None]
        Sfc = np.broadcast_to(c.Sfc, shp).astype("float64")
        if spec.theta_fc_sigma > 0:
            margin = 0.01 * c.z
            Sfc = np.clip(Sfc + spec.theta_fc_sigma * c.z * z(), Swp + margin, Ssat - margin)
        drain = np.broadcast_to(np.asarray(c.drain_step, float), shp).astype("float64")
        if spec.drain_tau_log_sigma > 0:
            m = np.exp(spec.drain_tau_log_sigma * z())          # tau -> tau * m
            drain = 1.0 - (1.0 - drain) ** (1.0 / m)           # 1 - exp(-dt / (tau m))
        sy0 = float(c.specific_yield)
        sy = np.full(shp, sy0)
        if spec.sy_log_sigma > 0:
            sy = np.clip(sy0 * np.exp(spec.sy_log_sigma * z() - 0.5 * spec.sy_log_sigma ** 2),
                         0.02, 0.45)
        # the recession is anchored so the baseline table is a steady state at R_ref; it scales as
        # 1/S_y, so rescale it with each member's S_y to keep that anchor
        gw = np.clip(np.broadcast_to(np.asarray(c.gw_recess, float), shp) * (sy0 / sy), 0.0, 1.0)
        return {"Sfc": Sfc, "drain_step": drain, "specific_yield": sy, "gw_recess": gw}

    def _consts(self, ix):
        """The budget constants for the members ``ix`` (cached: the thread chunks do not change)."""
        from dataclasses import replace
        key = tuple(int(i) for i in ix)
        cache = self.__dict__.setdefault("_consts_cache", {})
        if key not in cache:
            cache[key] = replace(self.c, **{k: v[ix] for k, v in self.params.items()})
        return cache[key]

    # ---- forecast ---------------------------------------------------------------------------------
    def forecast(self, precip, tmean, pet, dt_days=None, keep_fluxes=()):
        """Advance every member one step. Members are independent, so they run in threads (NumPy
        releases the GIL on large arrays); the result does not depend on the thread count.

        ``precip`` and ``pet`` are mm per step, ``tmean`` the step's mean temperature (deg C).
        ``dt_days`` defaults to the filter's step; any other value raises, because the budget
        constants were built for that step.

        ``keep_fluxes`` names fluxes of :func:`water_budget_step` (e.g. "runoff", "baseflow"), plus
        "liquid" (rain and melt reaching the soil), to keep for this step in ``self.fluxes`` as
        arrays of shape (n_members, ny, nx), in mm per step. Empty by default: nothing is kept."""
        if dt_days is None:
            dt_days = self.dt_days
        elif abs(float(dt_days) - self.dt_days) > 1e-12:
            raise ValueError(f"forecast(dt_days={dt_days}) on a filter built for "
                             f"dt_days={self.dt_days}: rebuild the budget constants for that step")
        advance = self.n_steps % self.steps_per_draw == 0
        self.n_steps += 1
        p, t, e = self.perturb(precip, tmean, pet, advance=advance)
        n = self.cfg.n_members
        k = max(1, min(self.n_threads, n))
        chunks = np.array_split(np.arange(n), k)
        self.fluxes = {name: np.empty((n,) + self.shape, dtype="float32") for name in keep_fluxes}

        def one(ix):
            liq, swe = snow_step(self.swe[ix], p[ix], t[ix], dt_days, **self.snow_params)
            S, h, fl = water_budget_step(self.S[ix], self.h[ix], liq, e[ix], self._consts(ix))
            self.swe[ix], self.S[ix], self.h[ix] = swe, S, h
            for name in keep_fluxes:
                self.fluxes[name][ix] = liq if name == "liquid" else fl[name]

        if k == 1:
            one(chunks[0])
        else:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(k) as ex:
                list(ex.map(one, chunks))
        self._fill_invalid()

    def _fill_invalid(self):
        self.S[:, ~self.valid] = np.nan
        self.h[:, ~self.valid] = np.nan

    # ---- diagnostics ------------------------------------------------------------------------------
    @property
    def theta(self):
        return self.S / self.z

    @property
    def wt_depth(self):
        return np.broadcast_to(self.c.wt0, self.shape)[None] - self.h

    def predict(self, ob: Obs):
        """H(x) for every member, shape (n_members,)."""
        flat = (self.theta if ob.var == "theta" else self.wt_depth).reshape(self.cfg.n_members, -1)
        return np.nanmean(flat[:, ob.cells], axis=1)

    # ---- analysis ---------------------------------------------------------------------------------
    def _window(self, x, y, c):
        """Row/col slices of cells within 2c of (x, y), and their Gaspari-Cohn weights."""
        r = int(np.ceil(2 * c / self.res))
        col = int(round((x - self.x0) / self.res))
        row = int(round((self.y0 - y) / self.res))
        r0, r1 = max(row - r, 0), min(row + r + 1, self.shape[0])
        c0, c1 = max(col - r, 0), min(col + r + 1, self.shape[1])
        if r0 >= r1 or c0 >= c1:
            return None
        yy = self.y0 - self.res * np.arange(r0, r1)
        xx = self.x0 + self.res * np.arange(c0, c1)
        d = np.hypot(xx[None, :] - x, yy[:, None] - y)
        return (slice(r0, r1), slice(c0, c1)), gaspari_cohn(d / c)

    def assimilate(self, obs_list):
        """Serial EnSRF over the day's observations. Returns one diagnostic dict per observation."""
        n = self.cfg.n_members
        prior_sd = {"S": np.nanstd(self.S, axis=0), "h": np.nanstd(self.h, axis=0)}
        out = []
        for ob in obs_list:
            ye = self.predict(ob)
            if not np.all(np.isfinite(ye)):
                out.append(dict(site=ob.site, kind=ob.kind, used=False, reason="no state"))
                continue
            ybar = ye.mean()
            yp = ye - ybar
            var_y = yp @ yp / (n - 1)
            R = ob.sigma ** 2
            innov = ob.value - ybar
            if self.cfg.gross_error_k > 0 and abs(innov) > self.cfg.gross_error_k * np.sqrt(var_y + R):
                out.append(dict(site=ob.site, kind=ob.kind, used=False, reason="gross error",
                                innov=innov, var_y=var_y, R=R))
                continue
            win = self._window(ob.x, ob.y, self.cfg.loc_c_m[ob.kind])
            if win is None:
                out.append(dict(site=ob.site, kind=ob.kind, used=False, reason="off grid"))
                continue
            (rs, cs), rho = win
            alpha = 1.0 / (1.0 + np.sqrt(R / (var_y + R)))
            for name in self.cfg.update_vars[ob.kind]:
                X = getattr(self, name)[:, rs, cs]
                xbar = X.mean(axis=0)
                Xp = X - xbar
                cov = np.tensordot(yp, Xp, axes=(0, 0)) / (n - 1)
                K = rho * cov / (var_y + R)
                K = np.where(np.isfinite(K), K, 0.0)
                X_new = (xbar + K * innov)[None] + Xp - alpha * K[None] * yp[:, None, None]
                getattr(self, name)[:, rs, cs] = X_new
            self._clip()
            out.append(dict(site=ob.site, kind=ob.kind, used=True, innov=innov, var_y=var_y, R=R,
                            ybar=ybar))
        if any(o["used"] for o in out):
            self._rtps(prior_sd)
            self._clip()
        return out

    def _rtps(self, prior_sd):
        a = self.cfg.rtps_alpha
        if a <= 0:
            return
        for name in ("S", "h"):
            X = getattr(self, name)
            mean = np.nanmean(X, axis=0)
            sd_a = np.nanstd(X, axis=0)
            with np.errstate(invalid="ignore", divide="ignore"):
                f = np.where(sd_a > 0, a * (prior_sd[name] - sd_a) / sd_a + 1.0, 1.0)
            setattr(self, name, mean[None] + f[None] * (X - mean[None]))

    def _clip(self):
        Swp = np.broadcast_to(self.c.Swp, self.shape)[None]
        Ssat = np.broadcast_to(self.c.Ssat, self.shape)[None]
        self.S = np.clip(self.S, Swp, Ssat)
        # the table may not rise above the land surface: wt_depth = wt0 - h >= 0
        wt0 = np.broadcast_to(self.c.wt0, self.shape)[None]
        self.h = np.minimum(self.h, wt0)
        self._fill_invalid()
