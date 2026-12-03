# MF-01 record: MODFLOW 6 toolchain in pixi and a CI smoke model (#275)

**Date:** 2026-11-27. **Branch:** `gaia/milestone-software-ci-tests-reproducibil-p0-0`, uncommitted. **Issue:** #275
(MF-01 in `plan.md`). **Numbers:** `results/mf6_smoke_closure.json` and the module docstring of
`tests/test_mf6_smoke.py`; where this record and the JSON differ, the JSON wins. **Status:** built and rerun by agents;
two pre-registered stopping conditions await a human decision. No CI run has happened yet; every number comes from one
shared linux-64 host.

**AI assistance.** Claude agents did all of this work under human direction. The Scientific Coder built the toolchain,
fixture and tests. The Debugger & Tester reran them independently and ran the negative controls. The Auditor reviewed
read-only. The Lab Notebook wrote this record. No human has reviewed it yet.

## Scope

#275 asked for modflow6, flopy, modflowapi and xmipy in `pixi.toml`, and a synthetic model with UZF, SFR, GHB, WEL and
OBS small enough for CI to run in seconds. The issue body also asked for pyemu and pestpp, and for reading the listing
budget. The pre-registered plan, posted on the issue and passed by the science panel, put pyemu and pestpp out of scope
(Q7 records a dry solve only). It reads budgets at full precision from BUDGETCSV instead, because the listing prints
PERCENT DISCREPANCY = 0.00 at every closure level tested here. Only linux-64 was executed. osx-64 and osx-arm64 were
solved, and their four platform-specific artifacts (modflow6, pytokens) were hash-checked against the lock; neither ran.

## Q1 and Q2. The solve, and flopy against mf6 6.7.0

The pins `modflow6 >=6.7.0,<6.8`, `flopy >=3.11.0,<3.12`, `modflowapi >=1.0.1,<1.1` and `xmipy >=1.5.0,<2` resolve on
all three platforms to modflow6 6.7.0, flopy 3.11.0, modflowapi 1.0.1, xmipy 1.5.0 and bmipy 2.0.1. Python 3.11.15,
numpy 2.4.3 and pandas 3.0.2 did not move. Each platform gains nine packages: those five, plus black 26.10.1,
mypy_extensions 1.2.0, pathspec 1.1.1 and pytokens 0.4.1, which bmipy pulls in. Nothing changed and nothing was removed.
Package counts went from 516 to 525 on linux-64 and from 469 to 478 on each macOS platform. The seisfetch (`f78bad48`)
and codameter (`b182e2f1`) git pins are unchanged. The Coder and the Debugger each wrote a lock-diff script; they agree.
The pin is `<6.8` because the pre-registered plan records that conda-forge modflow6 6.8.x has no osx-64 build and 6.7.0
is the last with one. The Debugger's plan review reports checking this on conda-forge; the build work did not re-check
it, only that `<6.8` resolves to 6.7.0 on all three platforms. Q2: flopy 3.11.0 writes the model, mf6 6.7.0 runs it, and
flopy reads the output back under numpy 2.4.3 and pandas 3.0.2. Which mf6 version flopy 3.11.0's bundled definitions
target was not established; flopy ships no version string for them.

## Stopping condition 1: the lock format (splice kept)

Every pixi tried from 0.69.0 to 0.82.0 rewrites `pixi.lock` from format v6 to v7: a 26,213-line diff (13,235 insertions,
12,978 deletions), over the PR's 4000-line bound, which the plan declared a stop. pixi 0.68.1 failed to solve twice with
"failed to fetch conda-pypi mapping from remote source", after warning that it would also re-solve to upgrade v6 to v7.

The Coder went around the stop. A script copied the 13 package records and 27 environment lines that the v7 solve added
into the v6 file (the solve log does not record the pixi version; this host has 0.82.0). The 13 records are the nine
package names above, with modflow6 and pytokens carrying one record per platform; six of them (black, mypy_extensions,
pathspec and the three pytokens builds) are there because bmipy depends on black. The v7-only `run_exports: {}` key is
dropped, and the flopy record carries a v7-era `extra_depends` block. The result is 228 insertions and 0 deletions.
Under pixi 0.82.0, `pixi install --locked` and `--frozen` accept the file and leave it byte-unchanged; the Debugger
reports a clean frozen install under 0.68.1 too. Rerunning the script on the original lock and that solve reproduces the
repository's `pixi.lock` byte for byte. The script, `splice_lock.py` (sha256
`f15167d0f822544e7d45e68a4718dbd805de68c43bf6b8f6ba94fea587f4a341`), is committed as `scripts/splice_lock.py`. CI installs
with `setup-pixi@v0.8.1`, `frozen: true` and no pinned pixi version. What a future pixi does with a v6 lock is not
established. The Auditor's position was that the choice between keeping the splice and a separate mechanical v6-to-v7
migration PR belongs to a human. Decided on 2026-11-30 by Claude, at the PI's request: the PI delegated this call rather than make it. The splice stays: it is 228 added lines that `pixi install --locked`
accepts unchanged, against a 26,213-line rewrite. A v6-to-v7 migration can land later as its own mechanical PR.

## Q3. The model, and how the base closure was reached

Two layers of 20 x 20 cells, 90 m on a side (3.24e6 m2), origin in EPSG:5070 snapped to the DOMAIN grid, Newton on.
Eleven stress periods of 1 day, the first steady. UZF covers 400 cells, SFR has 3 reaches, a GHB runs along one edge,
one well extracts 500 m3/d, and OBS records heads. The model converges in 11 of 11 periods at all three closure levels.
Threshold T is 0.01 % of throughput and 1e-3 mm of water per period, applied to each budget at base closure. It was
written before any run: the file self-reports 2026-11-27T21:47:26Z and its mtime matches; mf6 was installed 5.5 minutes
later and the earliest run log is 18 minutes later. That is consistent with pre-declaration, not proof.

The base closure came on the fourth run. Run 1 lacked SFR `TIME_CONVERSION 86400`: the stream lost all its inflow
(5011.87 m3/d) to the aquifer, layer-1 heads rose 2.26 m above land surface, and UZF rejected 472 m3/d of infiltration
in period 1. Runs 1 and 2 also had flopy's 0-based `ivertcon=0` written as 1, which gave a UZF residual of exactly
infiltration / 400 (0.2503 %), over the plan's 0.1 % stop. Both were fixed; how MF6 loses infiltration / 400 with that
input was not traced. Run 3 gave GWF 0.0477 % and 1.562e-3 mm at the original base closure: under the plan's 0.1 % stop,
over T. T was held and the base closure tightened tenfold, so the old base is now the x10 row. Reverting the two input
edits in the current model reproduces the run-1 and run-2 logs to every printed digit. Assertions on the written files
now pin both fixes.

## Q4. Closure refinement

Percent and mm are the worst period. Closure values were parsed from the written `.ims` files.

| level | outer_dvclose m / inner_dvclose m / inner_rclose m3/d | outer iterations | GWF max % | GWF max mm | UZF max mm | SFR max m3/d | max head diff vs x0.1 (m) |
|---|---|---|---|---|---|---|---|
| x10 | 1e-4 / 1e-5 / 1e-2 | 54 | 4.7668e-2 | 1.5622e-3 | 4.0520e-7 | 9.09e-13 | 8.14e-5 |
| x1 (base) | 1e-5 / 1e-6 / 1e-3 | 68 | 3.4142e-3 | 1.3649e-4 | 4.0520e-7 | 9.09e-13 | 5.57e-6 |
| x0.1 | 1e-6 / 1e-7 / 1e-4 | 81 | 4.1491e-4 | 1.3706e-5 | 4.0520e-7 | 9.09e-13 | 0 |

The GWF residual shrinks about tenfold per level. SFR sits below its round-off floor of 2.22e-12 m3/d. At base closure
GWF clears T by 2.9x in percent and 7.3x in mm, roughly one outer iteration; on macOS a miss under 3x would be an
iteration-count effect. The 60-period variant gives GWF 3.858e-3 % (2.59x under T) and 1.879e-4 mm (5.32x), and UZF
4.052e-5 %. With closure loosened 1e4-fold, mf6 still reports normal termination, the GWF residual reaches 8.96 % and
0.319 mm, and the T assertion fails as intended.

## Stopping condition 2: the UZF residual (amendment accepted)

The UZF budget does not meet the pre-registered rule "shrinks between x10 and x0.1 or sits at the round-off floor". Its
worst residual is 1.3128e-3 m3/d (4.05e-7 mm, 4.05e-5 %) at every level, against a floor of 2.88e-11 m3/d. It is
unchanged at x0.01, and at x0.001 per the Debugger. At the 1e-12 level it is non-monotone, and the literal rule flips at
perlen = 7. It grows with ntrailwaves (8.9e-4 at 7, 1.31e-3 at 15, 2.08e-3 at 30, 5.65e-3 m3/d at 100) and with nstp
(1.04e-2 m3/d at nstp 10), and does not respond to nwavesets. In periods 5 to 11 it is identical in all 400 cells
(7.661e-7 m3/d each). No budget term is missing from the sum. The mechanism is unconfirmed without the MF6 source. In mm
the residual is 2468x under T. The shipped UZF assertions are the T bound plus closure independence (relative spread
across levels <= 1e-6; observed 4.2e-9). That is a proposed amendment to the pre-registered rule. The Auditor recommends
it. Decided on 2026-11-30 by Claude, at the PI's request: the PI delegated this call rather than make it. It is accepted because the residual sits 2468x under T in mm and does not move with closure, so
it cannot hide a convergence failure. The mechanism stays unconfirmed and is listed as a follow-up below.

## Q5 and Q6. Reproducibility and the shared library

Two separate runs give byte-identical head files (71,544 bytes), and byte-identical budget and OBS files. Both ran on
the same machine; one more run in a glibc 2.39 container matched the glibc 2.28 host byte for byte. OBS heads match the
binary head file to 7.1e-15 m (tolerance 1e-13 m; the OBS text carries 16 significant digits). The conda package ships
`libmf6.so` (`.pixi/envs/default/lib/libmf6.so`). A modflowapi-stepped run, in a subprocess and a separate directory,
differs from the executable by exactly 0.0 m over 11 periods (bound 1e-9 m). Every control exceeds the bound: API heads
against x10-closure heads differ by 8.07e-5 m, and the Debugger's perturbations of the API copy give 9.8e-3 m (WEL
x1.01), 1.2e-2 m (K x1.01) and 9.8e-7 m (WEL x1.000001). The script only calls `update()`. No value is read through the
API, so the xmipy accessors are untested.

## Q7. pyemu and pestpp (dry solve only, not added)

pestpp 5.2.27 solves and adds only itself. pyemu 1.7 is unsatisfiable: "pyemu>=1.7.0 depends on pandas>=2.3.3,<3",
against pandas 3.0.2, and pixi refuses rather than downgrade. Proposed follow-up: a separate calibration environment.

## Q8. Runtime

The agents read the issue's 60 s bound as covering `tests/test_mf6_smoke.py` alone, not the whole suite; the 399-test
baseline already takes about 87 s in CI. The module has 21 tests. It took 9.1 to 9.6 s at host load 33-100 before the
fix round. After it, wall time was 24.8 to 52.4 s at load 350-380, with about 11 s CPU user time (0.9 s more than
before). Module time on a CI runner: not measured. With BLAS threads capped at 2, the full suite gave 420 passed, 1
skipped, 2 xfailed (399 + 21) in 96.8 s and 98.1 s at load about 33-100, and 556.8 s at load about 350-380. Uncapped,
`pixi run test` did not complete on this shared 48-core host: it stalls on
`tests/test_prior_calibration.py::test_holdout_scores_are_calibrated_when_the_model_is_right`. The Debugger reproduced
the stall in an environment built from the HEAD lock, so it predates this work (BLAS thread oversubscription; the BLAS
packages are identical in both locks). The 399-test baseline was not rerun on its own here. After the fix round the
Debugger ran the module three times: 21 passed each time, in 28.8 to 35.1 s (pytest) and 32.8 to 41.4 s wall at load
about 350, with 11.6 s CPU (user + sys); two of those runs overlapped a full-suite run. It estimates 12 to 20 s on an
unloaded runner, an estimate, not a measurement. Its full suite with threads capped at 2 gave 420 passed, 1 skipped, 2
xfailed in 720.9 s at load 354 to 377. Each of 18 mutations it injected through a scratch plugin (wrong ivertcon,
missing TIME_CONVERSION, UZF residual scaled 1.001x at one level, wrong period length, only outer_dvclose scaled, zero
infiltration, no pulse, well zeroed or removed, convergence check blinded, CONTINUE forced) made its targeted test fail;
two fail by exception (KeyError, flopy ValueError), not by the stated assertion. A Coder micro-fix after that recheck
changed one UZF assertion (it now also passes when every level's UZF residual is at or below its round-off floor), the
lock note and a `ci.yml` comment; the Coder's module and suite reruns after it are in the JSON runtime fields, not here.

## Physics checks and the controls that break them (Debugger)

| assertion | control that makes it fail |
|---|---|
| UZF infiltration volume = rate x area | zero infiltration |
| UZF storage; recharge peak in period 5 for a pulse in period 2; water content after the pulse | zero infiltration, no pulse, or a submerged column |
| SFR loses 51-85 m3/d per reach; leakage >= 1000 x inner_rclose; reach-3 outflow balance | bed K = 0 |
| GHB q = cond x (bhead - h) per cell; discharge sign | bhead above head fails; conductance 0 does not converge |
| WEL 500 m3/d unreduced; drawdown 0.60-0.63 m against a cell 8 rows away | well removed: under 1 mm, opposite sign |
| convergence in every period | outer_maximum=1 gives 0/11 and a nonzero exit; with CONTINUE forced on the check still reports 0/11; `mfsim.nam` has no CONTINUE |
| mf6 present | mf6 off PATH: nonzero exit, locally and on CI; no skip path |

The recharge-peak assertion requires peak UZF-to-GWF recharge above 2 x base infiltration rate x area (observed 19,445
against 6,480 m3/d); with zero infiltration the peak is 4,080.6 m3/d and the assertion fails.

`ci.yml` sets `timeout-minutes: 30` (an estimate; revisit after the first CI run).

## Limitations

Only linux-64 was executed, and there is no macOS CI job (out of scope). The rejected-infiltration path is not
exercised: rejected infiltration is 0 in every period. No value is read through the API. The UZF residual mechanism is
unconfirmed. The T margin at base closure is about one outer iteration. The mf6 version that flopy's definitions target
is not established. No analytic 1-D comparison and no time-step halving were done. The CI timeout is an estimate. The
SFR residual is exactly one ulp of 5000 m3/d (9.09e-13) against a floor of 2.44 ulp (2.22e-12 m3/d); another compiler or
math library on macOS could give 3 ulp and fail that assertion, but the floor was pre-declared, so it was left alone.
The weakest physics margin is the UZF storage pulse, 61,560 against a 32,400 m3/d threshold (1.90x), a deterministic
balance quantity. No CI run has happened: the 30-minute timeout and the module's CI time are unmeasured.

## Open for the human gate

- (a) Lock: the spliced v6 lock stays and `scripts/splice_lock.py` is committed. Decided 2026-11-30 by Claude at the
  PI's request.
- (b) UZF: the amendment is accepted. Decided 2026-11-30 by Claude at the PI's request.
- (c) Proposed follow-ups, none filed: a calibration environment for pyemu and pestpp; a BLAS thread cap for the
  `test_prior_calibration` stall; the UZF trailing-wave residual, which fits under the column test in #302.

## How to rerun

```bash
pixi run pytest tests/test_mf6_smoke.py --durations=0
GAIA_MF6_WRITE_RESULTS=<path> pixi run pytest tests/test_mf6_smoke.py -p no:cacheprovider   # regenerates the JSON
```

