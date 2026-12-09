# Uncertainty-aware assimilation: the scaffold

This page describes the pieces that carry uncertainty from the sensors and the weather forecast to
a probability of slope failure, what each one assumes, and what is not built yet. It is written for
the geophysicists, hydrologists and atmospheric scientists on the project. The code is a scaffold:
every module runs and is tested on synthetic cases, none is wired into the production runs, and
several of its numbers are placeholders that say so.

Produced with AI assistance (Claude Code).

## The idea

Each observation comes with an error bar. The model runs as an ensemble of members, each with its
own weather, soil parameters, strength and starting state, so the spread of the members is the
model's error bar. The update weighs one against the other. For a variable that a sensor measures
directly, the members move toward the observation by the fraction

    spread² / (spread² + error²),

which is inverse-variance weighting, the rule for averaging two measurements. A well with a narrow
error bar pulls the members almost onto it; a satellite with a wide one moves them a little. The
members also carry how variables vary together, so a well moves soil water where the members say
the two move together.

A probability is then a count: the share of members past a threshold. For slopes, it is the share
of members whose factor of safety falls below 1 between 0.5 and 3 m. The count is only as good as
the spread, and the spread is checked on observations the filter never saw. Today it fails that
check: the nominal 90 % range for the water table contains 20–30 % of held-out wells (PR #376).

## The chain and where each piece lives

| Step | Module | What it does | Status |
|---|---|---|---|
| Observation error | `src/models/obs_error.py` | Error budget per sensor, term by term, with correlation times | Scaffold; most terms not yet measured |
| Bounded variables | `src/models/anamorphosis.py`, `FilterConfig.transforms` | Update soil water in logit or normal-score space, so no member leaves [wilting point, saturation] | Scaffold; off by default |
| Weather members | `src/models/forcing_ensemble.py` | Lagged ensemble from ACE2 start dates; one run per member | Scaffold (#191, #333) |
| Strength | `src/models/strength_state.py` | Root cohesion after fire, water repellency, earthquake damage and log-time healing, per member | Synthetic transition library (#190a) |
| Failure | `src/models/hazard_ensemble.py` | FS member by member, P(failure) as a count, with its sampling interval | Scaffold |
| Checks | `src/evaluation/ensemble_scores.py` | Interval coverage, rank histogram, fair CRPS, spread–skill, Brier score, reliability | Scaffold |

The filter itself is unchanged: `src/models/soil_state_enkf.py`, a serial ensemble square-root
filter (Whitaker & Hamill 2002) on root-zone storage and water-table depth.

## Observation error

`obs_error.py` writes each sensor's error as a sum of terms in quadrature: instrument, retrieval,
representativeness (a 5 cm probe against a 90 m, 1 m-deep cell; a well screen against a cell's
table) and, for dv/v, the error of the terms removed before assimilation. dv/v-hydro is dv/v after
the thermoelastic and tectonic terms are removed; a fitted rain or water-storage term stays in,
because the model predicts it.

Terms that are correlated in time matter most. A level offset or a seasonal residual assimilated
every day as if independent makes the filter overconfident. `serial_sigma(dt)` inflates such a term
by (1 + r)/(1 − r), with r = exp(−dt/τ), which gives a serial filter about the same information as
the full correlated (generalized least squares) estimate for a slowly varying state; the test checks
this to 1 % over 2,000 days.

| Sensor | Term | σ | Source |
|---|---|---|---|
| In situ probe | instrument | 0.03 m³/m³ | nominal, the whole of today's `SIGMA['insitu']` |
| | representativeness | not measured | held-out probes show level offsets |
| SMAP | retrieval | 0.04 m³/m³ | mission accuracy target (Entekhabi et al. 2010) |
| | depth mismatch (0–5 cm vs 1 m) | not measured | |
| Well | measurement | 0.25 m | nominal, today's `SIGMA['well']` |
| | representativeness | 2.64 m, upper bound | 7,935 well pairs < 500 m apart (PR #376) |
| | datum and screen | not measured | #9, #284 |
| dv/v | measurement | per observation | coherence and bandwidth, from codameter |
| | thermoelastic residual | not measured | correlated over weeks to a season |
| | tectonic residual | not measured | correlated over the recovery time |

`sigma()` refuses to return a total while a term has no value, unless called with
`allow_missing=True`. That is deliberate: a missing term is a known gap, not a zero.

## Soil water is bounded

The Kalman update assumes Gaussian variables and linear links. Root-zone storage is bounded by the
wilting point and saturation, and in a storm the members crowd against saturation. The filter
today updates in physical units and then clips. On the synthetic test (24 members between 85 and
99.5 % of saturation, an observation above saturation with σ = 0.005, as a rescaled observation
can be) the default update puts all 24 members on the bound and the spread goes to zero.

`FilterConfig(transforms={"S": "logit"})` updates the logit of effective saturation instead; in the
same test no member reaches the bound and the spread stays. `{"S": "anamorphosis"}` maps each
cell's members to normal scores by rank (Bertino et al. 2003; Simon & Bertino 2009), updates there,
and maps back through the prior members; one member reaches the bound. The logit is cheap and
assumes a logit-normal shape; anamorphosis assumes no shape but is an n-member estimate of a CDF.
Which to use on real runs is open, and neither has been run on one. Relaxation to prior spread is
still applied in physical units after the update, so the clip stays as a backstop.

## Strength that changes with time

`strength_state.py` carries three slow states per member, each on its own clock:

- **Root cohesion after a fire.** Dead roots rot while new roots grow, so root strength keeps
  falling for years, reaches its minimum about 3–10 years after stand death (Sidle 1992, via the
  2026-10-08 audit), and then recovers. Pre-fire values are 2–25 kPa (Schmidt et al. 2001, PNW
  conifer forest). The timing parameters are placeholders tuned to that window.
- **Water repellency after a fire**, a cut in infiltration that decays exponentially; 03c gives
  2–4, up to 6, years for the hydrophobic layer.
- **Earthquake damage**, a fractional velocity deficit that heals roughly linearly in log time. It
  is carried as a bank of relaxation modes with log-spaced times (Snieder et al. 2017), so each
  step is Markov and the sum follows the analytic log-time curve, to 0.02 % between 10 τ_min and
  0.1 τ_max (the test allows 5 %).

Most priors are placeholders and the module's table marks which. Three limits matter for the
hazard:

- In the first one to three years after a fire, debris flows are mostly runoff-generated (Staley
  et al. 2017), not infinite-slope failures, and lower infiltration can raise FS in year one. The
  twin's bucket has no infiltration-excess runoff (#132), so this chain does not cover that hazard.
- The damage state is slow damage and healing. It may change Vs and dv/v; it must not feed
  seconds-scale liquefaction triggering (#145). `check_trigger_inputs` raises if it is passed in.
- Nothing here is conditioned on data. Conditioning on dv/v is #190b, blocked by #198, #162, #169
  and #188, and the roadmap asks for no particle-filter machinery before #198 lands.

## Weather members

Today the forecast uses one ACE2 series at Paradise, spread over the grid by the PRISM pattern,
so its spread is not the weather's. `forcing_ensemble.lagged_ensemble` builds members from runs
started on different dates that cover the same days, one whole run per member, so precipitation
and temperature are never mixed across runs (#191). Members differ in lead time, so equal weights
overstate the older ones, and the spread mixes forecast error with the change in the atmosphere
between start dates. It is a stand-in until ACE2 is run as an ensemble; #333 decides the forecast
source.

## Probability of failure

`hazard_ensemble.py` computes FS for each member with `slope_stability.factor_of_safety`, takes the
minimum between 0.5 and 3 m, and counts the members below 1. Water and strength members are
paired by index, so a member's strength and its water stay together once data or events change
both; `pairing="cross"` forms every combination instead and treats them as independent. The
interval it reports is a Jeffreys interval for a share estimated from n members: with 20 members
and none failing, the upper end of the 90 % interval is 0.09. It is sampling error only, not
model error. Placeholder strengths alone move the share of steep cells below FS 1 from 62 % to
40 % in the December 2025 storm runs (`docs/slope_hydromechanics.md`), so strength is as large a
source of spread as the water.

## Checking the spread

`ensemble_scores.py` scores the members, not a fitted Gaussian: coverage of the central interval
spanned by member quantiles, the rank histogram (flat is calibrated, U-shaped too narrow), the fair
CRPS (Ferro 2014), spread–skill with the (m + 1)/m factor and an optional observation error, and
the Brier score and reliability table for P(failure) against reported landslides. With 14–31
storm reports per box today, the reliability table will be noisy. Scores must use held-out
observations; on assimilated ones they measure the fit.

## Not built yet

- A particle filter for thresholds, wetting–drying hysteresis and damage–healing (roadmap Phase 4,
  #190b): deferred until the #198 operator lands.
- Parameter estimation (an iterative ensemble smoother for soil parameters and the level offset).
- Wiring: `scripts/run_soil_state_enkf.py` still uses one nominal σ per sensor, and no run script
  calls the transforms, the strength states, the lagged ensemble or the scores yet.
- The canonical ensemble contract (#187) that these arrays should be written in.

## Tests

```bash
pixi run python -m pytest -q tests/test_uq_scaffold.py tests/test_anamorphosis.py \
    tests/test_strength_state.py
```
