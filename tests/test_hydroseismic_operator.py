"""Tests for the state -> band dv/v operator (src/models/hydroseismic_operator.py, Stage 1).

The design (docs/reviews/2026-12-06-dvv-assimilation-design/README.md, Stage 1) lists four tests:
a uniform dln Vs = eps gives dv/v_b = eps in every band; the kernel agrees with a direct disba run
on a perturbed Vs(z); the signs (water table up gives dv/v < 0, snow load gives dv/v > 0); the
water-table response in sediment against the audit probe's 0.08-0.10 % per m at 1.4-2.8 Hz, or an
explanation of the difference. The kernels here use a coarser layer grid than the default, so the
whole file runs in a few seconds.

Written with AI assistance (Claude Code), task C of the overnight run of 2026-12-07.
"""
from __future__ import annotations

import numpy as np
import pytest

from src.models import hydroseismic_operator as hso
from src.models import near_surface_mechanics as nsm

LAYERS = ((0.0, 5.0, 0.5), (5.0, 30.0, 2.5), (30.0, 100.0, 10.0), (100.0, 600.0, 50.0),
          (600.0, 2000.0, 200.0))


@pytest.fixture(scope="module")
def sediment():
    """The audit probe's sediment column: lithology 0, soil 1.5 m, theta_sat 0.45, theta_wp 0.10,
    sand 40 %, clay 20 %, Vs30 400 m/s, reference water table 5 m, theta 0.25."""
    st = nsm.ColumnStatic.from_solus([0], [1.5], [0.45], [0.10], [40.0], [20.0])
    model = hso.reference_model(st, 400.0, 0.25, 5.0, layers=LAYERS)
    bk = hso.build_band_kernels(model, n_freq=2)
    return st, model, bk


@pytest.fixture(scope="module")
def bedrock():
    """A fractured-bedrock column (lithology 1), the Stage 1 table's class Vs30 747 m/s, reference
    water table 5 m. Added after the pre-PR review: the finite-difference check had run on sediment
    only."""
    st = nsm.ColumnStatic.from_solus([1], [1.5], [0.45], [0.10], [40.0], [20.0])
    model = hso.reference_model(st, 747.0, 0.25, 5.0, layers=LAYERS)
    bk = hso.build_band_kernels(model, n_freq=2)
    return st, model, bk


def _direct_band_dvv(model, bk, dlnvs):
    """dv/v_b from direct disba runs on Vs(z) exp(+-dlnvs): central difference of ln c at each band
    frequency, divided by that frequency's kernel sum (the normalisation), averaged over the band."""
    out = []
    for b, fs in enumerate(bk.freqs_hz):
        r = []
        for j, f in enumerate(fs):
            cp = hso.phase_velocity(model.scaled_vs(np.exp(dlnvs)), [f])[0]
            cm = hso.phase_velocity(model.scaled_vs(np.exp(-dlnvs)), [f])[0]
            r.append(0.5 * np.log(cp / cm) / bk.raw_sum[b, j])
        out.append(np.mean(r))
    return np.array(out)


def test_uniform_eps_gives_eps_in_every_band(sediment):
    _, _, bk = sediment
    assert bk.K.shape[0] == 3
    eps = 3e-3
    np.testing.assert_allclose(bk.K @ np.full(bk.K.shape[1], eps), eps, rtol=1e-12)
    # and the same through disba: Vs scaled uniformly, Vp and rho fixed
    direct = _direct_band_dvv(sediment[1], bk, np.full(bk.K.shape[1], eps))
    np.testing.assert_allclose(direct, eps, rtol=2e-3)


@pytest.mark.parametrize("column", ["sediment", "bedrock"])
@pytest.mark.parametrize("case", ["top_5m", "5_to_30m", "water_table_rise"])
def test_kernel_matches_direct_disba_run(request, column, case):
    """Finite-difference check (#247): K_b @ dlnVs against disba on the perturbed profile."""
    st, model, bk = request.getfixturevalue(column)
    z = bk.z_mid_m
    if case == "top_5m":
        d = np.where(z < 5.0, 5e-3, 0.0)
    elif case == "5_to_30m":
        d = np.where((z >= 5.0) & (z < 30.0), 5e-3, 0.0)
    else:
        op = hso.HydroSeismicObservationOperator(st, [bk], [0.25], [5.0])
        d = np.zeros(len(z))
        d[:-1][op._cols[0]["keep"]] = op.delta_ln_vs(0, [0.25], [4.0])[0]
    d[-1] = 0.0
    pred = bk.K @ d
    direct = _direct_band_dvv(model, bk, d)
    np.testing.assert_allclose(pred, direct, rtol=5e-3)


def test_kernel_rows_are_positive_and_stored_diagnostics_are_sane(sediment):
    _, _, bk = sediment
    assert (bk.K[:, :-1] > -1e-4).all()                  # phase-velocity Vs kernels: no negative lobes
    assert np.all(np.diff(bk.peak_depth_m()) < 0)        # higher band, shallower peak
    assert np.all(np.diff(bk.fraction_above(5.0)) > 0)
    assert ((bk.vs_share > 0.9) & (bk.vs_share < 1.0)).all()


def test_signs_water_table_up_snow_load_and_reference(sediment):
    st, _, bk = sediment
    op = hso.HydroSeismicObservationOperator(st, [bk], [0.25], [5.0])
    np.testing.assert_allclose(op.band_dvv(0, [0.25], [5.0]), 0.0, atol=1e-15)   # reference state
    assert (op.band_dvv(0, [0.25], [4.0]) < 0).all()      # water table up 1 m: slower
    assert (op.band_dvv(0, [0.25], [6.0]) > 0).all()      # water table down: faster
    assert (op.band_dvv(0, [0.25], [5.0], swe_mm=200.0) > 0).all()   # snow load: faster
    assert (op.band_dvv(0, [0.35], [5.0]) < 0).all()      # wetter root zone: slower
    # members are independent rows; a vector of states gives the same as one at a time
    many = op.band_dvv(0, [0.25, 0.30, 0.35], [4.0, 5.0, 6.0], swe_mm=[0.0, 50.0, 0.0])
    one = op.band_dvv(0, [0.30], [5.0], swe_mm=50.0)
    np.testing.assert_allclose(many[1], one[0], rtol=1e-12)


def test_stress_exponent_scales_the_saturated_response(sediment):
    """Below the water table dln Vs is (n_s/2) dln sigma', so n_s = 1/2 against 1/3 is 1.5x there."""
    st, _, bk = sediment
    lo = hso.HydroSeismicObservationOperator(st, [bk], [0.25], [5.0], n_s=1 / 3)
    hi = hso.HydroSeismicObservationOperator(st, [bk], [0.25], [5.0], n_s=0.5)
    dlo = lo.delta_ln_vs(0, [0.25], [4.0])[0]
    dhi = hi.delta_ln_vs(0, [0.25], [4.0])[0]
    z = lo._cols[0]["z"]
    deep = z > 6.0                     # saturated in both states; density unchanged there
    np.testing.assert_allclose(dhi[deep] / dlo[deep], 1.5, rtol=1e-9)


def test_water_table_response_in_sediment_against_the_audit_probe(sediment):
    """The audit probe (code_audit.md 3.2) gave -0.100 and -0.082 % per m at 1.41 and 2.83 Hz with
    codameter's kernels (group-velocity based, abs-normalised, on a 50 m layer of 400 m/s). This
    operator differs in the kernel (phase velocity, unit sum) and in Vs0 (column_properties gradient,
    so more weight in the top 30 m at 2-4 Hz); docs/dvv_operator.md gives the numbers side by side.
    Pinned: same order of magnitude (within a factor of 2 of 0.08-0.10 % per m) and the values this
    grid gives, so a change in the physics shows up here."""
    st, _, bk = sediment
    op = hso.HydroSeismicObservationOperator(st, [bk], [0.25], [5.0])
    dwt, _ = op.response_per_unit(0, 5.0, 0.25, d_wt=-1.0)
    pct = -100.0 * dwt
    assert 0.04 <= pct[0] <= 0.20 and 0.04 <= pct[1] <= 0.20
    np.testing.assert_allclose(pct, [0.068, 0.141, 0.409], rtol=0.05)


@pytest.mark.parametrize("lith,vs30", [(0, 487.0), (1, 747.0), (2, 744.0), (3, 900.0), (1, 1500.0)])
def test_reference_profile_has_no_velocity_or_density_drop_below_30m(lith, vs30):
    """The deep profile joins the 30 m column without a drop in Vs, Vp or density and never decreases
    below it (a Vp/density drop at the join and a Vs cap below 2 Vs30 were both bugs, 2026-12-07)."""
    st = nsm.ColumnStatic.from_solus([lith], [1.5], [0.45], [0.10], [40.0], [20.0])
    m = hso.reference_model(st, vs30, 0.25, 5.0, layers=LAYERS)
    _, z = hso.layer_grid(LAYERS)
    deep = np.r_[z >= hso.TOP_M, True]                   # layers below 30 m and the half-space
    first = int(np.argmax(deep))
    for name in ("vs", "vp", "rho"):
        v = getattr(m, name)
        assert v[first] >= v[first - 1], (name, v[first - 1], v[first])
        assert np.all(np.diff(v[deep]) >= 0), name


def test_unknown_lithology_is_refused():
    st = nsm.ColumnStatic.from_solus([0], [1.5], [0.45], [0.10], [40.0], [20.0])
    st.lithology[:] = 99
    with pytest.raises(ValueError, match="no material"):
        hso.reference_model(st, 400.0, 0.25, 5.0, layers=LAYERS)


def test_root_zone_response_is_continuous_down_to_residual_theta(sediment):
    """From theta_r to 0.30 the 4-8 Hz dv/v has no step: the suction cap once made S_e psi fall to
    1.5 kPa between the cap and theta_r, a 0.3 % jump."""
    st, _, bk = sediment
    op = hso.HydroSeismicObservationOperator(st, [bk], [0.25], [5.0])
    th = np.linspace(float(st.theta_r_soil[0]), 0.30, 151)
    d = op.band_dvv(0, th, np.full(th.size, 5.0))[:, 2]
    assert np.all(np.isfinite(d))
    assert np.max(np.abs(np.diff(d))) < 2e-4, np.max(np.abs(np.diff(d)))


def test_love_kernel_sums_to_c_over_u_and_sits_shallower_than_rayleigh(sediment):
    """``phase_kernel(wave="love")``, added 2026-12-09. A Love wave's phase velocity depends on Vs
    and density only, so scaling every Vs by (1 + eps) at a fixed frequency changes c by eps c/U
    (Section 2 of docs/dvv_operator.md): the kernel sums to c/U, with c/U = 1 - dln c/dln f from
    disba. At the same frequency the Love kernel puts more weight in the top 5 m than the Rayleigh
    kernel."""
    from disba import PhaseDispersion
    _, model, _ = sediment
    f = 6.0
    kl, _ = hso.phase_kernel(model, f, wave="love")
    kr, _ = hso.phase_kernel(model, f)
    t = np.sort(1.0 / np.array([f * 1.01, f / 1.01]))          # t[0]: the higher frequency
    c_hi, c_lo = PhaseDispersion(*model.disba_arrays())(t, mode=0, wave="love").velocity
    c_over_u = 1.0 - np.log(c_hi / c_lo) / np.log(1.01 ** 2)
    assert abs(kl.sum() / c_over_u - 1.0) < 2e-3
    top5 = np.cumsum(model.thickness_m)[:-1] <= 5.0 + 1e-9
    share = lambda k: k[:-1][top5].sum() / k.sum()
    assert share(kl) > share(kr)
