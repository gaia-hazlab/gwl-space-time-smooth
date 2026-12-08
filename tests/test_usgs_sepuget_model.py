"""Tests for the USGS SE Puget Sound model ingest (issue #295). No network and no archive files:
the footprint code runs on synthetic corners and polygons, and the NWT to MF6 conversion runs on
a toy MODFLOW-NWT model built in memory with the same package set as the USGS model (DIS, BAS6,
UPW, RCH with NRCHOP 3, WEL, DRN, GHB, SFR2 with ICALC 0 and one diversion, GAGE).

AI-assisted (Claude).
"""

from __future__ import annotations

import shutil

import flopy
import numpy as np
import pytest
from shapely.geometry import box

from scripts import convert_sepuget_to_mf6 as conv
from src.data import fetch_usgs_sepuget_model as fetch

GEOREF = """# Units: Feet

upper_left  1089289.865537 ft 770802.71513 ft
upper_right 1305789.865537 ft 770802.71513 ft
lower_right 1305789.865537 ft 562802.71513 ft
lower_left  1089289.865537 ft 562802.71513 ft
"""


def test_georef_corners_describe_the_published_grid():
    corners = fetch.parse_georef_corners(GEOREF)
    fetch.check_grid_corners(corners)
    assert corners["lower_left"] == (conv.XLL_FT, conv.YLL_FT)
    poly = fetch.grid_outline(corners)
    assert poly.area == pytest.approx(fetch.NROW * fetch.NCOL * fetch.CELL_FT ** 2, rel=1e-9)


def test_rotated_or_wrong_size_grid_is_refused():
    corners = fetch.parse_georef_corners(GEOREF)
    bad = dict(corners, upper_right=(corners["upper_right"][0] + 500.0, corners["upper_right"][1]))
    with pytest.raises(ValueError):
        fetch.check_grid_corners(bad)
    with pytest.raises(ValueError):
        fetch.parse_georef_corners("upper_left 1 ft 2 ft\n")


def test_overlap_report_fractions_and_places():
    x0, y0, x1, y1 = fetch.CORRIDOR_BBOX
    west_half = box(x0, y0, 0.5 * (x0 + x1), y1)
    quarter = box(x0, 0.5 * (y0 + y1), 0.5 * (x0 + x1), y1)
    rep = fetch.overlap_report(west_half, quarter)
    assert rep["corridor_fraction_in_grid_rectangle"] == pytest.approx(0.5)
    assert rep["corridor_fraction_in_active_area"] == pytest.approx(0.25)
    assert rep["corridor_area_km2"] == pytest.approx(75.0 * 85.0)
    places = rep["places"]
    assert all(p["in_corridor"] for p in places.values())      # the corridor was drawn around them
    assert places["Tacoma"]["in_active_area"] and not places["Paradise"]["in_grid_rectangle"]


def test_safe_extract_refuses_paths_outside_the_target(tmp_path):
    import zipfile

    z = tmp_path / "evil.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("../escaped.txt", "x")
    with pytest.raises(RuntimeError):
        fetch.safe_extract(z, tmp_path / "out")
    assert not (tmp_path / "escaped.txt").exists()


ZB_TEXT = """
     Flow Budget for Zone  1 at Time Step   1 of Stress Period   1
             IN:
             ---
                             WELLS =    90686.
                          RECHARGE =   0.52925E+07
                    STREAM LEAKAGE =   0.48564E+07
                  STREAMFLOW OUT   =   0.18321E+11
                   Zone   2 to   1 =   0.63973E+06
                          Total IN =   0.18340E+11
             OUT:
             ----
                             WELLS =   0.31885E+06
                            DRAINS =   0.36901E+06
                   Zone   1 to   2 =   0.59173E+06
                         Total OUT =   0.19509E+08
     Flow Budget for Zone  2 at Time Step   1 of Stress Period   1
             IN:
                          RECHARGE =   100.0
             OUT:
                   HEAD DEP BOUNDS =   40.0
     Flow Budget for Composite Zone ALLZONES   at Time Step   1 of Stress Period   1
             IN:
                          RECHARGE =   0.52926E+07
             OUT:
                            DRAINS =   0.36901E+06
     Flow Budget for Zone  2 at Time Step   1 of Stress Period   2
             IN:
                          RECHARGE =   7.0
"""


def test_zonebudget_totals_sum_package_terms_over_zones_only():
    t = conv.parse_zonebudget_totals(ZB_TEXT)
    assert t["n_zones"] == 2
    assert t["RCH"] == {"in": pytest.approx(5292600.0), "out": 0.0}
    assert t["WEL"] == {"in": pytest.approx(90686.0), "out": pytest.approx(318850.0)}
    assert t["DRN"]["out"] == pytest.approx(369010.0) and t["GHB"]["out"] == pytest.approx(40.0)
    assert t["SFR"]["in"] == pytest.approx(4856400.0)      # STREAMFLOW OUT and zone exchanges skipped


def test_uppermost_active_layer_and_recharge_records():
    ib = np.ones((3, 2, 2), dtype=int)
    ib[0, 0, 0] = 0
    ib[:, 1, 1] = 0
    rech = np.array([[1.0, 2.0], [0.0, 4.0]])
    assert conv.uppermost_active_layer(ib).tolist() == [[1, 0], [0, -1]]
    assert conv.recharge_records(rech, ib) == [((1, 0, 0), 1.0), ((0, 0, 1), 2.0)]


def test_starting_heads_replace_dry_flags():
    ib = np.array([[[1, 1, 1]], [[1, 0, 1]], [[1, 1, 1]]])
    top = np.array([[10.0, 10.0, 10.0]])
    botm = np.array([[[5.0, 5.0, 5.0]], [[0.0, 0.0, 0.0]], [[-5.0, -5.0, -5.0]]])
    strt = np.array([[[1e30, 7.0, 1e30]], [[-1e30, 999.0, 3.0]], [[2.0, 1.0, 1e30]]])
    out = conv.starting_heads(strt, ib, top, botm)
    # flagged cells take the first unflagged active head below; the bottom one falls back to its top
    assert out.tolist() == [[[2.0, 7.0, 3.0]], [[2.0, 0.0, 3.0]], [[2.0, 1.0, 0.0]]]


# ---------------------------------------------------------------------------------------
# toy NWT model
# ---------------------------------------------------------------------------------------

NLAY, NROW, NCOL, CELL = 3, 6, 6, 500.0


def toy_nwt(ws) -> flopy.modflow.Modflow:
    m = flopy.modflow.Modflow("toy", model_ws=str(ws), version="mfnwt")
    top = np.tile(np.linspace(110.0, 100.0, NCOL), (NROW, 1))
    botm = np.stack([top - 20.0, top - 50.0, top - 100.0])
    flopy.modflow.ModflowDis(m, NLAY, NROW, NCOL, delr=CELL, delc=CELL, top=top, botm=botm,
                             nper=1, perlen=1.0, steady=True, itmuni=4, lenuni=1)
    ib = np.ones((NLAY, NROW, NCOL), dtype=int)
    ib[0, 0, :] = 0                       # recharge in row 0 must land in layer 2
    ib[:, 5, 5] = 0                       # a column with no active cell
    strt = np.broadcast_to(top - 5.0, ib.shape).copy()
    strt[1, 2, 2] = 1e30                  # dry flag, as in the archived heads
    flopy.modflow.ModflowBas(m, ibound=ib, strt=strt, hnoflo=999.0)
    vka = np.full((NLAY, NROW, NCOL), 10.0)
    flopy.modflow.ModflowUpw(m, laytyp=[1, 3, 0], layvka=1, hk=[20.0, 5.0, 1.0], vka=vka)
    flopy.modflow.ModflowNwt(m)
    flopy.modflow.ModflowRch(m, nrchop=3, rech=0.004)
    flopy.modflow.ModflowWel(m, stress_period_data={0: [[2, 3, 1, -5000.0], [0, 0, 0, -1.0]]},
                             options=["SPECIFY 0.1 0"])
    m.wel.phiramp = 0.1
    flopy.modflow.ModflowDrn(m, stress_period_data={0: [[0, 4, c, 104.0 - c, 400.0] for c in range(5)]})
    flopy.modflow.ModflowGhb(m, stress_period_data={0: [[1, r, 5, 95.0, 50.0] for r in range(5)]})

    # segment 1 (row 1, cols 0-2) -> segment 2 (row 1, cols 3-5); segment 3 (row 2) joins 2 as a
    # tributary; segment 4 (row 3, cols 2-3) diverts up to 2000 ft3/d from the end of segment 1.
    cells = {1: [(1, c) for c in (0, 1, 2)], 2: [(1, c) for c in (3, 4, 5)],
             3: [(2, c) for c in (1, 2)], 4: [(3, c) for c in (2, 3)]}
    rd = flopy.modflow.ModflowSfr2.get_empty_reach_data(sum(len(v) for v in cells.values()))
    n = 0
    for s, rc in cells.items():
        for r, (i, j) in enumerate(rc, start=1):
            rd[n] = tuple([0] * len(rd.dtype))
            rd["k"][n], rd["i"][n], rd["j"][n] = 0, i, j
            rd["iseg"][n], rd["ireach"][n] = s, r
            rd["rchlen"][n], rd["strtop"][n] = 500.0 + 10 * r, top[i, j] - 2.0
            rd["slope"][n], rd["strthick"][n], rd["strhc1"][n] = 1e-3, 1.0, 0.5
            n += 1
    sd = flopy.modflow.ModflowSfr2.get_empty_segment_data(4)
    sd["nseg"] = [1, 2, 3, 4]
    sd["icalc"] = 0
    sd["outseg"] = [2, 0, 2, 0]
    sd["iupseg"] = [0, 0, 0, 1]
    sd["iprior"] = [0, 0, 0, 0]
    sd["flow"] = [50000.0, 0.0, 8000.0, 2000.0]
    sd["width1"], sd["width2"] = [10.0, 20.0, 5.0, 3.0], [20.0, 20.0, 5.0, 3.0]
    sd["depth1"], sd["depth2"] = [1.0, 2.0, 0.5, 0.5], [2.0, 2.0, 0.5, 0.5]
    flopy.modflow.ModflowSfr2(m, nstrm=len(rd), nss=4, const=128390.4, dleak=1e-4, isfropt=1,
                              reachinput=True, reach_data=rd, segment_data={0: sd})
    flopy.modflow.ModflowGage(m, numgage=1, gage_data=[[2, 3, 55, 0]], files=["toy.gage"])
    return m


def test_sfr2_icalc0_becomes_simple_reaches_with_diversion(tmp_path):
    m = toy_nwt(tmp_path)
    b = conv.sfr2_to_mf6(m.sfr.reach_data, m.sfr.segment_data[0])
    assert b["first"] == {1: 0, 2: 3, 3: 6, 4: 8} and b["last"] == {1: 2, 2: 5, 3: 7, 4: 9}
    assert b["diversions"] == [(2, 0, 8, "UPTO")]
    con = {c[0]: list(c[1:]) for c in b["connectiondata"]}
    assert con[2] == [1, -3, -8]            # end of segment 1: main stem and the diversion
    assert sorted(con[3]) == [-4, 2, 7]     # head of segment 2: segment 1, tributary 3, then on
    assert con[8] == [2, -9] and con[5] == [4]
    pk = {p[0]: p for p in b["packagedata"]}
    assert pk[2][-1] == 1 and pk[8][-2] == 0.0 and pk[3][-2] == 1.0     # ndv, ustrf
    assert all(p[-3] == len(con[p[0]]) for p in b["packagedata"])        # ncon
    # width and depth interpolate to reach midpoints along segment 1 (lengths 510, 520, 530 ft)
    frac = (np.cumsum([510.0, 520.0, 530.0]) - np.array([255.0, 260.0, 265.0])) / 1560.0
    assert [pk[r][3] for r in (0, 1, 2)] == pytest.approx(10.0 + 10.0 * frac)
    stage = {r[0]: r[2] for r in b["perioddata"] if r[1] == "stage"}
    assert stage[0] == pytest.approx(pk[0][5] + 1.0 + frac[0])
    assert sum(1 for r in b["perioddata"] if r[1:] == ("status", "simple")) == 10
    assert (2, "diversion", 0, 2000.0) in b["perioddata"]
    assert (0, "inflow", 50000.0) in b["perioddata"] and (6, "inflow", 8000.0) in b["perioddata"]


def test_sfr2_outflow_into_a_diversion_segment_leaves_the_network(tmp_path):
    """GWF2SFR7FM gives a diversion segment the diverted flow only. With segment 1 draining into
    its own diversion (segment 4) and tributary 3 doing the same, MF6 needs a sink reach below
    segment 1 to carry off what the diversion leaves, and segment 3 simply ends."""
    m = toy_nwt(tmp_path)
    sd = m.sfr.segment_data[0].copy()
    sd["outseg"] = [4, 0, 4, 0]
    b = conv.sfr2_to_mf6(m.sfr.reach_data, sd)
    assert b["outflow_lost_into_diversion_segment"] == [(1, 4), (3, 4)]
    assert b["sink_reaches"] == [10] and len(b["packagedata"]) == 11
    con = {c[0]: list(c[1:]) for c in b["connectiondata"]}
    assert con[2] == [1, -8, -10] and con[10] == [2] and con[7] == [6] and con[8] == [2, -9]
    sink = b["packagedata"][10]
    assert sink[7] == 0.0 and sink[-2] == 1.0 and sink[1] == b["packagedata"][2][1]   # rhk, ustrf, cell
    assert b["packagedata"][8][-2] == 0.0                                             # diversion target


def test_sfr2_other_icalc_is_refused(tmp_path):
    m = toy_nwt(tmp_path)
    sd = m.sfr.segment_data[0].copy()
    sd["icalc"][1] = 2
    with pytest.raises(NotImplementedError):
        conv.sfr2_to_mf6(m.sfr.reach_data, sd)


def test_sfr_reach_cycle_finds_loops_and_passes_trees():
    tree = [(0, -1), (1, 0, -2), (2, 1, 3), (3, -2)]
    assert conv.sfr_reach_cycle(tree) == []
    loop = [(0, -1), (1, 0, 3, -2), (2, 1, -3), (3, 2, -1)]
    assert sorted(conv.sfr_reach_cycle(loop)) == [1, 2, 3]
    assert conv.sfr_reach_cycle([(0, 0, -0)]) == [] and conv.sfr_reach_cycle([(0, -0)]) == []


def test_converted_toy_network_is_acyclic(tmp_path):
    m = toy_nwt(tmp_path)
    b = conv.sfr2_to_mf6(m.sfr.reach_data, m.sfr.segment_data[0])
    assert conv.sfr_reach_cycle(b["connectiondata"]) == []


def _self_loop_toy(tmp_path, move_last_reach: bool):
    """Toy network where segment 3 drains into itself (as archive segment 471 does). With
    ``move_last_reach`` its last reach sits in the cell of the first reach of segment 2, which is
    then a headwater segment, as archive segment 472 is."""
    m = toy_nwt(tmp_path)
    rd = m.sfr.reach_data.copy()
    sd = m.sfr.segment_data[0].copy()
    sd["outseg"] = [0, 0, 3, 0]
    if move_last_reach:
        last3 = np.nonzero((rd["iseg"] == 3) & (rd["ireach"] == 2))[0][0]
        first2 = np.nonzero((rd["iseg"] == 2) & (rd["ireach"] == 1))[0][0]
        rd["i"][last3], rd["j"][last3] = rd["i"][first2], rd["j"][first2]
        assert rd["strtop"][first2] <= rd["strtop"][last3]
    return rd, sd


def test_self_loop_is_refused_then_routed_to_the_segment_it_joins(tmp_path):
    rd, sd = _self_loop_toy(tmp_path, move_last_reach=True)
    with pytest.raises(ValueError, match="closed loop"):
        conv.sfr2_to_mf6(rd, sd)
    fixed, fixes = conv.repair_self_loops(rd, sd)
    assert fixed["outseg"].tolist() == [0, 0, 2, 0] and sd["outseg"].tolist() == [0, 0, 3, 0]
    assert len(fixes) == 1 and fixes[0]["segment"] == 3 and fixes[0]["outseg"] == 2
    b = conv.sfr2_to_mf6(rd, fixed)
    con = {c[0]: list(c[1:]) for c in b["connectiondata"]}
    assert -3 in con[7] and 7 in con[3]            # last reach of 3 feeds the first reach of 2
    assert conv.sfr_reach_cycle(b["connectiondata"]) == []


def test_self_loop_without_a_joining_headwater_becomes_terminal(tmp_path):
    rd, sd = _self_loop_toy(tmp_path, move_last_reach=False)
    fixed, fixes = conv.repair_self_loops(rd, sd)
    assert fixed["outseg"].tolist() == [0, 0, 0, 0] and fixes[0]["outseg"] == 0
    b = conv.sfr2_to_mf6(rd, fixed)
    con = {c[0]: list(c[1:]) for c in b["connectiondata"]}
    assert con[7] == [6]                            # the loop's last reach now ends the network


def test_repair_leaves_a_network_without_self_loops_unchanged(tmp_path):
    m = toy_nwt(tmp_path)
    fixed, fixes = conv.repair_self_loops(m.sfr.reach_data, m.sfr.segment_data[0])
    assert fixes == [] and np.array_equal(fixed, m.sfr.segment_data[0])


def test_toy_model_converts_runs_and_balances(tmp_path):
    """End to end on the toy model: MF6 accepts the converted input, converges, the budget
    closes, and the stream network routes the water the SFR2 input describes."""
    assert shutil.which("mf6"), "mf6 must be on PATH (pixi run test)"
    m = toy_nwt(tmp_path / "nwt")
    sim, notes = conv.build_mf6(m, tmp_path / "mf6", outer_dvclose=1e-6, inner_dvclose=1e-7,
                                inner_rclose=1e-4)
    sim.write_simulation(silent=True)
    ok, _ = sim.run_simulation(silent=True)
    assert ok
    assert notes["starting_heads_dry_flags_replaced"] == 1
    assert notes["records_dropped_in_inactive_cells"]["WEL"] == 1
    assert notes["sfr"] == {"reaches": 10, "diversions": 1, "status": "SIMPLE (ICALC = 0)", "gages": 1}

    bud = conv.mf6_budget(tmp_path / "mf6" / "ses.lst")
    assert abs(bud["percent_discrepancy"]) < 0.01
    # recharge: 0.004 ft/d on the 35 columns that have an active cell
    assert bud["RCH"]["in"] == pytest.approx(0.004 * 35 * CELL * CELL, rel=1e-6)
    assert bud["WEL"]["out"] == pytest.approx(5000.0, rel=1e-6)

    heads = flopy.utils.HeadFile(str(tmp_path / "mf6" / "ses.hds")).get_data()
    assert np.all(np.abs(heads[m.bas6.ibound.array != 0]) < 1e3)
    # recharge over the inactive layer-1 row reached layer 2: heads there respond
    assert np.all(heads[0, 0, :] > 1e20) and np.all(np.abs(heads[1, 0, :]) < 1e3)

    obs = np.genfromtxt(tmp_path / "mf6" / "ses.sfr.obs.csv", delimiter=",", names=True)
    sfr_bud = np.genfromtxt(tmp_path / "mf6" / "ses.sfr.bud.csv", delimiter=",", names=True)
    assert float(sfr_bud["EXTINFLOW_IN"]) == pytest.approx(58000.0)
    # The gauge sits on the last reach of segment 2. What passes it, plus the 2000 ft3/d diverted
    # into segment 4 and whatever segment 4 gains or loses on the way out, is the external outflow.
    gauge = -float(obs["GAGE1"])
    assert 0.0 < gauge < float(sfr_bud["EXTOUTFLOW_OUT"])
    assert float(sfr_bud["EXTOUTFLOW_OUT"]) == pytest.approx(
        58000.0 + float(sfr_bud["GWF_IN"]) - float(sfr_bud["GWF_OUT"]), rel=1e-9)
    # the aquifer's SFR term mirrors the stream's GWF term
    assert bud["SFR"]["out"] - bud["SFR"]["in"] == pytest.approx(
        float(sfr_bud["GWF_IN"]) - float(sfr_bud["GWF_OUT"]), rel=1e-4)


def test_alt_cell_averaging_is_checked_and_passed_only_when_set(tmp_path):
    """No MF6 run: build_mf6 refuses an unknown NPF averaging, upper-cases a valid one, and
    leaves the option out of NPF when it is not set."""
    m = toy_nwt(tmp_path / "nwt")
    with pytest.raises(ValueError, match="alt_cell_averaging"):
        conv.build_mf6(m, tmp_path / "bad", alt_cell_averaging="HARMONIC")
    sim, notes = conv.build_mf6(m, tmp_path / "amt", alt_cell_averaging="amt-hmk")
    assert notes["alternative_cell_averaging"] == "AMT-HMK"
    assert sim.get_model("ses").npf.alternative_cell_averaging.get_data().upper() == "AMT-HMK"
    sim, notes = conv.build_mf6(m, tmp_path / "harm")
    assert "alternative_cell_averaging" not in notes
    assert sim.get_model("ses").npf.alternative_cell_averaging.get_data() is None


def test_head_difference_stats():
    ref = np.zeros((1, 2, 2))
    new = np.array([[[1.0, -3.0], [0.5, 100.0]]])
    mask = np.array([[[True, True], [True, False]]])
    s = conv.head_difference_stats(new, ref, mask)
    assert s["n"] == 3 and s["max_abs_ft"] == 3.0 and s["median_abs_ft"] == 1.0
    assert s["median_ft"] == 0.5 and s["fraction_within_1ft"] == pytest.approx(2 / 3)


def test_sfr2_icalc1_becomes_active_manning_reaches(tmp_path):
    m = toy_nwt(tmp_path)
    sd = m.sfr.segment_data[0].copy()
    sd["icalc"][1], sd["roughch"][1] = 1, 0.03          # segment 2: reaches 3-5
    b = conv.sfr2_to_mf6(m.sfr.reach_data, sd)
    pk = {p[0]: p for p in b["packagedata"]}
    status = {r[0]: r[2] for r in b["perioddata"] if r[1] == "status"}
    stage = {r[0] for r in b["perioddata"] if r[1] == "stage"}
    assert [status[r] for r in range(10)] == ["simple"] * 3 + ["active"] * 3 + ["simple"] * 4
    assert not stage & {3, 4, 5} and {0, 1, 2, 6} <= stage
    assert [pk[r][8] for r in (3, 4, 5)] == pytest.approx([0.03] * 3) and pk[0][8] == conv.DEFAULT_MANNING
    assert b["icalc"].tolist() == [0, 0, 0, 1, 1, 1, 0, 0, 0, 0]
    sd["roughch"][1] = 0.0
    with pytest.raises(ValueError, match="ROUGHCH"):
        conv.sfr2_to_mf6(m.sfr.reach_data, sd)


def test_icalc1_reach_depth_follows_the_sfr2_manning_equation(tmp_path):
    """End to end: with segment 2 in ICALC = 1, MF6 puts each of its reaches at the depth
    d = (Q_mid * n / (CONST * w * S**0.5))**0.6 that GWF2SFR7FM uses, with CONST = 128390.4
    (feet, days) and Q_mid the mean of the reach inflow and outflow."""
    assert shutil.which("mf6"), "mf6 must be on PATH (pixi run test)"
    m = toy_nwt(tmp_path / "nwt")
    m.sfr.segment_data[0]["icalc"][1] = 1
    m.sfr.segment_data[0]["roughch"][1] = 0.03
    sim, notes = conv.build_mf6(m, tmp_path / "mf6", outer_dvclose=1e-6, inner_dvclose=1e-7,
                                inner_rclose=1e-4)
    assert notes["sfr"]["status"] == "7 SIMPLE (ICALC = 0), 3 ACTIVE (ICALC = 1, Manning)"
    assert notes["sfr"]["length_conversion"] ** (1 / 3) * 86400.0 == pytest.approx(128390.4, rel=1e-12)
    sfr = sim.get_model("ses").sfr
    obs = [(f"{v}{r}", v, (r,)) for r in (3, 4, 5) for v in ("depth", "upstream-flow", "downstream-flow")]
    sfr.obs.initialize(filename="ses.sfr.obs", print_input=False, continuous={"manning.csv": obs})
    sim.write_simulation(silent=True)
    ok, _ = sim.run_simulation(silent=True)
    assert ok
    out = np.genfromtxt(tmp_path / "mf6" / "manning.csv", delimiter=",", names=True)
    pk = {p[0]: p for p in conv.sfr2_to_mf6(m.sfr.reach_data, m.sfr.segment_data[0])["packagedata"]}
    for r in (3, 4, 5):
        q_up, q_down = abs(float(out[f"UPSTREAMFLOW{r}"])), abs(float(out[f"DOWNSTREAMFLOW{r}"]))
        assert q_up > 1e4 and q_down > 1e4
        width, slope = pk[r][3], pk[r][4]
        expected = (0.5 * (q_up + q_down) * 0.03 / (128390.4 * width * slope ** 0.5)) ** 0.6
        assert float(out[f"DEPTH{r}"]) == pytest.approx(expected, rel=1e-4)


def test_write_nwt_copy_cuts_periods_and_never_touches_the_archive(tmp_path):
    src = tmp_path / "archive" / "SES_tr"
    src.mkdir(parents=True)
    (tmp_path / "archive" / "externalfiles").mkdir()
    nam = "LIST 7 ..\\..\\output\\output.SES_tr\\SES_tr.lst\nDIS 29 SES_tr.dis\nHOB 16 SES_tr.hob\nWEL 12 SES_tr.wel\n"
    dis = "# comment\n 13  416  433  132  4  1\n 0 0 0\n  31.0  1  1.0  TR\n"
    (src / "SES_tr.nam").write_text(nam)
    (src / "SES_tr.dis").write_text(dis)
    (src / "SES_tr.wel").write_text("wel\n")
    (src / "SES_tr.hob").write_text("hob\n")
    out = conv.write_nwt_copy(src, tmp_path / "copy", nper=3)
    assert out == tmp_path / "copy" / "model" / "SES_tr"
    assert (out / "SES_tr.nam").read_text() == ("LIST 7 ../../output/output.SES_tr/SES_tr.lst\n"
                                                 "DIS 29 SES_tr.dis\nWEL 12 SES_tr.wel\n")
    assert (out / "SES_tr.dis").read_text().splitlines()[1].split() == ["13", "416", "433", "3", "4", "1"]
    assert not (out / "SES_tr.dis").is_symlink() and (out / "SES_tr.wel").is_symlink()
    assert (tmp_path / "copy" / "output" / "output.SES_tr").is_dir()
    assert (tmp_path / "copy" / "model" / "externalfiles").is_symlink()
    # a second call without truncation replaces the cut DIS with a link and writes nothing back
    out = conv.write_nwt_copy(src, tmp_path / "copy")
    assert (out / "SES_tr.dis").is_symlink() and "HOB" in (out / "SES_tr.nam").read_text()
    conv.write_nwt_copy(src, tmp_path / "copy", nper=2)
    assert (src / "SES_tr.dis").read_text() == dis and (src / "SES_tr.nam").read_text() == nam
    with pytest.raises(ValueError, match="fewer than"):
        conv.write_nwt_copy(src, tmp_path / "copy2", nper=200)
