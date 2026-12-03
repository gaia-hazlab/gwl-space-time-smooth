# Issue #265 closure: the approved design record, checked against the plan and the issues that use it

Date 2026-12-03. Written by Claude (Opus 5.5) in a gaia queue session, from the plan the science
panel passed on 2026-12-03. Tree at `7c0ba9693a8917a86917f204f4bb98771cf9974a`. Every GitHub call
was a read. No issue, label, comment or PR was changed.

Short answer: the live #265 body matches the in-repo copy byte for byte, and section A carries the
PI's approval of 2026-11-21. The plan text does not reduce to sections A, B and C. Three statements
that open issues build on have no owner anywhere (section 6, items 1 to 3). A fourth, the 12 km
correlation, sits under B7 (#322) but the plan quotes it as a forecast-error fact. Fifteen lines of the section 3
table are A-v: an A row names the element but not the value. The recommendation at the end is to
close with an amendment, not a plain close.

## Rules used to fill the tables

These rules come from the panel's tests on the plan. I wrote them after reading the sources, in the
same pass as the tables, so they are not pre-registered. Each table row can be rechecked against
them.

**Normalisation for the text diff.** CRLF becomes LF and trailing whitespace is stripped on each
line. The comparison runs from line 1 to the line before the first `<details`.

**Statement unit.** One sentence, or one table row, of `plan.md` sections 3.1 to 3.10, 4 and 5 that
says what the design does or must do. Rationale, citations and history are not statements. Adjacent
statements with the same class and the same row share one table line below. The line range
gives the extent.

**Classes.** Every plan statement is advisory under `265.md` line 67, so a class says what decides
the statement, not whether it binds.

| Class | Meaning |
|---|---|
| A | An A row carries the statement, including its number, package option or method. The A-row words are quoted. |
| A-v | An A row names the element but not the value, option or method the plan gives. The value is not approved. |
| B | Open under a named B row. |
| C | Owned under section C. |
| X | Not in A, B or C, but an open issue body carries it as a deliverable or acceptance item. The issue is named. |
| O | Orphan: no row of #265 and no open issue body found that carries it. |

**Recommendation rule.** If section A differs from the in-repo copy, the recommendation is "hold".
If not, it is "close" only when no O item and no A-v item without an owning issue is depended on by
an open issue. Otherwise it is "close with an amendment", and the rows to add are listed.

## 1. Is the approved text the one in the repository?

| Check | Source | Result |
|---|---|---|
| Live body vs `docs/reviews/2026-11-10-roadmap-review/issues/amendments/after/265.md` | [`snapshot/issue_265.json`](snapshot/issue_265.json) | Identical: 137 lines each, no CR, byte-equal before and after normalisation, so lines 1-67 match too |
| In-repo copy | `git log` | Committed once, `9975cbc`, 2026-11-11 |
| Labels | same snapshot | `hydrogeology`, `P0`, `water-budget`, `modflow`. No `needs-human-decision` |
| Approval comment | same snapshot | 2026-11-21T18:15:52Z, login `mdenolle` (MEMBER). The comment says it was recorded by Claude Code at the PI's instruction |
| State | same snapshot | OPEN. `updatedAt` 2026-12-03T17:11:51Z, which is the time of the pre-registered plan comment |

Two things the panel asked for could not be captured. This session was refused `gh api`, both REST
and GraphQL, so the label timeline (who removed `needs-human-decision`, and when) and the body edit
history (`userContentEdits`, `lastEditedAt`) are not in the snapshot. The byte equality bounds what
that gap can hide. Whatever edits the body received, its text today is the text committed on
2026-11-11, ten days before the approval. Removal of the label by the PI is inferred from the comment,
not observed.

## 2. Section A as approved (frozen copy)

Lines 8 to 24 of `265.md`, verbatim:

## A. Fixed by approval of this record

| # | Element | Statement |
|---|---|---|
| A1 | Components | A 90 m land-surface model (snow, canopy, root zone) over MODFLOW 6 groundwater flow (GWF), unsaturated-zone flow (UZF) and streamflow routing (SFR). The legacy store-model groundwater and the reinitialising forecast are not reused as state. |
| A2 | One owner per store | One snow model, one root-zone bucket, one water ledger (#232) that books model fluxes and assimilation increments separately. |
| A3 | Grid | Structured grid in EPSG:5070, cells of k x 90 m nested exactly in the 90 m ledger grid; k chosen by the convergence study (#283), not asserted. |
| A4 | Layers | By hydrostratigraphic unit; geometry uncertainty as framework realizations conditioned on well logs (#276, #277, #292). Fill, peat, tideflat and deltaic deposits are separate units. |
| A5 | Boundaries | Puget Sound general-head boundary (#10); two-way stream exchange (#278); seepage and drains at the model top; regulated rivers as gauged inflows; lakes (#293); exchanges between watershed models (#287); tested divides and bottom depth; pumping and return flows or a bounded omission (#279). |
| A6 | Watershed models | One groundwater model per watershed in a single simulation; a model domain encloses its gauge basin and is not clipped to it. |
| A7 | Time | Daily stress periods on the PRISM 12-12 UTC day; warm-up rule; hindcast from water year 2001. |
| A8 | Two estimation loops | Static parameters offline by iterative ensemble smoother (PEST++ IES, #284, #285); states by a cycling ensemble Kalman filter through modflowapi (#289, #188, #306). No datum serves both: one role per well-year and per gauge-year (#235). |
| A9 | Posterior object | The member set. Marginal sigma is a derived export, never the analysis product. |
| A10 | Observations | Only forward operators at native support enter the filter, never inverted retrievals; depth to water, pore pressure, effective stress and water content profiles are diagnosed, not assimilated. |
| A11 | Coupling | Hydrology drives mechanics, one way. The validity bound and the mask where it fails are recorded in #338. |
| A12 | Hazard products | Static susceptibility or antecedent state until a consumer is executed and validated on events. Four consumers: landslide (#127), liquefaction (#139), flood (#199), wildfire (#347). |
| A13 | Pilot first | Nothing is scaled to the western-Cascades domain before the pilot is calibrated and validated on held-out data (#286). The pilot domain is decision #269. |

The approval, verbatim from the first comment on #265:

> ## PI decision, 2026-11-21
>
> Section A of this record (A1 to A13) is approved as stated in the 2026-11-11 restatement. The `needs-human-decision` label is removed.
>
> Every row of section B stays open, as the acceptance section says. In particular B1 (partition option A versus B) waits on #302, and B4 (which snow model and which root-zone bucket survive, #309) is not decided yet.
>
> Recorded by Claude Code (Opus 5.5) at the PI's instruction in an interactive session; the decision is the PI's.

## 3. plan.md against sections A, B and C

Line numbers are those of `docs/reviews/2026-10-18-modflow-groundwater-core/plan.md` at this tree,
before the status-line edit in this PR, which does not move any line below 7.

| Lines | Statement | Class | Row or owner, with the A-row words where the class is A |
|---|---|---|---|
| 79-85 | LSM over MF6 GWF + UZF + SFR, one ledger, LSM on the 90 m grid in EPSG:5070 | A | A1 "90 m land-surface model ... over MODFLOW 6 GWF, UZF and SFR"; A2 "one water ledger (#232)" |
| 84-85 | adaptive sub-steps; MVR in the SFR row | A-v | A7 says "daily stress periods" only. Sub-steps carried by #282; MVR by no open issue |
| 87-101 | option B, the D rule inside the root zone, groundwater ET below the root base, the 0.1 m column test | B | B1 (#302), B2 (#307) |
| 99-100 | colluvial stormflow inside the root zone is an LSM process (#174) | B | B1: true only under option B |
| 103-107 | option A run once as a structural comparison | B | B1 |
| 111-114 | DIS in EPSG:5070, origin snapped, exact k x k blocks | A | A3 "cells of k x 90 m nested exactly in the 90 m ledger grid" |
| 112 | k ∈ {1, 2, 3} | A-v | A3 "k chosen by the convergence study (#283), not asserted". The range is carried by #283's title (90 / 180 / 270 m) |
| 115-120 | convergence criteria: three cells across ridge-to-channel and valley floor, change below observation error | A-v | X #283 (acceptance) |
| 121-123 | DISV refinement advisory; XT3D at refinement or non-conforming exchange | A-v | A3 says "structured grid". X #283 |
| 127-131 | HSU sequence, upland units, `IDOMAIN = -1` | A-v | A4 "By hydrostratigraphic unit"; sequence carried by #276 |
| 131-132 | lahar deposits are their own unit (#264) | A-v | A4 lists "Fill, peat, tideflat and deltaic deposits", not lahar. X #276 ("#264 (lahar cap) adds a unit") |
| 136-138 | geometry uncertainty as framework realizations conditioned on logs | A | A4 "framework realizations conditioned on well logs (#276, #277, #292)" |
| 138-139 | perched water by NPF `VARIABLECV DEWATERED` with `PERCHED` | X | #130 |
| 139-141, 155 | model bottom: no-flow at the bedrock base, bedrock top vs 300 m deeper | A-v | A5 "tested divides and bottom depth". X #283 (acceptance) |
| 147 | Puget Sound GHB at mean sea level in NAVD88 | A | A5 "Puget Sound general-head boundary (#10)"; datum in #10 |
| 148-150 | SFR two-way; seepage and DRN at the top; GWF-GWF exchanges | A | A5 "two-way stream exchange (#278); seepage and drains at the model top; ... exchanges between watershed models (#287)" |
| 151 | mountain front: bedrock HSU or a specified flux, sensitivity tested | X | Not in A5 (it was in the archived scope, `265.md` line 91). #281 carries it, as "reported", not gated |
| 152 | regulated rivers as SFR specified inflow | A | A5 "regulated rivers as gauged inflows" |
| 153 | LAK with stage observations; pilot wetlands as UZF seepage + DRN | A-v | A5 "lakes (#293)". X #293 |
| 154 | upland divides no-flow, tested | A-v | A5 "tested divides". X #287 (keeps no-flow only if the joined run moves baseflow by less than the gauge sigma) |
| 156 | WEL; septic and irrigation return as recharge; or a bound | A | A5 "pumping and return flows or a bounded omission (#279)" |
| 157 | glacier melt and snowmelt via the LSM | A-v | A1 names snow; glacier melt is #227 |
| 161-164 | one model per watershed, one simulation, domain encloses the gauge basin | A | A6, nearly word for word |
| 168 | daily stress periods on the PRISM 12-12 UTC day | A | A7 "Daily stress periods on the PRISM 12-12 UTC day" |
| 169-171 | steady state, then repeat the first water year until drift is below 1 % of the seasonal amplitude | A-v | A7 "warm-up rule". X #282 carries the 1 % rule |
| 172-173 | WY2001 onward; split frozen in the #235 manifest | A | A7 "hindcast from water year 2001"; A8 "one role per well-year and per gauge-year (#235)" |
| 177-178 | state vector: heads per cell and layer, root-zone storage, SWE | X | No A row lists the state. #187 (slice a) |
| 178-181 | UZF advanced, not updated; #188 threshold | B | B3 (#303, #308) |
| 181-182 | heads are the prognostic variable; `hydro_state.py` updated in #187 | X | A8 says "states", A10 lists diagnosed quantities. #187 states "heads are now prognostic" |
| 182-184 | D, u(z), θ(z), σ′(z) diagnosed, never assimilated | A | A10 "depth to water, pore pressure, effective stress and water content profiles are diagnosed, not assimilated" |
| 183-184 | u(z) interpolated from layer heads, hydrostatic as a declared fallback | C | #336 |
| 185-186 | no inner-loop parameter augmentation in the pilot | A-v | A8 assigns static parameters to the offline loop; the prohibition itself is not written |
| 192 | outer loop: PEST++ IES, pyEMU, HSU zones + pilot points, cited priors | A-v | A8 "PEST++ IES, #284, #285". X #284 |
| 193 | inner loop: LETKF or EnSRF through modflowapi | B | A8 "cycling ensemble Kalman filter through modflowapi"; variant is B7 (#322) |
| 193 | paused and updated between stress periods | B | B3 |
| 195-199 | increments booked as ΔV = V(h_a) − V(h_f) from MF6's storage function; excess above the top to the LSM | A-v | A2 "books model fluxes and assimilation increments separately". X #187 |
| 199-200 | every clip booked as its own increment | B | B6 (#304) |
| 202-204 | one role per well-year | A | A8 "No datum serves both" |
| 204-205 | IES absorbs structural error; recorded, not solved | B | B8 (#323) |
| 207-209 | localization tapered by distance and connectivity, ~12 km shared-forcing correlation | B | B7 (#322). See the checklist below on the 12 km |
| 213-215 | MF6 budget threshold from a closure-refinement test | X | #281 ("closure-justified threshold from #275") |
| 216 | exchange exact to machine epsilon x cells | A-v | A3 exact nesting. X #280 |
| 217-218 | whole-system ledger (#232) | A | A2 "one water ledger (#232)" |
| 219-220 | skill reported apart from conservation | C | Verification (#344, #305) |
| 221-225 | fitness for purpose per target and consumer; landslides get perched pressure only at k x 90 m | B | A12 names the consumers. The landslide clause depends on B1 and B10 (#341); see #133 below |
| 229-232 | statistical map as benchmark, initial head and structural member | X | #286 (scores against the Stage 1-3 map), #32 (members) |
| 238-239 | well and recorder operators | X | A10 sets the principle; #9 |
| 240 | gauges: total SFR outflow in the filter | B | B7 ("treatment of a basin-integral observation") |
| 241 | soil probes through a "depth operator on the LSM profile" | B | B1, B4. Contradicts plan line 92, "a single-layer bucket with no profile" |
| 242-247, 249 | SWE, SMAP, NISAR, GRACE, GNSS, InSAR, Sentinel-2 | B | B9 (#324, #326) |
| 248 | dv/v and DAS: one forward operator, never the inverted DTW | A | A10 "never inverted retrievals"; operator under C (#250, #198) |
| 253-259 | pilot on the Enumclaw plateau, bounded by the Green and White rivers | X | A13 "The pilot domain is decision #269" |
| 256-259 | bedrock overlay, then no-flow vs mountain-front sensitivity on baseflow as "the decisive check" | X | #281, reported, not gated |
| 262-264 | static levels as steady targets; wells-blind control | X | #277, #284 |
| none | underflow beneath the bounding rivers | O | Stated nowhere in the plan, #265 or any open issue body |

The four cases the panel named resolve as follows. Line 112 is A-v, because A3 names k and #283 but
not its range. Line 151 is X under #281, and A5's "tested divides" does not cover it: a divide test
checks a no-flow edge, while a mountain-front flux is a specified inflow that sets the pilot water
budget. Lines 169-171 are A-v, owned by #282. Line 181 is X under #187.

### Statistical checklist

| Item | Plan | Class | Note |
|---|---|---|---|
| State variable | 177-182 | X #187 | `hydro_state.py` disagrees; see section 5 |
| Prior or additive error field: σ, L, ν, range convention | 207-209 gives "~12 km" only | B8 (#323) for the additive head error | The 12 km matches `length_km=12.0` at `src/models/observability.py:698`, with `nu=1.5` and `status="working_hypothesis"`, under the convention √(2ν)·r/L (`observability.py:184-202`). That is a prior on the snapshot water-table head anomaly. The plan quotes it as a shared-forcing error correlation with no convention, and it is applied to MF6 forecast errors it was not fitted on |
| R per sensor | 238-249 | X #9 for wells; B9 for proxies and satellites | |
| Cross-sensor and temporal error covariance | 240 (filtered baseflow) only | O | B7 covers the time convention for sub-daily data, not error correlation in time or between sensors |
| Support and datum of each observation | 238 | A for support (A10 "native support"); O for the well datum | #9 states heads in m NAVD88 and a representativeness variance. #284 estimates per-well offsets "never in the filter". Nothing says how the filter treats a measuring-point error that is constant in time per well |

The panel's test for the well datum stays open: on wells measured repeatedly, split the innovation
variance into a between-well (time-mean) part and a within-well part. If the between-well part
dominates, the filter needs a per-well offset, and a diagonal white R should fail a 90 % coverage
check on held-out wells.

## 4. The downstream issues

The eight issues in the plan are a biased sample. Only #10, #127 and #139 are named in lines 1-67;
#130, #131, #133, #171 and #172 appear only in the archived `<details>` blocks. Section A and the
rest of lines 1-67 name 61 numbers. One is PR #273. The other 60 are all open, 12 of them carry
`needs-human-decision`, and 15 cite #265 above their first `<details>`. The snapshot holds state,
labels and whether each body cites #265 for all 60. I read six of the 60 bodies in full: #10, #127
and #139, which are also among the plan's eight, and #276, #283 and #284. I also read #9, #187, #281
and #282, which are outside the set. The section 3 rows that cite #277, #286, #287 and #293 (in the
set) and #280 (outside it) rest on keyword searches of those bodies, read with the text around each
match, not on a full reading, and those bodies are not in the snapshot. For the 54 bodies not read
in full, "no contradiction" is not claimed.

"Superseded" below is a separate outcome from "contradicts": the issue is held by the `superseded`
label and its replacement is named.

| Issue | State, hold label | Cites #265 above `<details>` | Depends on | Outcome |
|---|---|---|---|---|
| #10 coastal GHB | open, none | no (cites plan.md and #274) | A5 | consistent |
| #127 landslide epic | open, none | no | A12, B10 (#341) | consistent; the body carries the #341 decision |
| #130 perched water | open, none | no | A4, A5; B1 (#302) under option B; blocked by #282, #235 | consistent under option A; under option B it waits on B1, see below |
| #131 vadose lag | open, `superseded` | no | | superseded by UZF in #282, scored in #286 |
| #133 convergent interflow | open, none | no | B1, B10 | no row in #265 and no MODFLOW rescope; see below |
| #139 liquefaction epic | open, none | no | A12 | consistent: framed as a susceptibility screen |
| #171 water-budget epic | open, `superseded` | no | | superseded by #274 |
| #172 vadose store | open, `superseded` | yes, `Blocked by: #232, #265.` | | superseded by UZF in #282; its blocker line names #265 |

**#133.** Its body predates the MODFLOW decision (90 m D8 routing and a 10 m TOPMODEL wetness
downscaler) and has no rescope note. Section C diagnoses pore pressure from MODFLOW layer heads
(#336). Under option B, the saturated colluvium that #133 needs sits in the single-layer root-zone
bucket above the MF6 top (plan lines 87-92, 99-100), where no layer head exists. Under option A it
sits in UZF and the top MF6 layer. So which store holds the saturated thickness waits on B1 (#302),
and whether storm-time triggering is claimed at all waits on B10 (#341). Neither #133 nor #265
says this.

**#130.** Under option A the perched mound sits in MF6 layers above the cap, so #130 is
consistent with A4. Under option B the MF6 top is the root base, z_s − d_root (plan lines 87-88),
and `coupled_water_budget` in `src/models/water_budget.py` defaults to `root_depth_m=1.0`. A cap
within about one root depth of the surface then puts the perched water in the single-layer
root-zone bucket, not in MF6, so where #130's water lives waits on B1 (#302), as it does for #133.
Deciding test, not run here: compare d_root with the depth to the restrictive layer where #130
expects perched water. Second open point, not tested here: a two-layer column with a low-K cap over a
dewatered cell, run with and without NEWTON, with the leakage compared to the unit-gradient value.

## 5. Repository documents against section A and plan.md 3.7

| File and lines | Says | Against | Owner |
|---|---|---|---|
| `src/models/hydro_state.py` lines 14-15, 47-57 | groundwater storage is "the canonical evolving state", and head is diagnosed through one S_y | Not section A, which is silent. Contradicts plan.md 181 and 195-198, where heads are prognostic and storage comes from MF6's piecewise S_y/S_s function | #187, whose deliverable says to update this file |
| `docs/twin/03a-physics-hydrology.qmd` lines 286-287 | the canonical state is storage (#187, `hydro_state.py`) | same | #187 |
| `docs/limitations.md` line 23 (L7) | the model is not a numerical groundwater model | Not section A: L7 describes the current statistical product, which is still true of the code. It goes stale once #281 runs | none named |
| `.claude/agents/twin-hydrogeologist.md` line 68 | use the `hydro_state.py` vocabulary | no state claim | none needed |
| `ROADMAP.md` lines 9, 46-51, 86-101 | section A approved 2026-11-21, section B open | consistent | none needed |

## 6. Orphans and unapproved values that open issues build on

Unowned, depended on by open issues (items 1 to 3), and one value that is owned but carried with
the wrong standing (item 4):

1. Underflow beneath the bounding rivers (Green, White) of the pilot. #281 builds the domain, and
   #286 scores it. Test: a deep-layer GHB or an extended domain against no-flow, compared at deep
   wells and on reach gain and loss.
2. Temporal and cross-sensor observation-error covariance. The filter runner (#289, A8) needs it,
   and no open issue body I read sets it.
3. Per-well, time-constant datum and support error in the filter. The well operator (#9) and the
   filter runner (#289) need it. The test is in section 3.
4. The 12 km correlation in plan.md 208. It is a working prior from the snapshot estimator, quoted
   as a forecast-error fact. #322 sets the localization radius under B7, so the number should not be
   carried into #322 as evidence.

Owned outside #265, where a B row would make the dependency visible: heads as the prognostic state
(#187); the mountain-front treatment (#281, reported but not gated, though plan line 258 calls it
the decisive check); the 1 % warm-up threshold (#282); k, the convergence criteria and the bottom
depth (#283); the lahar unit, which A4 omits from its list of separate units (#276, #264). The #133
dependency on B1 and B10 is unowned on #133.

Plan-internal: line 241 (soil probes through "the LSM profile") contradicts line 92 ("a single-layer
bucket with no profile"). B1 and B4 decide which reading survives.

## Recommendation

Section A matches the repository, so not "hold". Section 6 lists three unowned items that open
issues depend on, so not a plain "close". Under the rule above the recommendation is **close with an
amendment**: the PI adds to #265, or to the owning issues, a B row with a deciding test for each of
items 1 to 3, a note on item 4 against B7, and a line on #133 naming B1 and B10. Whether that
amendment goes on #265 before or after it closes is the PI's choice.

The queue runner appends `Closes #265` to the PR body (`scripts/gaia_run_queue.sh`, the conflict
recorded as #353), so merging this PR closes #265 without the amendment. If the PI wants the
amendment first, the closing line has to come out of the PR body before merge, or #265 is reopened
after.

## What this record did not do

It did not edit #265, the eight issues or any other issue, and did not decide any B row or orphan.
It did not touch code, tests, `pixi.toml`, `pixi.lock` or `docs/references.bib`. The label timeline
and body edit history were not captured (section 1). For 54 of the 60 issues named in lines 1-67, the body was
not read in full: state, labels and the #265 citation were checked, and four of them (#277, #286,
#287, #293) were searched by keyword for the section 3 rows that cite them.

Six concerns the science panel raised on the plan (the panel comment on #265, 2026-12-03T17:11:51Z,
in [`snapshot/issue_265.json`](snapshot/issue_265.json)) are neither resolved nor tested in this
record:

1. The kriged Stage 1-3 map in plan section 3.10, used as benchmark, initial head and ensemble
   member, may have seen the held-out wells that A8 forbids it to see.
2. Plan line 238 allows a monthly-mean operator with the median-mean gap placed in R. A site-month
   median is not native support under A10, and the classes above have no label for a plan
   statement that an A row overrides.
3. `docs/twin/03a-physics-hydrology.qmd` lines 74-87 present the HAND linear reservoir with
   capillary rise as "coupled", which conflicts with A1. Section 5 does not list it.
4. A7's 12-12 UTC model day against USGS daily means, which are local-day means (about 4 h offset
   in PST). The panel's test: compare 12-12 UTC with local-day means from instantaneous discharge
   at 12108500 over storm recessions, against the gauge error sigma.
5. Whether repeating WY2001 for warm-up biases the starting heads dry. The panel's test: rank the
   WY2001 annual flow at 12108500 in its record, and if it is in the lowest decile, compare spin-up
   on repeated WY2001 with a mean-climatology year by head at the start of WY2002.
6. The "exact" disaggregation to 90 m holds for volumes but not for depth to water. The panel
   suggests classing it under section C (#345, change of support) once #345 is confirmed to cover
   head and D. `plan.md` changed only in its status line, and `ROADMAP.md`
gained one link.
