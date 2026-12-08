"""Coupled water budget: recharge, capillary rise, runoff, and subsurface lateral flow.

Closes the flux gap the peer review flagged (issues #43, #44). The standalone
``soil_moisture.total_water_bucket`` drains above-field-capacity water *out of the system*, so soil
moisture and groundwater were only co-located. Here the vadose column and the water table exchange
water through explicit fluxes, and lateral redistribution moves water down-gradient:

  Vertical (issue #43)
    - deep percolation below the root zone is **recharge** to the water table (theta -> GWL),
    - the water table responds as a linear reservoir (recharge in, baseflow recession out),
    - where the table is shallow, **capillary rise** feeds water back up into the root zone
      (GWL -> theta), closing the feedback.

  Lateral (issue #44)
    - **saturated-area (variable-source-area) runoff**: where the water table is at or near the
      surface there is no space to infiltrate into, so rain runs off. This is the dominant runoff
      mechanism in humid temperate catchments like the PNW -- it fires on valley floors and riparian
      corridors (HAND ~ 0) while ridges infiltrate freely. It is a **sink** in this budget, so
      omitting it biases theta and the water table high,
    - **root-zone saturation excess** on top of that, when the column itself fills to porosity,
    - **subsurface lateral flow** is represented by a TOPMODEL relation: the steady-state water
      table follows the topographic wetness index (valleys wet/shallow, ridges dry/deep),
    - generated runoff can be routed down-gradient with a flow-accumulation weight.

    - **lateral interflow / subsurface stormflow**: drainage out of the root zone competes between a
      vertical velocity ~K_v and a downslope one ~K_h*tan(beta). With the anisotropy of layered forest
      soils most of it leaves DOWNSLOPE and reaches a stream in days rather than recharging the water
      table. Omitting it turned ~94% of rain into recharge (issue #88).

Mass is conserved by construction each step:
``dS = cap_rise + input - runoff - AET - recharge - interflow``, and the water table balances
``S_y * dh = recharge - baseflow``. Streamflow, the quantity a gauge actually measures, is
``Q = runoff + interflow + baseflow``.

The timestep is set by ``dt_days`` (default: one month, reproducing the original monthly behaviour).
A **daily** step is what lets an AI weather forecast (GraphCast et al., 6-hourly) drive the budget at
the scale storms actually happen: aggregating a 10-day forecast to a monthly mean destroys the very
event signal the forecast exists to provide, and a concentrated storm generates far more
saturation-excess runoff (and less recharge) than the same water spread evenly over a month.

Scope / caveats (tracked as follow-ups): *infiltration-excess* (Hortonian) runoff is still not
represented (issue #57) -- it is intensity-driven and needs sub-daily rain: a 68 mm/day storm is only
2.8 mm/hr, far below these soils' Ksat (15-55 mm/hr), so it correctly never fires at a daily mean even
though real storms burst well above it. Runoff *routing* to a hydrograph is deliberately NOT done here
-- we generate the source term and LandLab routes it (issue #55). Nominal parameters (specific yield, recession time,
capillary reach, TOPMODEL m) are calibration-pending.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# Nominal, calibration-pending parameters.
# --- CALIBRATED (D7, #98) against the gauges AND the wells, in DAILY mode, with the snow clock on.
# Each parameter is pinned by a DIFFERENT observation, so this is a constrained fit, not curve-fitting:
#   specific_yield      <- water-table seasonal AMPLITUDE (1.06 m, 26,816 well obs)
#   k_aniso             <- QUICKFLOW / runoff coefficient Q/P (0.57-0.73, per-basin closure)
#   recharge_ref_mm_day <- BASEFLOW INDEX (0.47, Lyne-Hollick separation, 6 gauges)
# Result: BFI 0.52 (obs 0.47) | Q/P 0.71 (obs 0.65) | amplitude 1.02 m (obs 1.06 m).
SPECIFIC_YIELD = 0.30          # unconfined specific yield S_y -- calibrated (was a nominal 0.12)
RECESSION_MONTHS = 6.0         # water-table baseflow recession time constant tau (months)
CAP_MAX_MM = 30.0              # max capillary-rise flux into the root zone (mm PER MONTH)
CAP_FRINGE_M = 1.0             # capillary reach below the root-zone base (m)
TOPMODEL_M = 0.6               # TOPMODEL transmissivity-decay scale (m of water-table spread)
_DRAIN_FRAC = 0.6              # gravity-drainage fraction above field capacity, PER MONTH (legacy)
DAYS_PER_MONTH = 30.436875     # mean Gregorian month; the unit the rate parameters are quoted in
# Gravity drainage above field capacity is a ~1-3 day process. Note that the legacy monthly
# drain_frac=0.6 implies a timescale of 30.44/ln(2.5) ~ 33 days -- i.e. it is a lumped monthly
# calibration with no physical meaning at daily resolution. Sub-monthly runs must use a real
# timescale instead, or the column drains ~15x too slowly. Calibration-pending (see issue).
DRAIN_TAU_DAYS = 2.0           # e-folding timescale of gravity drainage above field capacity (days)
# Lateral:vertical hydraulic-conductivity anisotropy K_h/K_v. Layered, macroporous forest soils are
# strongly anisotropic (literature 10-100), which is why hillslope drainage leaves DOWNSLOPE as
# interflow rather than recharging the water table. Calibration-pending (issue #88).
# NOTE, honestly: the fitted Ka is BELOW the 10-100 literature range for forest-soil anisotropy. On
# this steep domain (median slope 13.3 deg) Ka=20 drove f_lat to ~0.82 -- 82% of drainage shed
# laterally -- which starved recharge and gave Q/P 0.96 against an observed 0.65. Either the
# literature range does not transfer to a 90 m cell, or this single term is absorbing other processes.
# Flagged rather than dressed up.
K_ANISO = 2.0
# Groundwater discharge to the stream network (baseflow). The table relaxes toward the local drainage
# elevation (HAND) on this timescale -- the rivers take the water away. This is the SELF-LIMITING sink
# the model lacked: without it recharge piles up and the water table runs away (issue #88).
# Long-term mean recharge used to anchor the stream-discharge coefficient so the OBSERVED baseline
# water table is a steady state. PNW: ~1500 mm/yr precip, ~40% recharge -> ~600 mm/yr ~ 1.6 mm/day.
RECHARGE_REF_MM_DAY = 3.0      # calibrated (D7, #98)
# The value is not the ~1.6 mm/day estimate above: it was calibrated to the baseflow index under the
# HAND-anchored law. Under drainage="linear" it sets only the depth of the drainage base,
# Delta = R_ref * tau / S_y, and the steady state at which the starting table is the long-term level.

# --- drainage="linear": the water table as a linear reservoir above a drainage base -------------
# Recession time constant of the table, from the corridor gauges, NOT from wells:
# scripts/gauge_recession_tau.py --precip <cal2025_nosmap>/gauge_budget/basin_fluxes_mean.parquet on
# data/processed/usgs_discharge_daily_corridor_2025-01_2026-06.parquet, window 2026-01-01..2026-06-30
# (outside the 2025 window the gauge score uses): falling runs of >= 5 days minus their first 2 days,
# basin rain < 1 mm on days t-2..t+1, median tau per gauge. TAU = geometric mean of the two rain-fed
# gauges, South Prairie Cr 24.8 d and Newaukum Cr 33.2 d. LOG_SIGMA = SD of ln(tau) over those two
# and the five unregulated glacier-fed gauges (14.2-26.4 d), the per-member spread. Clarks Cr
# (spring-fed, 170 d, b = 10.5) is excluded. See the script's docstring for the earlier version.
# Four choices here belong to the user and are [provisional, chosen by the agent], all reversible:
# the base is anchored to each member's long-term level, not derived from HAND as first planned
# (docs/soil_state_reanalysis.md, "Why the base is not HAND"); tau comes from the two rain-fed gauges
# with a rain screen; R_ref sets Delta; S_y = 0.30 is kept from the HAND-anchored calibration.
GW_TAU_DAYS = 28.7
GW_TAU_LOG_SIGMA = 0.29
DRAINAGE_LAWS = ("hand_anchored", "linear")


@dataclass
class WaterBudget:
    """Coupled state + fluxes on a (time, ...) grid. All storages in m^3/m^3 or m; fluxes in mm."""

    theta: np.ndarray          # (t, ...) volumetric soil moisture
    wt_depth_m: np.ndarray     # (t, ...) water-table depth below surface (m; smaller = shallower)
    recharge_mm: np.ndarray    # (t, ...) deep percolation to the water table
    runoff_mm: np.ndarray      # (t, ...) saturation-excess surface runoff generated
    interflow_mm: np.ndarray   # (t, ...) lateral subsurface stormflow leaving the column downslope
    baseflow_mm: np.ndarray    # (t, ...) groundwater discharged to the stream network ("the rivers")
    aet_mm: np.ndarray         # (t, ...) actual evapotranspiration
    cap_rise_mm: np.ndarray    # (t, ...) capillary rise from the water table into the root zone


def _capillary_rise(wt_depth_m, root_depth_m, deficit_frac, cap_max_mm, fringe_m):
    """Upward flux (mm) from a shallow water table into the root zone.

    Zero when the table is deeper than the root-zone base plus the capillary fringe; otherwise it
    scales with how close the table is to the root zone and with the current storage deficit
    (a full column pulls nothing up). ``deficit_frac`` in [0, 1] is (S_sat - S)/(S_sat - S_wp).
    """
    # root_depth_m may be a PER-CELL array (D3 derives it from soil thickness), so use np.maximum --
    # Python's max() raises on arrays, and root depth was a scalar until the soils were regridded.
    reach = np.asarray(root_depth_m, dtype="float64") + fringe_m
    proximity = np.clip((reach - wt_depth_m) / np.maximum(reach, 1e-6), 0.0, 1.0)
    return cap_max_mm * proximity * np.clip(deficit_frac, 0.0, 1.0)


def coupled_water_budget(liquid_in_mm, pet_mm, theta_wp, theta_fc, theta_sat, root_depth_m=1.0,
                         specific_yield=SPECIFIC_YIELD, recession_months=RECESSION_MONTHS,
                         cap_max_mm=CAP_MAX_MM, cap_fringe_m=CAP_FRINGE_M, drain_frac=_DRAIN_FRAC,
                         wt_depth0_m=5.0, init="fc", dt_days=None, drain_tau_days=DRAIN_TAU_DAYS,
                         sat_area_runoff=True, slope_tan=None, k_aniso=K_ANISO,
                         hand_m=None, recharge_ref_mm_day=RECHARGE_REF_MM_DAY,
                         drainage="hand_anchored", gw_tau_days=GW_TAU_DAYS, cap_debit=None):
    """Time-step the coupled vadose-column + water-table budget at an arbitrary timestep.

    ``liquid_in_mm`` (rain + snowmelt) and ``pet_mm`` are (t, ...) arrays **per timestep** — mm/month
    for a monthly run, mm/day for a daily one. The envelope limits (``theta_wp/fc/sat``) broadcast to
    ``(...)``. Returns a :class:`WaterBudget`.

    ``dt_days`` sets the step length. ``None`` (default) means one mean month and reproduces the
    original monthly behaviour exactly. Three of the parameters are **per-month rates**, and each is
    converted to the step so that a daily run is physically equivalent rather than 30x too fast:

      - recession: ``h -= h * dt/tau`` with ``tau = recession_months`` in days,
      - gravity drainage: sub-monthly steps use a physical e-folding time ``drain_tau_days``
        (~1-3 d), **not** the lumped monthly ``drain_frac`` (which implies an unphysical ~33 d),
      - capillary rise: ``cap_max_mm`` is a mm/month flux, scaled linearly by ``dt/month``.

    Getting this wrong is the whole difficulty of driving the budget from a sub-daily AI weather
    forecast: pass mm/day into a model whose rates are per-month and the column drains ~30x too fast.

    The water table is a linear reservoir in head anomaly h (``wt_depth = wt_depth0 - h``; rising head
    -> shallower table). Capillary rise uses the *previous* step's table (explicit coupling), so the
    loop theta -> recharge -> table -> capillary rise -> theta closes without an implicit solve.

    ``drainage`` chooses the water table's outflow law:

      - ``"hand_anchored"`` (default, the law of #88): ``q = gw_recess * (HAND - depth)``, with the
        coefficient set per cell so that ``wt_depth0`` is a steady state at
        ``recharge_ref_mm_day``. Where HAND - wt_depth0 is tens of metres the implied time constant
        is years, so the outflow is about ``recharge_ref_mm_day`` whatever the table does; cells
        with HAND <= wt_depth0 never drain. Needs ``hand_m``.
      - ``"linear"``: a linear reservoir above a drainage base,
        ``q = S_y * max(H, 0) / gw_tau_days`` with ``H = h - h_eq + Delta`` the height of the table
        above the base and ``Delta = recharge_ref * gw_tau_days / S_y``. The base sits Delta below
        the long-term table ``wt_depth0 - h_eq`` (``h_eq = 0`` here; the filter gives each member
        its own), so ``wt_depth0`` is the steady state at ``recharge_ref_mm_day`` and a departure
        from it recedes with ``gw_tau_days``, taken from gauge recessions (``GW_TAU_DAYS``). Every
        cell drains under the same law, valley cells included. The step integrates the reservoir
        exactly for recharge held constant over the step (:func:`linear_reservoir_step`), so the
        recession is exact at any ``dt_days``. Water pushed above the land surface leaves as
        return flow (counted in runoff and reported as ``exfiltration``). HAND is not used.

    ``cap_debit`` (default: True for ``"linear"``, False otherwise) takes capillary rise out of the
    water table. Without it capillary rise adds water to the root zone that no store gives up.
    """
    liquid = np.asarray(liquid_in_mm, dtype="float64")
    pet = np.asarray(pet_mm, dtype="float64")
    nt = liquid.shape[0]
    consts = budget_constants(theta_wp, theta_fc, theta_sat, wt_depth0_m, liquid.shape[1:],
                              root_depth_m=root_depth_m, specific_yield=specific_yield,
                              recession_months=recession_months, cap_max_mm=cap_max_mm,
                              cap_fringe_m=cap_fringe_m, drain_frac=drain_frac, dt_days=dt_days,
                              drain_tau_days=drain_tau_days, sat_area_runoff=sat_area_runoff,
                              slope_tan=slope_tan, k_aniso=k_aniso, hand_m=hand_m,
                              recharge_ref_mm_day=recharge_ref_mm_day, drainage=drainage,
                              gw_tau_days=gw_tau_days, cap_debit=cap_debit)
    S = (consts.Sfc if init == "fc" else consts.Swp).astype("float64").copy()
    S = np.broadcast_to(S, liquid.shape[1:]).astype("float64").copy()
    h = np.zeros_like(S)                                       # water-table head anomaly (m)
    wt0 = consts.wt0

    theta = np.empty_like(liquid)
    int_o = np.empty_like(liquid)
    bf_o = np.empty_like(liquid)
    wt = np.empty_like(liquid); rech_o = np.empty_like(liquid)
    run_o = np.empty_like(liquid); aet_o = np.empty_like(liquid); cap_o = np.empty_like(liquid)

    for t in range(nt):
        S, h, f = water_budget_step(S, h, liquid[t], pet[t], consts)
        theta[t] = f["theta"]
        rech_o[t] = f["recharge"]; run_o[t] = f["runoff"]; aet_o[t] = f["aet"]
        cap_o[t] = f["cap_rise"]; int_o[t] = f["interflow"]
        bf_o[t] = f["baseflow"]
        wt[t] = wt0 - h

    return WaterBudget(theta=theta.astype("float32"), wt_depth_m=wt.astype("float32"),
                       recharge_mm=rech_o.astype("float32"), runoff_mm=run_o.astype("float32"),
                       interflow_mm=int_o.astype("float32"), baseflow_mm=bf_o.astype("float32"),
                       aet_mm=aet_o.astype("float32"), cap_rise_mm=cap_o.astype("float32"))


@dataclass
class BudgetConstants:
    """Per-step constants of :func:`coupled_water_budget`, precomputed once from its arguments.

    Carrying them lets a caller advance the budget one step at a time (:func:`water_budget_step`),
    which is what a cycling filter needs: forecast one day, update ``S`` and ``h`` from the
    observations, forecast the next. Every field broadcasts against the state shape, so a leading
    ensemble axis on ``S`` and ``h`` works unchanged.
    """
    z: object
    Swp: object
    Sfc: object
    Ssat: object
    span: object
    wt0: object
    root_depth_m: float
    cap_max_step: float
    cap_fringe_m: float
    sat_area_runoff: bool
    specific_yield: float
    drain_step: object
    f_lat: object
    hand: object
    recess: float
    gw_recess: object
    # drainage="linear" (defaults reproduce "hand_anchored", which ignores them)
    drainage: str = "hand_anchored"
    gw_a: object = 0.0             # dt / tau, per step (may be a per-member field)
    gw_delta_m: object = 0.0       # height of the long-term table above the drainage base (m)
    gw_h_eq: object = 0.0          # long-term head anomaly of the member (m); 0 = the table wt0
    gw_rref_m: float = 0.0         # reference recharge per step (m of water), anchors gw_delta_m
    cap_debit: bool = False        # take capillary rise out of the water table


def budget_constants(theta_wp, theta_fc, theta_sat, wt_depth0_m, shape, root_depth_m=1.0,
                     specific_yield=SPECIFIC_YIELD, recession_months=RECESSION_MONTHS,
                     cap_max_mm=CAP_MAX_MM, cap_fringe_m=CAP_FRINGE_M, drain_frac=_DRAIN_FRAC,
                     dt_days=None, drain_tau_days=DRAIN_TAU_DAYS, sat_area_runoff=True,
                     slope_tan=None, k_aniso=K_ANISO, hand_m=None,
                     recharge_ref_mm_day=RECHARGE_REF_MM_DAY, drainage="hand_anchored",
                     gw_tau_days=GW_TAU_DAYS, cap_debit=None) -> "BudgetConstants":
    """The per-step constants of :func:`coupled_water_budget` for a state of ``shape``.

    Same arguments and meaning as :func:`coupled_water_budget`; see its docstring for the rate
    conversions. ``coupled_water_budget`` builds its constants here, so a stepped run built from
    this helper and :func:`water_budget_step` is the same model.
    """
    z = root_depth_m * 1000.0                                  # root-zone depth in mm
    wp, fc, sat = (np.asarray(a, dtype="float64") for a in (theta_wp, theta_fc, theta_sat))
    Swp, Sfc, Ssat = wp * z, fc * z, sat * z
    span = np.clip(Ssat - Swp, 1e-6, None)

    wt0 = np.broadcast_to(np.asarray(wt_depth0_m, float), shape).astype("float64")

    # --- per-month rates -> per-step rates -------------------------------------------------------
    if dt_days is None:                                        # legacy monthly step, bit-for-bit
        step_frac = 1.0
        recess = 1.0 / max(recession_months, 1e-6)
        drain_step = np.clip(drain_frac, 0.0, 1.0)             # the lumped per-month fraction, as-is
    else:
        step_frac = float(dt_days) / DAYS_PER_MONTH
        recess = float(dt_days) / max(recession_months * DAYS_PER_MONTH, 1e-6)
        # NOT the compounded monthly fraction: that implies a ~33 d drainage timescale (see
        # DRAIN_TAU_DAYS). Sub-monthly drainage uses its own physical e-folding time.
        drain_step = 1.0 - np.exp(-float(dt_days) / max(drain_tau_days, 1e-6))
    recess = min(recess, 1.0)                                  # never overshoot the reservoir
    cap_max_step = cap_max_mm * step_frac                      # mm/month -> mm/step

    # Groundwater discharge to the stream network -- "the rivers take the water away". Groundwater
    # standing ABOVE the local drainage (HAND is literally the Height Above Nearest Drainage) flows to
    # it, so the table relaxes toward the drainage elevation. This is the SELF-LIMITING sink the model
    # lacked: the higher the table climbs above the river, the harder it drains (issue #88).
    #
    # The coefficient is not free. A ridge water table genuinely sits tens of metres above the valley
    # stream -- that is normal and PERSISTENT, sustained by continuous recharge down a long, slow flow
    # path. So the discharge is anchored to make the OBSERVED baseline table a steady state: at the
    # long-term mean recharge R_ref, discharge exactly balances recharge. Storms then perturb around
    # that equilibrium. An arbitrary coefficient instead drains the baseline away (metres per month).
    #
    #     gw_recess_i = (R_ref/S_y) / [HAND_i - d0_i]_+
    #
    # Cells whose table already sits below the drainage (HAND < d0) do not discharge.
    hand = None if hand_m is None else np.clip(np.asarray(hand_m, dtype="float64"), 0.0, None)
    if hand_m is None:
        gw_recess = 0.0
    else:
        dt_d = float(dt_days if dt_days else DAYS_PER_MONTH)
        head0 = np.clip(hand - wt0, 0.0, None)                        # baseline head above the river
        r_ref = float(recharge_ref_mm_day) * dt_d / 1000.0            # m of water per step
        gw_recess = np.where(head0 > 1e-3,
                             (r_ref / np.maximum(specific_yield, 1e-6)) / np.clip(head0, 1e-3, None), 0.0)
        gw_recess = np.clip(gw_recess, 0.0, 1.0)

    # lateral fraction of root-zone drainage: f_lat = Ka*tan(beta) / (1 + Ka*tan(beta)).
    # Flat ground (tan beta = 0) -> f_lat = 0, i.e. ALL drainage recharges the water table, which is
    # correct: valley floors recharge, hillslopes shed. slope_tan=None reproduces the old behaviour.
    if slope_tan is None:
        f_lat = 0.0
    else:
        kt = np.clip(k_aniso * np.abs(np.asarray(slope_tan, dtype="float64")), 0.0, None)
        f_lat = kt / (1.0 + kt)

    # --- drainage="linear": linear reservoir above a drainage base (see coupled_water_budget) -----
    if drainage not in DRAINAGE_LAWS:
        raise ValueError(f"drainage must be one of {DRAINAGE_LAWS}, got {drainage!r}")
    gw_a, gw_delta, gw_rref = 0.0, 0.0, 0.0
    if drainage == "linear":
        dt_d = float(dt_days if dt_days else DAYS_PER_MONTH)
        tau = np.asarray(gw_tau_days, dtype="float64")
        if np.any(~(tau > 0)):
            raise ValueError("gw_tau_days must be positive")
        gw_a = dt_d / tau
        gw_rref = float(recharge_ref_mm_day) * dt_d / 1000.0           # m of water per step
        # Delta = R_ref * tau / S_y: at H = Delta the outflow S_y H / tau equals R_ref
        gw_delta = (float(recharge_ref_mm_day) / 1000.0) * tau / np.maximum(specific_yield, 1e-6)
    if cap_debit is None:
        cap_debit = drainage == "linear"

    return BudgetConstants(z=z, Swp=Swp, Sfc=Sfc, Ssat=Ssat, span=span, wt0=wt0,
                           root_depth_m=root_depth_m, cap_max_step=cap_max_step,
                           cap_fringe_m=cap_fringe_m, sat_area_runoff=sat_area_runoff,
                           specific_yield=specific_yield, drain_step=drain_step, f_lat=f_lat,
                           hand=hand, recess=recess, gw_recess=gw_recess, drainage=drainage,
                           gw_a=gw_a, gw_delta_m=gw_delta, gw_h_eq=0.0, gw_rref_m=gw_rref,
                           cap_debit=bool(cap_debit))


def linear_reservoir_step(H0, r, a):
    """Exact one-step solution of the linear reservoir ``dH/dt = r/dt - H/tau`` for ``H > 0``.

    ``H0`` is the height of the water table above its drainage base at the start of the step (m of
    head), ``r`` the head added by recharge during the step (m, spread evenly over it, >= 0) and
    ``a = dt/tau``. Below the base (``H < 0``) there is no outflow and the table only rises with
    recharge; if it crosses the base inside the step, the exponential takes over from that instant.
    The result is exact for constant ``r`` at any ``a``, so with ``r = 0`` it is
    ``H0 * exp(-a)`` to round-off whatever the step length.
    """
    H0, r, a = np.broadcast_arrays(*(np.asarray(v, dtype="float64") for v in (H0, r, a)))
    a = np.maximum(a, 0.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        # (1 - exp(-x)) / x, and its limit 1 at x = 0
        def phi(x):
            return np.where(x > 1e-12, -np.expm1(-x) / np.where(x > 1e-12, x, 1.0), 1.0 - 0.5 * x)
        above = H0 * np.exp(-a) + r * phi(a)                       # H0 >= 0
        frac = np.where(r > 0, np.clip(-H0 / np.where(r > 0, r, 1.0), 0.0, 1.0), 1.0)
        rem = a * (1.0 - frac)                                     # a over the rest of the step
        crossing = r * (1.0 - frac) * phi(rem)                     # H0 < 0 < H0 + r
    below = H0 + r                                                 # stays at or below the base
    return np.where(H0 >= 0, above, np.where(below <= 0, below, crossing))


def water_budget_step(S, h, liquid_t, pet_t, c: BudgetConstants):
    """Advance root-zone storage ``S`` (mm) and head anomaly ``h`` (m) by one step.

    The arithmetic is exactly the loop body of :func:`coupled_water_budget`, which now calls this, so
    a stepped run and a whole-series run agree bit for bit. Returns ``(S, h, fluxes)``; ``fluxes``
    holds theta, recharge, runoff, interflow, baseflow, aet, cap_rise and exfiltration (return flow
    where the table reaches the surface; already counted in runoff; zero under the old law).
    """
    Swp, Sfc, Ssat, span, wt0, hand = c.Swp, c.Sfc, c.Ssat, c.span, c.wt0, c.hand
    specific_yield = c.specific_yield
    wt_depth = wt0 - h                                    # current table depth (m)
    deficit_frac = (Ssat - S) / span
    cap = _capillary_rise(wt_depth, c.root_depth_m, deficit_frac, c.cap_max_step, c.cap_fringe_m)
    cap_eff = np.minimum(S + cap, Ssat) - S              # actual added (exact mass balance)
    S = S + cap_eff
    if c.cap_debit:                                      # the water table supplies it
        h = h - cap_eff / 1000.0 / np.maximum(specific_yield, 1e-6)

    # --- saturated-area (variable-source-area) runoff -----------------------------------------
    # The dominant runoff mechanism in humid temperate catchments: rain falling where the water
    # table is at/near the surface cannot infiltrate, because there is no space to put it. The
    # storage available between the table and the surface is S_y * wt_depth; anything above that
    # runs off. Where the table outcrops (wt_depth <= 0) the deficit is zero and ALL rain runs off.
    # This fires on valley floors / riparian corridors (HAND ~ 0) while ridges infiltrate freely,
    # which is exactly the variable source area -- and it is a SINK in this budget, so omitting it
    # biases theta and the water table high.
    if c.sat_area_runoff:
        deficit_mm = np.clip(specific_yield * wt_depth, 0.0, None) * 1000.0
        sat_runoff = np.maximum(liquid_t - deficit_mm, 0.0)
    else:
        sat_runoff = np.zeros_like(S)

    S = S + (liquid_t - sat_runoff)                     # only what can infiltrate
    excess = np.maximum(S - Ssat, 0.0); S = S - excess   # root-zone saturation excess
    runoff = sat_runoff + excess
    aet = np.minimum(pet_t, np.maximum(S - Swp, 0.0)); S = S - aet

    # --- drainage above field capacity: DOWN (recharge) vs DOWNSLOPE (interflow) --------------
    # Water leaving the root zone does not all go to the water table. On a slope it competes
    # between a vertical velocity ~K_v and a lateral one ~K_h*tan(beta); with the strong
    # anisotropy of layered/macroporous forest soils (K_a = K_h/K_v ~ 10-100) most of it leaves
    # DOWNSLOPE as interflow / subsurface stormflow and reaches a stream within days.
    # Forcing all of it vertically (the old behaviour) turned ~94% of rain into recharge and
    # over-predicted the water-table rise by 8-26x against the NWIS wells (issue #88).
    drain = np.maximum(S - Sfc, 0.0) * c.drain_step
    inter = drain * c.f_lat                                # leaves the column downslope
    rech = drain - inter                                 # the rest reaches the water table
    S = S - drain
    S = np.clip(S, Swp, Ssat)

    theta = S / c.z

    # --- water table: recharge raises it, the RIVERS drain it ---------------------------------
    # Recharge (m of water) lifts the table by R/S_y. The sink is discharge to the stream
    # network: groundwater sitting ABOVE the local drainage flows to it (Dupuit). HAND is
    # literally the Height Above Nearest Drainage, so the head driving that discharge is
    # (HAND - wt_depth), and the table relaxes TOWARD the drainage elevation.
    #
    # This is self-limiting, which the old spatially-uniform h/tau recession was not: the higher
    # the table climbs above the river, the harder it drains, so recharge cannot pile up without
    # bound. Valley floors (HAND ~ 0) cannot rise at all; ridges can. Without it the water table
    # ran away (issue #88). hand_m=None keeps the legacy recession.
    if c.drainage == "linear":
        # Linear reservoir above a drainage base Delta below the long-term table: the outflow
        # S_y H / tau grows with the height H of the table above the base, and recedes with the
        # gauge time constant. Integrated exactly over the step, recharge spread evenly over it.
        sy = np.maximum(specific_yield, 1e-6)
        r = rech / 1000.0 / sy                             # head added by recharge (m)
        H1 = linear_reservoir_step(h - c.gw_h_eq + c.gw_delta_m, r, c.gw_a)
        h_new = H1 + c.gw_h_eq - c.gw_delta_m
        drop = (h + r) - h_new                             # head drained this step, >= 0
        over = np.maximum(h_new - wt0, 0.0)                # above the land surface: return flow
        h = h_new - over
        exfil = over * sy * 1000.0
        return S, h, dict(theta=theta, recharge=rech, runoff=runoff + exfil, interflow=inter,
                          baseflow=drop * sy * 1000.0, aet=aet, cap_rise=cap_eff,
                          exfiltration=exfil)
    h = h + rech / 1000.0 / np.maximum(specific_yield, 1e-6)
    if hand is None:
        drop = h * c.recess                                 # legacy: relax to the baseline
    else:
        d_now = wt0 - h                                   # current depth below surface (m)
        to_river = np.clip(hand - d_now, 0.0, None)       # head above the nearest drainage (m)
        drop = to_river * c.gw_recess                       # relax toward the drainage
    h = h - drop
    # RECORD the discharge as a flux. It was previously applied to the head but never reported,
    # so every budget comparison scored the model's baseflow as ZERO against an observed BFI of
    # ~0.5 -- an accounting artefact, not (only) a physics failure. A head drop of `drop` metres
    # releases S_y * drop of water to the stream.
    baseflow = np.clip(drop, 0.0, None) * np.maximum(specific_yield, 1e-6) * 1000.0
    return S, h, dict(theta=theta, recharge=rech, runoff=runoff, interflow=inter,
                      baseflow=baseflow, aet=aet, cap_rise=cap_eff, exfiltration=np.zeros_like(S))


def topmodel_watertable(mean_depth_m, twi, m_param=TOPMODEL_M):
    """Steady-state subsurface lateral flow: spread a mean water-table depth by the TWI (TOPMODEL).

    Local depth ``d_i = mean_depth - m*(TWI_i - mean_TWI)``: high TWI (convergent valleys) -> shallower
    table (wetter), low TWI (divergent ridges) -> deeper. This is the topographically-driven lateral
    redistribution of the water table along its gradient. Returns a depth field (m), clipped >= 0.
    """
    twi = np.asarray(twi, dtype="float64")
    twi_mean = np.nanmean(twi)
    d = np.asarray(mean_depth_m, dtype="float64") - m_param * (twi - twi_mean)
    return np.clip(d, 0.0, None)


def accumulate_runoff(runoff_mm, flow_accum):
    """Route generated runoff down-gradient with a flow-accumulation weight (simple, non-dynamic).

    ``flow_accum`` is a contributing-area / accumulation raster (cells, or upstream area). The routed
    field weights local runoff by (1 + normalized accumulation), a first-order proxy for down-slope
    concentration; a true hydrograph needs a channel-routing model (issue #55). Returns the weighted
    runoff on the same grid.
    """
    fa = np.asarray(flow_accum, dtype="float64")
    fa = np.where(np.isfinite(fa), fa, 0.0)
    norm = fa / (np.nanmax(fa) + 1e-9)
    return np.asarray(runoff_mm, dtype="float64") * (1.0 + norm)
