"""Tests for the native MODFLOW 6 corridor model (issue #295): thin-cell merging, the lateral
GHB cut, and the error statistics. Toy grids only; no archive files.

AI-assisted (Claude Code).
"""

from __future__ import annotations

import shutil

import flopy
import numpy as np
import pytest

from src.models import mf6_corridor as mc


def _column(thick, active=None, kh=None, kv=None):
    t = np.asarray(thick, float)
    top = np.array([[100.0]])
    botm = (100.0 - np.cumsum(t)).reshape(-1, 1, 1)
    act = np.ones(t.size, bool) if active is None else np.asarray(active, bool)
    kh = np.arange(1.0, t.size + 1).reshape(-1, 1, 1) if kh is None else np.asarray(kh, float).reshape(-1, 1, 1)
    kv = kh / 10.0 if kv is None else np.asarray(kv, float).reshape(-1, 1, 1)
    return top, botm, act.reshape(-1, 1, 1), kh, kv


def test_merge_groups_thin_cells_with_the_thicker_neighbour_and_keeps_transmissivity():
    top, botm, act, kh, kv = _column([10.0, 0.2, 0.2, 30.0, 0.2])
    m = mc.merge_thin_cells(top, botm, act, kh, kv, np.array([1, 1, 0, 0, 0]), threshold_ft=1.0)
    # layer 1 joins layer 0 (10 ft beats 0.2 ft); layers 2 and 4 join layer 3
    assert m.host[:, 0, 0].tolist() == [0, 0, 3, 3, 3]
    assert m.idomain[:, 0, 0].tolist() == [1, -1, -1, 1, -1]
    assert m.n_merged == 3 and m.n_thin_before == 3 and m.n_thin_after == 0
    thick = mc.cell_tops(top, m.botm) - m.botm
    assert thick[:, 0, 0] == pytest.approx([10.2, 0.0, 0.0, 30.4, 0.0])
    assert m.botm[-1, 0, 0] == botm[-1, 0, 0]                     # the column keeps its bottom
    t = np.array([10.0, 0.2, 0.2, 30.0, 0.2])
    k = np.arange(1.0, 6.0)
    assert m.kh[0, 0, 0] * 10.2 == pytest.approx(1 * 10.0 + 2 * 0.2)
    assert m.kh[3, 0, 0] * 30.4 == pytest.approx((k[2:] * t[2:]).sum())
    assert 30.4 / m.kv[3, 0, 0] == pytest.approx((t[2:] / (k[2:] / 10.0)).sum())
    assert m.icelltype[:, 0, 0].tolist()[0] == 1 and m.icelltype[3, 0, 0] == 0
    assert m.columns_changed == 1


def test_merge_never_crosses_an_inactive_layer_and_leaves_isolated_thin_cells():
    top, botm, act, kh, kv = _column([5.0, 0.2, 5.0, 0.2], active=[1, 1, 0, 1])
    m = mc.merge_thin_cells(top, botm, act, kh, kv, np.zeros(4, int), threshold_ft=1.0)
    assert m.host[:, 0, 0].tolist() == [0, 0, -1, 3]
    assert m.idomain[:, 0, 0].tolist() == [1, -1, 0, 1]
    assert m.n_thin_after == 1                                     # layer 3 has no active neighbour


def test_merge_carries_storage_and_leaves_thick_columns_alone():
    top, botm, act, kh, kv = _column([3.0, 0.5])
    ss = np.array([1e-5, 1e-3]).reshape(-1, 1, 1)
    sy = np.array([0.2, 0.1]).reshape(-1, 1, 1)
    m = mc.merge_thin_cells(top, botm, act, kh, kv, np.zeros(2, int), 1.0, ss=ss, sy=sy)
    assert m.ss[0, 0, 0] == pytest.approx((1e-5 * 3 + 1e-3 * 0.5) / 3.5)
    assert m.sy[0, 0, 0] == pytest.approx((0.2 * 3 + 0.1 * 0.5) / 3.5)
    top, botm, act, kh, kv = _column([3.0, 2.0])
    m = mc.merge_thin_cells(top, botm, act, kh, kv, np.zeros(2, int), 1.0)
    assert m.n_merged == 0 and np.array_equal(m.botm, botm) and np.array_equal(m.kh, kh)


def test_a_confined_placeholder_stack_becomes_one_confined_cell_with_its_transmissivity():
    """Eleven 0.2 ft placeholders over 100 ft of confined bedrock, the lowest two placeholders
    confined (as in the archive's uplands). The stack (2.2 ft) becomes one confined cell between
    the column top and the bedrock, which is left alone. With regional saturated-thickness
    weights (dry convertible placeholders 0, confined ones full) the stack keeps the 80 ft2/d of
    its two confined cells."""
    top, botm, act, kh, kv = _column([0.2] * 11 + [100.0], kh=[200.0] * 11 + [0.0152],
                                     kv=[2000.0] * 11 + [0.00154])
    ic = np.array([1] * 9 + [0, 0, 0])
    m = mc.merge_thin_cells(top, botm, act, kh, kv, ic, threshold_ft=1.0)
    assert m.host[:, 0, 0].tolist() == [0] * 11 + [11] and m.n_merged == 10 and m.n_thin_after == 0
    assert m.idomain[:, 0, 0].tolist() == [1] + [-1] * 10 + [1]
    assert m.icelltype[0, 0, 0] == 0 and m.icelltype[11, 0, 0] == 0
    assert m.kh[11, 0, 0] == pytest.approx(0.0152) and m.kv[11, 0, 0] == pytest.approx(0.00154)
    assert m.kh[0, 0, 0] == pytest.approx(200.0)                   # full-thickness weights
    w = np.array([0.0] * 9 + [0.2, 0.2, 100.0]).reshape(-1, 1, 1)
    m = mc.merge_thin_cells(top, botm, act, kh, kv, ic, 1.0, kh_weight_thickness=w)
    assert m.kh[0, 0, 0] * 2.2 == pytest.approx(2 * 0.2 * 200.0)
    assert m.kv[0, 0, 0] == pytest.approx(2000.0)


def test_convertible_placeholders_join_the_real_cell_and_keep_its_cell_type():
    """The same column with all placeholders convertible: no confined stack forms, every
    placeholder joins the bedrock, which stays confined; with the dry placeholders weighted 0 the
    bedrock keeps its K, and the column keeps its vertical resistance."""
    top, botm, act, kh, kv = _column([0.2] * 11 + [100.0], kh=[200.0] * 11 + [0.0152],
                                     kv=[2000.0] * 11 + [0.00154])
    ic = np.array([1] * 11 + [0])
    m = mc.merge_thin_cells(top, botm, act, kh, kv, ic, threshold_ft=1.0)
    assert m.host[:, 0, 0].tolist() == [11] * 12 and m.n_merged == 11 and m.n_thin_after == 0
    assert m.icelltype[11, 0, 0] == 0
    # full-thickness weights: the placeholders' 440 ft2/d swamp the cell's 1.52 ft2/d
    assert m.kh[11, 0, 0] * 102.2 == pytest.approx(200.0 * 2.2 + 0.0152 * 100.0)
    w = np.array([0.0] * 11 + [100.0]).reshape(-1, 1, 1)
    m = mc.merge_thin_cells(top, botm, act, kh, kv, ic, 1.0, kh_weight_thickness=w)
    assert m.kh[11, 0, 0] * 102.2 == pytest.approx(0.0152 * 100.0)
    assert 102.2 / m.kv[11, 0, 0] == pytest.approx(11 * 0.2 / 2000.0 + 100.0 / 0.00154)


def test_a_convertible_host_divides_by_its_saturated_thickness():
    """A 10 ft convertible cell with the water table 4 ft above its bottom, over a 0.2 ft
    convertible placeholder that is fully saturated. The merged cell keeps the transmissivity at
    those heads, 5 x 4 + 200 x 0.2 = 60 ft2/d, over the 4.2 ft saturated, not over its 10.2 ft."""
    top, botm, act, kh, kv = _column([10.0, 0.2], kh=[5.0, 200.0], kv=[0.5, 20.0])
    w = np.array([4.0, 0.2]).reshape(-1, 1, 1)
    m = mc.merge_thin_cells(top, botm, act, kh, kv, np.array([1, 1]), 1.0, kh_weight_thickness=w)
    assert m.host[:, 0, 0].tolist() == [0, 0] and m.icelltype[0, 0, 0] == 1
    assert m.kh[0, 0, 0] * 4.2 == pytest.approx(5.0 * 4.0 + 200.0 * 0.2)
    assert 10.2 / m.kv[0, 0, 0] == pytest.approx(10.0 / 0.5 + 0.2 / 20.0)


def test_a_column_of_placeholders_only_is_left_thin_and_flagged():
    top, botm, act, kh, kv = _column([0.2, 0.2, 0.2, 0.2])
    m = mc.merge_thin_cells(top, botm, act, kh, kv, np.ones(4, int), threshold_ft=1.0)
    assert len(set(m.host[:, 0, 0].tolist())) == 1 and m.n_thin_after == 1
    assert m.notes["leftover_thin"].sum() == 1


def _toy_mf6(ws, idomain, ghb=None, chd=None, k=5.0, rch=1e-3, nrow=7, ncol=9):
    sim = flopy.mf6.MFSimulation(sim_name="t", sim_ws=str(ws), exe_name="mf6")
    flopy.mf6.ModflowTdis(sim)
    flopy.mf6.ModflowIms(sim, outer_dvclose=1e-9, inner_dvclose=1e-10, rcloserecord=1e-8,
                         linear_acceleration="BICGSTAB", outer_maximum=50, inner_maximum=200)
    gwf = flopy.mf6.ModflowGwf(sim, modelname="t")
    flopy.mf6.ModflowGwfdis(gwf, nlay=1, nrow=nrow, ncol=ncol, delr=100.0, delc=100.0, top=50.0,
                            botm=0.0, idomain=idomain)
    flopy.mf6.ModflowGwfic(gwf, strt=30.0)
    kk = np.full((1, nrow, ncol), k) * (1.0 + 0.1 * np.arange(ncol))      # K varies along rows
    flopy.mf6.ModflowGwfnpf(gwf, icelltype=0, k=kk)
    flopy.mf6.ModflowGwfrcha(gwf, recharge=rch)
    if chd:
        flopy.mf6.ModflowGwfchd(gwf, stress_period_data=chd)
    if ghb:
        flopy.mf6.ModflowGwfghb(gwf, stress_period_data=ghb)
    flopy.mf6.ModflowGwfoc(gwf, head_filerecord="t.hds", saverecord=[("HEAD", "LAST")])
    sim.write_simulation(silent=True)
    ok, _ = sim.run_simulation(silent=True)
    assert ok
    return flopy.utils.HeadFile(str(ws / "t.hds")).get_data(), kk


def test_ghb_cut_reproduces_the_parent_heads_inside(tmp_path):
    """Telescopic consistency: a confined parent solved with fixed heads on its west and east
    edges, then cut to its interior with the lateral GHBs from ``lateral_boundary``, gives the
    parent's heads in every kept cell."""
    assert shutil.which("mf6"), "mf6 must be on PATH (pixi run test)"
    nrow, ncol = 7, 9
    chd = [((0, i, 0), 40.0) for i in range(nrow)] + [((0, i, ncol - 1), 20.0) for i in range(nrow)]
    h_parent, kk = _toy_mf6(tmp_path / "parent", np.ones((1, nrow, ncol), int), chd=chd)
    keep = np.zeros((1, nrow, ncol), bool)
    keep[0, 1:6, 2:7] = True
    recs = mc.lateral_boundary(keep, np.ones_like(keep), h_parent, np.full((nrow, ncol), 50.0),
                               np.zeros((1, nrow, ncol)), kk, np.array([0]), 100.0, 100.0)
    assert len(recs) == 2 * 5 + 2 * 5
    ghb = [(r["cell"], r["bhead"], r["cond"]) for r in recs]
    h_child, _ = _toy_mf6(tmp_path / "child", keep.astype(int), ghb=ghb)
    assert np.abs(h_child[keep] - h_parent[keep]).max() < 1e-6


def test_lateral_boundary_leaves_out_dry_and_flagged_neighbours():
    keep = np.zeros((1, 1, 3), bool)
    keep[0, 0, 1] = True
    heads = np.array([[[1e30, 30.0, 5.0]]])
    recs = mc.lateral_boundary(keep, np.ones_like(keep), heads, np.full((1, 3), 50.0),
                               np.full((1, 1, 3), 10.0), np.ones((1, 1, 3)), np.array([1]), 100.0, 100.0)
    assert recs == []                               # flagged on the west, dry (5 < 10) on the east


def test_lateral_boundary_uses_face_width_over_centre_distance_on_rectangular_cells():
    """Cells 100 ft along a row (delr) and 50 ft along a column (delc), confined, T = 10 ft2/d.
    A face to the next row is 100 ft wide with centres 50 ft apart (C = 20 ft2/d); a face to the
    next column is 50 ft wide with centres 100 ft apart (C = 5 ft2/d)."""
    keep = np.zeros((1, 3, 3), bool)
    keep[0, 1, 1] = True
    heads = np.full((1, 3, 3), 30.0)
    recs = mc.lateral_boundary(keep, np.ones_like(keep), heads, np.full((3, 3), 50.0),
                               np.full((1, 3, 3), 40.0), np.ones((1, 3, 3)), np.array([0]), 100.0, 50.0)
    cond = {r["outside"]: r["cond"] for r in recs}
    assert cond == pytest.approx({(0, 0, 1): 20.0, (0, 2, 1): 20.0, (0, 1, 0): 5.0, (0, 1, 2): 5.0})


def test_lateral_boundary_leaves_out_a_flagged_confined_neighbour():
    """In a confined layer a flagged neighbour still has its full thickness, so only the flag
    check keeps a GHB head of 1e30 out. The other neighbour, with a head below the cell bottom,
    gets a record (the build turns it into a fixed flux)."""
    keep = np.zeros((1, 1, 3), bool)
    keep[0, 0, 1] = True
    heads = np.array([[[1e30, 30.0, 5.0]]])
    recs = mc.lateral_boundary(keep, np.ones_like(keep), heads, np.full((1, 3), 50.0),
                               np.full((1, 1, 3), 10.0), np.ones((1, 1, 3)), np.array([0]), 100.0, 100.0)
    assert [r["outside"] for r in recs] == [(0, 0, 2)] and recs[0]["bhead"] == 5.0


def test_lm_step_holds_a_parameter_on_its_bound_and_matches_bounded_least_squares():
    """A linear problem whose unbounded optimum puts the first parameter at about 3, above its
    bound of 1. With negligible damping the active-set step lands on the bounded least-squares
    solution (scipy's lsq_linear); clipping the unbounded step would not. A parameter that is
    not free does not move."""
    from scipy.optimize import lsq_linear

    from scripts import calibrate_mf6_corridor as cal

    rng = np.random.default_rng(3)
    J = rng.normal(size=(50, 3)) + np.array([1.0, 0.5, 0.0])     # correlated columns
    d = J @ np.array([3.0, 0.5, -0.2]) + 0.01 * rng.normal(size=50)
    lo, hi = np.full(3, -1.0), np.full(3, 1.0)
    x0 = np.zeros(3)
    xn = cal.lm_step(x0, J, J @ x0 - d, 1e-12, np.ones(3, bool), lo, hi)
    ref = lsq_linear(J, d, bounds=(lo, hi), tol=1e-12).x
    assert xn == pytest.approx(ref, abs=1e-8)
    clipped = np.clip(np.linalg.lstsq(J, d, rcond=None)[0], lo, hi)
    assert np.abs(clipped - ref).max() > 0.05
    xf = cal.lm_step(x0, J, J @ x0 - d, 1e-12, np.array([False, True, True]), lo, hi)
    assert xf[0] == 0.0


def test_identifiability_of_a_jacobian_with_orthogonal_columns():
    """Orthogonal columns of norm 3, 2 and 1 (each over 2 rows of 4): singular values 3, 2, 1, one
    parameter per singular vector, so identifiability with k vectors is 1 for the k most
    sensitive parameters and 0 for the rest. A parameter on a bound gets no standard deviation."""
    from scripts import calibrate_mf6_corridor as cal

    a = np.sqrt(0.5)
    J = np.zeros((6, 3))
    J[0:2, 0], J[2:4, 1], J[4:6, 2] = 3 * a, 2 * a, 1 * a
    r = np.array([1.0, -1.0, 0.5, -0.5, 0.0, 0.0])
    out = cal.identifiability(J, r, ["p", "q", "s"])
    assert out["singular_values"] == pytest.approx([3.0, 2.0, 1.0])
    assert out["condition_number"] == pytest.approx(3.0)
    assert out["composite_scaled_sensitivity_ft"]["p"] == pytest.approx(np.sqrt(9.0 / 6.0))
    ident = out["identifiability_by_number_of_singular_vectors"]
    assert ident["1"] == pytest.approx({"p": 1.0, "q": 0.0, "s": 0.0})
    assert ident["2"] == pytest.approx({"p": 1.0, "q": 1.0, "s": 0.0})
    s2 = (r ** 2).sum() / 3
    assert out["ln_multiplier_sd_independent_residuals"]["s"] == pytest.approx(np.sqrt(s2))
    out = cal.identifiability(J, r, ["p", "q", "s"], at_bound=np.array([False, True, False]))
    assert out["ln_multiplier_sd_independent_residuals"]["q"] is None
    assert out["parameters_at_a_bound"] == ["q"]
    assert out["ln_multiplier_sd_independent_residuals"]["p"] == pytest.approx(np.sqrt(s2) / 3.0)


def test_error_stats_and_groups():
    s = mc.stats_by_group(np.array([1.0, 3.0, 2.0]), np.array([0.0, 0.0, 4.0]), np.array([1, 1, 2]))
    assert s["all"]["mean_error_ft"] == pytest.approx(2.0 / 3.0)
    assert s["all"]["mae_ft"] == pytest.approx(2.0)
    assert s["1"]["rmse_ft"] == pytest.approx(np.sqrt(5.0)) and s["2"]["n"] == 1


def test_clip_sfr_keeps_inside_reaches_and_feeds_crossings():
    """Converter toy network cut to columns 3-5: segment 2 and the last reach of diversion
    segment 4 stay. The links from segments 1 and 3 and the diversion are dropped; the crossings
    into reaches 3 and 9 get the given inflows, added to any inflow the reach already has."""
    from scripts import build_mf6_corridor as bc
    from scripts import convert_sepuget_to_mf6 as conv
    from tests.test_usgs_sepuget_model import toy_nwt

    import tempfile
    with tempfile.TemporaryDirectory() as d:
        m = toy_nwt(d)
    sd = m.sfr.segment_data[0].copy()
    sd["flow"][1] = 100.0                                  # segment 2 has its own inflow
    blocks = conv.sfr2_to_mf6(m.sfr.reach_data, sd)
    keep_col = np.zeros((6, 6), bool)
    keep_col[:, 3:] = True
    host = np.broadcast_to(np.arange(3)[:, None, None], (3, 6, 6))
    sb = bc.clip_sfr(blocks, keep_col, host, {3: 500.0, 9: 40.0}, 0, 3)
    assert [p[0] for p in sb["packagedata"]] == [0, 1, 2, 3]
    assert [p[1] for p in sb["packagedata"]] == [(0, 1, 0), (0, 1, 1), (0, 1, 2), (0, 3, 0)]
    con = {c[0]: list(c[1:]) for c in sb["connectiondata"]}
    assert con == {0: [-1], 1: [0, -2], 2: [1], 3: []}
    assert [p[9] for p in sb["packagedata"]] == [1, 2, 1, 0] and sb["diversions"] == []
    inflow = {r[0]: r[2] for r in sb["perioddata"] if r[1] == "inflow"}
    assert inflow == {0: 600.0, 3: 40.0}
    assert sum(1 for r in sb["perioddata"] if r[1] == "inflow") == 2
    assert conv.sfr_reach_cycle(sb["connectiondata"]) == []


def test_validation_blocks_are_fixed_and_spatial():
    from scripts import calibrate_mf6_corridor as cal

    i, j = np.meshgrid(np.arange(416), np.arange(433), indexing="ij")
    v = cal.validation_mask(i.ravel(), j.ravel())
    assert 0.2 < v.mean() < 0.3
    # whole 32 x 32 blocks go to one side
    assert v.reshape(416, 433)[:32, :32].all() and not v.reshape(416, 433)[32:64, :32].any()
    kh, rm = cal.multipliers(np.log([2.0, 1, 1, 1, 1, 1, 0.5, 1.1]))
    assert kh[:4].tolist() == pytest.approx([2.0] * 4) and kh[9:].tolist() == pytest.approx([0.5] * 4)
    assert kh[4:9].tolist() == pytest.approx([1.0] * 5) and rm == pytest.approx(1.1)
