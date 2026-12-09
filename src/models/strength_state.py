"""Member-wise strength and disturbance states: a synthetic transition library (#190a).

Three slow states change the strength and stiffness of the near surface after an event, and each
recovers on its own clock (docs/twin/03c-memory-disturbance.qmd at b30dcf2, lines 60-83):

- **Coseismic damage D**, the fractional shear-velocity deficit after shaking. It heals roughly
  linearly in log time, from days to years (03c:67, 03c:72-74; Illien et al. 2025, Wang et al.
  2021). It is carried as a bank of K relaxation modes with log-spaced times between tau_min and
  tau_max (Snieder et al. 2017). Each mode decays as exp(-dt/tau_j), so the recursion is Markov;
  an event spreads its jump evenly over the modes, and the sum then follows the analytic curve

      R(t) = [E1(t/tau_max) - E1(t/tau_min)] / ln(tau_max/tau_min),

  which falls linearly in ln t between tau_min and tau_max, with slope -1/ln(tau_max/tau_min).
- **Root cohesion after a fire.** It is not a relaxation toward equilibrium. Roots of killed trees
  rot while new roots grow, so root strength keeps falling for years and reaches its minimum about
  3-10 years after stand death, then recovers (Sidle 1992, as cited in the 2026-10-08 physics audit,
  docs/reviews/2026-10-08-physics-backlog-audit/issues/landslide-flood.md, #134). The curve used
  here has that shape: the dead-root share decays as exp(-t/tau_decay) and regrowth is a logistic
  in t. It is a curve of Sidle's kind, not his equation.
- **Water repellency after a fire**, a fractional cut in infiltration that recovers as
  exp(-t/tau_rep). 03c:68 gives ~2-4 (up to ~6) years for the hydrophobic layer; the audit of #122
  gives 1-4 years.

Root cohesion and repellency run on opposite trajectories and different clocks, so they are two
states, as the #122 audit asks.

**Priors.** Each member draws its own parameters from ``StrengthPriors``:

| parameter | prior | source |
|---|---|---|
| pre-fire root cohesion c0 | log-uniform 2-25 kPa | Schmidt et al. 2001, PNW conifer forest, via the #134 audit |
| dead-root decay time | log-uniform 1-2.5 yr | placeholder, set so the minimum falls 3-10 yr after the fire |
| regrowth half time | log-uniform 10-15 yr | placeholder, same reason |
| regrowth width | log-uniform 1.5-3 yr | placeholder, same reason |
| repellency e-folding time | log-uniform 0.5-1.8 yr | placeholder, set so 95 % of the cut is gone by 1.5-6 yr (03c:68) |
| largest repellency cut | uniform 0.3-0.9 | placeholder; 03c gives no magnitude |
| tau_min | log-uniform 1-10 days | placeholder bracketing "days" in 03c:67 |
| tau_max | log-uniform 3-10 years | placeholder bracketing "years" in 03c:67 |
| earthquake jump | log-normal, median 0.01, log-sd 0.7 | placeholder; 03c gives no magnitude |

Where the chapter gives no number the default is a placeholder, and the table says so. The root
placeholders are also set so that the post-fire minimum stays under 7 kPa, the upper end of the
clearcut range in the same audit (1-7 kPa, Schmidt et al. 2001). Stand-replacing members fall
below its 1 kPa lower end, because nothing here represents understory roots. tau_max starts at 3
years so that tau_max/tau_min >= 100 for every member and the log-linear stretch
[10 tau_min, 0.1 tau_max] is never empty.

**Firewall (#145).** D is slow damage and healing. It may change Vs and dv/v; it is not an input
to seconds-scale liquefaction triggering. ``check_trigger_inputs`` raises ``FirewallError`` if a
triggering calculation is handed any damage-state variable.

**What this is not.** It conditions nothing on data. Conditioning D and the disturbance states on
dv/v is #190b, blocked by #198, #162, #169 and #188, and the roadmap
(docs/probabilistic-nowcast-forecast-roadmap.md, Phase 4) says no particle machinery before #198
lands. The earthquake jump is an amplitude, not a function of PGV; mapping ShakeMap to a jump is
#121. A repeat fire restarts the clocks and drops what is left of the earlier fire. Reduced
infiltration matters for runoff-generated debris flows, and the twin's bucket has no Hortonian
runoff (#132), so in year one a repellency cut can raise FS rather than lower it (#134 audit).

Units: time in days, cohesion in Pa. State arrays are (n_members, *grid_shape); member k keeps its
parameters and its history through every step and event.

Produced with AI assistance (Claude Code).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.special import exp1

YEAR = 365.25                       # days

# Damage-state names that must never reach liquefaction triggering (#145).
DAMAGE_STATE_NAMES = frozenset({"D", "damage", "damage_modes", "stiffness_loss", "velocity_deficit"})


class FirewallError(ValueError):
    """A damage or healing state was passed to a liquefaction-triggering calculation (#145)."""


def check_trigger_inputs(names):
    """Raise FirewallError if any of ``names`` is a damage-state variable. Call it at the entry of
    any liquefaction-triggering calculation with the names of the inputs it receives."""
    bad = sorted(set(names) & DAMAGE_STATE_NAMES)
    if bad:
        raise FirewallError(f"damage/healing state {bad} may not feed liquefaction triggering (#145)")


def snieder_relaxation(t_days, tau_min, tau_max):
    """Analytic relaxation R(t) for a 1/tau density of relaxation times on [tau_min, tau_max]
    (Snieder et al. 2017). R(0) = 1. Arrays broadcast."""
    t = np.asarray(t_days, dtype="float64")
    tmin = np.asarray(tau_min, dtype="float64")
    tmax = np.asarray(tau_max, dtype="float64")
    with np.errstate(divide="ignore", invalid="ignore"):
        r = (exp1(t / tmax) - exp1(t / tmin)) / np.log(tmax / tmin)
    return np.where(t <= 0.0, 1.0, r)


def _logistic(x):
    return 0.5 * (1.0 + np.tanh(0.5 * x))


def root_multiplier(t_since_fire, severity, decay_tau, regrow_half, regrow_width):
    """Root cohesion after a fire as a fraction of its pre-fire value.

    m = (1 - s) + s * min(1, exp(-t/decay_tau) + g(t)), with g a logistic regrowth scaled so that
    g(0) = 0 and g(inf) = 1. s is the killed fraction (burn severity, 0-1). t = inf (no fire) gives
    m = 1. Times in days."""
    t = np.asarray(t_since_fire, dtype="float64")
    s = np.asarray(severity, dtype="float64")
    burned = np.isfinite(t)
    tt = np.where(burned, t, 0.0)
    g0 = _logistic(-regrow_half / regrow_width)
    g = (_logistic((tt - regrow_half) / regrow_width) - g0) / (1.0 - g0)
    dead_and_new = np.minimum(1.0, np.exp(-tt / decay_tau) + g)
    m = (1.0 - s) + s * dead_and_new
    return np.where(burned, m, 1.0)


@dataclass(frozen=True)
class StrengthPriors:
    """Per-member prior ranges. Tuples are (low, high); see the module table for sources and for
    which values are placeholders."""
    tau_min_days: tuple = (1.0, 10.0)                       # log-uniform, placeholder
    tau_max_days: tuple = (3.0 * YEAR, 10.0 * YEAR)         # log-uniform, placeholder
    quake_jump_median: float = 0.01                         # placeholder
    quake_jump_log_sd: float = 0.7                          # placeholder
    c_root0_pa: tuple = (2.0e3, 25.0e3)                     # log-uniform, Schmidt et al. 2001
    root_decay_tau_days: tuple = (1.0 * YEAR, 2.5 * YEAR)   # log-uniform, placeholder
    regrowth_half_days: tuple = (10.0 * YEAR, 15.0 * YEAR)  # log-uniform, placeholder
    regrowth_width_days: tuple = (1.5 * YEAR, 3.0 * YEAR)   # log-uniform, placeholder
    repellency_tau_days: tuple = (0.5 * YEAR, 1.8 * YEAR)   # log-uniform, placeholder
    repellency_max: tuple = (0.3, 0.9)                      # uniform, placeholder


class StrengthState:
    """Damage modes, fire clocks and per-member parameters for ``n_members`` on ``grid_shape``.

    ``step(dt_days)`` advances every state; ``apply_event('earthquake' | 'fire', ...)`` sets one.
    Accessors return (n_members, *grid_shape) arrays: ``damage``, ``stiffness_loss``,
    ``root_multiplier``, ``c_root_pa`` and ``infiltration_factor``."""

    def __init__(self, n_members, grid_shape=(), priors: StrengthPriors | None = None, seed=0,
                 n_modes=24):
        if n_modes < 2:
            raise ValueError("n_modes must be at least 2")
        self.n = int(n_members)
        self.shape = tuple(grid_shape)
        self.priors = priors or StrengthPriors()
        self.n_modes = int(n_modes)
        self.rng = np.random.default_rng(seed)
        p, n = self.priors, self.n

        def loguni(lo_hi):
            lo, hi = lo_hi
            return np.exp(self.rng.uniform(np.log(lo), np.log(hi), n))

        # one draw per member, in a fixed order, so a seed fixes every member
        self.tau_min = loguni(p.tau_min_days)
        self.tau_max = loguni(p.tau_max_days)
        self.c_root0 = loguni(p.c_root0_pa)
        self.decay_tau = loguni(p.root_decay_tau_days)
        self.regrow_half = loguni(p.regrowth_half_days)
        self.regrow_width = loguni(p.regrowth_width_days)
        self.rep_tau = loguni(p.repellency_tau_days)
        self.rep_max = self.rng.uniform(*p.repellency_max, n)
        # mode times: midpoints of K equal bins in ln(tau); each mode weighs 1/K
        u = (np.arange(self.n_modes) + 0.5) / self.n_modes
        lt = np.log(self.tau_min)[:, None] + u[None, :] * np.log(self.tau_max / self.tau_min)[:, None]
        self.tau_modes = np.exp(lt)                                   # (n, K)
        self.modes = np.zeros((n, self.n_modes, *self.shape))         # damage per mode
        self.t_fire = np.full((n, *self.shape), np.inf)               # days since the last fire
        self.severity = np.zeros((n, *self.shape))                    # killed fraction, 0-1
        self.rep0 = np.zeros((n, *self.shape))                        # repellency cut at the fire

    # ---- per-member parameters, broadcast against (n, *shape) --------------------------------
    def _b(self, a):
        return np.asarray(a).reshape((self.n,) + (1,) * len(self.shape))

    def _tau_b(self):
        return self.tau_modes.reshape((self.n, self.n_modes) + (1,) * len(self.shape))

    # ---- transition ---------------------------------------------------------------------------
    def step(self, dt_days):
        """Advance every state by ``dt_days``. Markov: two steps of dt equal one step of 2 dt."""
        dt = float(dt_days)
        if dt < 0:
            raise ValueError("dt_days must be non-negative")
        self.modes = self.modes * np.exp(-dt / self._tau_b())
        self.t_fire = self.t_fire + dt          # inf stays inf

    def sample_quake_jump(self):
        """Draw one jump amplitude per member from the (placeholder) log-normal prior."""
        p = self.priors
        return p.quake_jump_median * np.exp(p.quake_jump_log_sd * self.rng.standard_normal(self.n))

    def apply_event(self, kind, *, amplitude=None, severity=1.0, footprint=1.0):
        """Apply an event now.

        kind='earthquake': ``amplitude`` is the fractional velocity drop, a scalar, (n,) or
        (n, *shape); None draws it from the prior. It is spread evenly over the modes and scaled by
        ``footprint`` (0-1, broadcast to the grid).
        kind='fire': ``severity`` (killed fraction 0-1, scalar, grid or (n, *shape)) times
        ``footprint`` sets the burned cells; their fire clocks restart at zero and the repellency
        cut is the member's largest cut times severity."""
        fp = np.broadcast_to(np.asarray(footprint, dtype="float64"), (self.n, *self.shape))
        if kind == "earthquake":
            amp = self.sample_quake_jump() if amplitude is None else np.asarray(amplitude, dtype="float64")
            if amp.ndim == 1 and amp.shape[0] == self.n:
                amp = self._b(amp)
            jump = np.broadcast_to(amp, (self.n, *self.shape)) * fp
            self.modes = self.modes + jump[:, None] / self.n_modes
        elif kind == "fire":
            sev = np.broadcast_to(np.asarray(severity, dtype="float64"), (self.n, *self.shape)) * fp
            if np.any((sev < 0) | (sev > 1)):
                raise ValueError("severity times footprint must lie in [0, 1]")
            hit = sev > 0
            self.t_fire = np.where(hit, 0.0, self.t_fire)
            self.severity = np.where(hit, sev, self.severity)
            self.rep0 = np.where(hit, self._b(self.rep_max) * sev, self.rep0)
        else:
            raise ValueError(f"unknown event kind {kind!r}; use 'earthquake' or 'fire'")

    # ---- accessors -----------------------------------------------------------------------------
    def damage(self):
        """D, the fractional shear-velocity deficit (>= 0). Its dv/v contribution is -D (03c:82).
        Not a liquefaction-trigger input (#145)."""
        return self.modes.sum(axis=1)

    def stiffness_loss(self):
        """Fractional loss of shear modulus, 1 - (1 - D)^2 (about 2D when D is small)."""
        return 1.0 - (1.0 - self.damage()) ** 2

    def root_multiplier(self):
        """Root cohesion as a fraction of its pre-fire value (1 where nothing burned)."""
        return root_multiplier(self.t_fire, self.severity, self._b(self.decay_tau),
                               self._b(self.regrow_half), self._b(self.regrow_width))

    def c_root_pa(self, base_pa=None):
        """Root cohesion in Pa for ``slope_stability.factor_of_safety(c_root=...)``. ``base_pa``
        (a scalar or grid of pre-fire values, e.g. from land cover) replaces each member's prior
        draw when given. Add a trailing axis to apply it over depth."""
        base = self._b(self.c_root0) if base_pa is None else np.asarray(base_pa, dtype="float64")
        return self.root_multiplier() * base

    def infiltration_factor(self):
        """Multiplier on infiltration capacity: 1 - cut * exp(-t/tau_rep), 1 where nothing burned."""
        t = np.where(np.isfinite(self.t_fire), self.t_fire, 0.0)
        f = 1.0 - self.rep0 * np.exp(-t / self._b(self.rep_tau))
        return np.where(np.isfinite(self.t_fire), f, 1.0)

    # ---- restart ---------------------------------------------------------------------------------
    def state_dict(self):
        """Copies of everything a restart needs: per-member parameters, modes, clocks, RNG state."""
        keys = ("tau_min", "tau_max", "tau_modes", "c_root0", "decay_tau", "regrow_half",
                "regrow_width", "rep_tau", "rep_max", "modes", "t_fire", "severity", "rep0")
        d = {k: getattr(self, k).copy() for k in keys}
        d["rng_state"] = self.rng.bit_generator.state
        return d

    def load_state_dict(self, d):
        """Restore from ``state_dict``. Shapes must match this object's members, modes and grid."""
        for k, v in d.items():
            if k == "rng_state":
                self.rng.bit_generator.state = v
            else:
                cur = getattr(self, k)
                if np.shape(v) != np.shape(cur):
                    raise ValueError(f"{k}: shape {np.shape(v)} does not match {np.shape(cur)}")
                setattr(self, k, np.array(v, dtype="float64"))
