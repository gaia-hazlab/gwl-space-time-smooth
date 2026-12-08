"""Tests for the MODFLOW 6 ensemble runner (issue #289, first part): members advanced together
through the MODFLOW 6 API equal the same simulations run alone, stay independent, and the storage
ledger uses MODFLOW 6's own storage function. Toy models only: the #275 smoke fixture and a single
column. AI-assisted (Claude Code).
"""

from __future__ import annotations

import flopy
import numpy as np
import pandas as pd

from src.models import mf6_ensemble as me
from tests.fixtures import mf6_smoke as fx

NPER = 4


def _smoke(ws, well_rate):
    fx.build_mf6_smoke(ws, nper=NPER, well_rate=well_rate)


def _run(work, rates, update=None):
    """Advance an ensemble of smoke models period by period; heads of every member after every
    period. ``update(ens, period)`` may write heads between periods."""
    out = []
    with me.Ensemble(_smoke, [{"well_rate": q} for q in rates], work) as ens:
        for _ in range(NPER):
            k = ens.advance()
            out.append([ens.get_heads(i) for i in range(len(rates))])
            if update is not None:
                update(ens, k)
    return out


def test_no_update_matches_independent_runs_bit_for_bit(tmp_path):
    rates = [-500.0, -700.0, -900.0]
    together = _run(tmp_path / "together", rates)
    for n, q in enumerate(rates):
        alone = _run(tmp_path / f"alone{n}", [q])
        for k in range(NPER):
            assert np.array_equal(together[k][n], alone[k][0], equal_nan=True)
    # and the members do differ, so the comparison is not vacuous
    assert np.nanmax(np.abs(together[-1][0] - together[-1][2])) > 0.1


def test_ensemble_heads_equal_the_mf6_executable_bit_for_bit(tmp_path):
    """The same smoke models run by the ``mf6`` executable, one at a time, write the same heads."""
    rates = [-500.0, -900.0]
    together = _run(tmp_path / "together", rates)
    for n, q in enumerate(rates):
        ws = tmp_path / f"exe{n}"
        ws.mkdir()
        _smoke(ws, q)
        fx.run_mf6(ws)
        hds = flopy.utils.HeadFile(str(ws / "smoke.hds")).get_alldata()
        for k in range(NPER):
            assert np.array_equal(together[k][n], hds[k])


def test_perturbing_one_member_changes_only_that_member(tmp_path):
    a = _run(tmp_path / "a", [-500.0, -700.0, -900.0])
    b = _run(tmp_path / "b", [-500.0, -1200.0, -900.0])
    for k in range(NPER):
        assert np.array_equal(a[k][0], b[k][0], equal_nan=True)
        assert np.array_equal(a[k][2], b[k][2], equal_nan=True)
    assert np.nanmax(np.abs(a[-1][1] - b[-1][1])) > 0.1


# single column: three 10 m x 10 m cells, layers 1-2 convertible, layer 3 confined
COL_TOP, COL_BOTM = 10.0, [6.0, 3.0, 0.0]
SS, SY = 1e-4, 0.2


def _column(ws, q=(0.0,), h0=4.0, nstp=4, k33=0.5, wells=None, newton=True, steady_second=False,
            chd=None, sto_options=None, outer_maximum=200):
    """``q``: well rate (m3/d) into layer 3 per period; ``wells``: per-period lists of
    ((k, i, j), rate) instead."""
    sim = flopy.mf6.MFSimulation(sim_name="col", sim_ws=str(ws), exe_name="mf6", verbosity_level=0)
    flopy.mf6.ModflowTdis(sim, nper=len(q), perioddata=[(1.0, nstp, 1.0)] * len(q))
    flopy.mf6.ModflowIms(sim, outer_dvclose=1e-10, inner_dvclose=1e-11, rcloserecord=1e-9,
                         outer_maximum=outer_maximum, inner_maximum=200, linear_acceleration="BICGSTAB")
    gwf = flopy.mf6.ModflowGwf(sim, modelname="col", newtonoptions="NEWTON" if newton else None)
    flopy.mf6.ModflowGwfdis(gwf, nlay=3, nrow=1, ncol=1, delr=10.0, delc=10.0, top=COL_TOP, botm=COL_BOTM)
    flopy.mf6.ModflowGwfnpf(gwf, icelltype=[1, 1, 0], k=5.0, k33=k33)
    flopy.mf6.ModflowGwfsto(gwf, iconvert=[1, 1, 0], ss=SS, sy=SY,
                            transient={0: True}, steady_state={1: True} if steady_second else None,
                            **(sto_options or {}))
    flopy.mf6.ModflowGwfic(gwf, strt=h0)
    if chd:
        flopy.mf6.ModflowGwfchd(gwf, stress_period_data={0: chd})
    spd = ({k: w for k, w in enumerate(wells)} if wells is not None
           else {k: [((2, 0, 0), float(v))] for k, v in enumerate(q)})
    flopy.mf6.ModflowGwfwel(gwf, stress_period_data=spd)
    flopy.mf6.ModflowGwfoc(gwf, head_filerecord="col.hds", budgetcsv_filerecord="col.bud.csv",
                           saverecord=[("HEAD", "ALL")])
    sim.write_simulation(silent=True)


def test_storage_function_matches_mf6_storage_budget(tmp_path):
    """A well fills the column across the bottom of layer 1 (period 1) and above the model top
    (period 2). In every time step MODFLOW 6's storage budget equals V(h_old) - V(h_new) of
    ``storage_volume``, and over each period it equals the injected volume.

    Tolerances. MODFLOW 6 computes the storage rate from its final heads with the same formulas,
    so the per-step agreement is at round-off (volumes near 150 m3, double precision): 1e-9 m3.
    The period volumes also carry the solver closure: 4 steps x 3 cells x (rclose 1e-9 m3/d x
    0.25 d + dvclose 1e-10 m x Sy A 20 m2) is about 3e-8 m3: 1e-7 m3."""
    q = (60.0, 70.0)    # m3/d. Period 1: 4 m -> about 7 m. Period 2: 130 m3 exceed the 120 m3 of
    #                     drainable pore space above 4 m, so the rest goes into specific storage
    #                     and the head ends near 100 m above the model top.
    with me.Ensemble(_column, [{"q": q}], tmp_path) as ens:
        m = ens.members[0]
        h = [m.get_heads()]
        for _ in q:
            ens.advance()
            h.append(m.get_heads())
        ws = m.ws
    heads = flopy.utils.HeadFile(str(ws / "col.hds")).get_alldata()     # every time step
    steps = np.concatenate([h[0][None], heads])
    v = np.array([m.storage(s) for s in steps])
    bud = pd.read_csv(ws / "col.bud.csv")
    sto_in = sum(bud[c] for c in bud.columns if c.startswith("STO-") and c.endswith("_IN"))
    sto_out = sum(bud[c] for c in bud.columns if c.startswith("STO-") and c.endswith("_OUT"))
    dt = 0.25
    released = (sto_in - sto_out).to_numpy() * dt                      # m3 per time step
    assert np.abs(released - (v[:-1] - v[1:])).max() < 1e-9
    assert steps[4, 0, 0, 0] > COL_BOTM[0] > steps[0, 0, 0, 0]        # crossed the bottom of layer 1
    assert steps[-1, 0, 0, 0] > COL_TOP                                 # and the model top
    assert abs((v[4] - v[0]) - q[0] * 1.0) < 1e-7
    assert abs((v[8] - v[4]) - q[1] * 1.0) < 1e-7


def test_head_increment_is_booked_and_kept_through_a_zero_flux_period(tmp_path):
    """An analysis lifts layer 1 above the model top and layer 2 above its top, out of vertical
    equilibrium. The ledger books V(h_a) - V(h_f); the next period has no source, the water
    redistributes, and the column keeps the volume it held after the write (V(h_end) = V(h_a)).
    This shows the write is the start of the next step and V is conserved; that dV is the water
    MODFLOW 6 would add is the injection test below. Tolerance as in the test above: 1e-7 m3."""
    with me.Ensemble(_column, [{"q": (0.0, 0.0)}], tmp_path) as ens:
        m = ens.members[0]
        ens.advance()
        h_f = m.get_heads()
        h_a = h_f.copy()
        h_a[:, 0, 0] = [10.5, 7.0, 4.5]
        try:
            ens.set_heads(0, h_a)
        except ValueError as e:
            assert "above their top" in str(e)
        else:
            raise AssertionError("a write above the model top was accepted without allow_above_top")
        assert ens.ledger == []
        inc = ens.set_heads(0, h_a, allow_above_top=True)
        assert np.array_equal(m.get_heads(), h_a)
        ens.advance()
        h_end = m.get_heads()
        ws = m.ws
    assert inc.cells_changed == 3 and inc.period == 0 and inc.cells_above_top == 3   # 10.5 > 10, 7 > 6, 4.5 > 3
    assert inc.dv > 0 and np.isclose(inc.dv, inc.dv_ss + inc.dv_sy, rtol=0, atol=1e-12)
    assert abs(m.storage(h_end) - m.storage(h_a)) < 1e-7
    assert np.ptp(h_end[:, 0, 0]) < 1e-3                               # heads equalised vertically
    bud = pd.read_csv(ws / "col.bud.csv")
    sto_net = sum(bud[c] for c in bud.columns if c.startswith("STO-") and c.endswith("_IN")) - \
        sum(bud[c] for c in bud.columns if c.startswith("STO-") and c.endswith("_OUT"))
    assert np.abs(sto_net.to_numpy()[4:]).max() * 0.25 < 1e-7          # no net storage change


def test_quadratic_saturation_is_mf6s_function():
    top, bot = 10.0, 0.0
    h = np.array([-1.0, 0.0, 1e-7, 5.0, 10.0 - 1e-7, 10.0, 11.0])
    s0 = me.quadratic_saturation(top, bot, h, 0.0)
    assert np.allclose(s0, [0.0, 0.0, 1e-8, 0.5, 1.0 - 1e-8, 1.0, 1.0])
    s = me.quadratic_saturation(top, bot, h, 1e-6)
    av = 1.0 / (1.0 - 1e-6)
    assert s[1] == 0.0 and s[-1] == 1.0 and s[-2] == 1.0
    assert np.isclose(s[2], av * 0.5 * 1e-8 ** 2 / 1e-6)               # smoothed near the bottom
    assert np.isclose(s[3], av * 0.5 + 0.5 * (1.0 - av))


def test_mf6_lands_on_the_analysis_when_driven_by_the_booked_volumes(tmp_path):
    """The decisive check of the ledger (#289, acceptance bullet 2 in a form MODFLOW 6 can be asked):
    book a write that crosses the bottom of layer 1 and the model top, then rerun the same column
    from h_f with the cells isolated (vertical K 1e-12 m/d) and a well in each cell at dV_i / dt for
    one time step. MODFLOW 6 inverts its own storage function on the booked volumes and must land
    on h_a; its storage budget must equal -dV_i per cell. Leakage between cells is under 1e-9 m3/d.
    Head tolerance: a volume error of 1e-7 m3 moves the stiffest cell (above the top, Ss A b =
    0.04 m2) by 2.5e-6 m: 1e-5 m."""
    with me.Ensemble(_column, [{"q": (0.0, 0.0)}], tmp_path / "ledger") as ens:
        m = ens.members[0]
        ens.advance()
        h_f = m.get_heads()
        h_a = h_f.copy()
        h_a[:, 0, 0] = [10.5, 7.0, 2.0]       # above the top, across the bottom of layer 1, a drop
        inc = ens.set_heads(0, h_a, allow_above_top=True)
    v_f = me.storage_volume(h_f, m.top, m.bot, m.area, m.ss, m.sy, m.iconvert)[:, 0, 0]
    v_a = me.storage_volume(h_a, m.top, m.bot, m.area, m.ss, m.sy, m.iconvert)[:, 0, 0]
    dv = v_a - v_f
    assert np.isclose(dv.sum(), inc.dv, rtol=0, atol=1e-9)
    ws = tmp_path / "twin"
    ws.mkdir()
    wells = [[((k, 0, 0), float(dv[k] / 1.0)) for k in range(3)]]
    _column(ws, q=(0.0,), h0=list(h_f[:, 0, 0]), nstp=1, k33=1e-12, wells=wells)
    fx.run_mf6(ws)
    h_twin = flopy.utils.HeadFile(str(ws / "col.hds")).get_data()[:, 0, 0]
    assert np.abs(h_twin - h_a[:, 0, 0]).max() < 1e-5
    bud = pd.read_csv(ws / "col.bud.csv")
    sto_net = sum(bud[c] for c in bud.columns if c.startswith("STO-") and c.endswith("_IN")) - \
        sum(bud[c] for c in bud.columns if c.startswith("STO-") and c.endswith("_OUT"))
    assert abs(sto_net.iloc[0] + dv.sum()) < 1e-7


def _expect_refusal(ens, i, h, text, **kw):
    try:
        ens.set_heads(i, h, **kw)
    except ValueError as e:
        assert text in str(e), str(e)
    else:
        raise AssertionError(f"write accepted; expected a refusal mentioning {text!r}")


def test_writes_the_ledger_cannot_book_are_refused(tmp_path):
    cases = [
        ({"q": (0.0, 0.0), "steady_second": True}, "steady state"),
        ({"q": (0.0, 0.0), "newton": False}, "Newton"),
        ({"q": (0.0, 0.0), "sto_options": {"storagecoefficient": True}}, "STORAGECOEFFICIENT"),
        ({"q": (0.0, 0.0), "sto_options": {"ss_confined_only": True}}, "SS_CONFINED_ONLY"),
        ({"q": (0.0, 0.0), "chd": [((2, 0, 0), 4.0)]}, "constant-head"),
    ]
    for n, (params, text) in enumerate(cases):
        with me.Ensemble(_column, [params], tmp_path / f"case{n}") as ens:
            ens.advance()
            h = ens.get_heads(0) + 0.5
            _expect_refusal(ens, 0, h, text)
            assert ens.ledger == []
    with me.Ensemble(_smoke, [{"well_rate": -500.0}], tmp_path / "uzf") as ens:
        ens.advance()
        _expect_refusal(ens, 0, ens.get_heads(0) - 0.1, "uzf")


def test_a_member_that_does_not_converge_raises(tmp_path):
    with me.Ensemble(_column, [{"q": (60.0,)}, {"q": (60.0,), "outer_maximum": 1}], tmp_path) as ens:
        try:
            ens.advance()
        except RuntimeError as e:
            assert "member 1" in str(e) and "no convergence" in str(e)
        else:
            raise AssertionError("an unconverged member advanced without an error")


def test_two_ensembles_on_the_same_work_directory(tmp_path):
    a = _run(tmp_path, [-500.0])
    b = _run(tmp_path, [-500.0])
    for k in range(NPER):
        assert np.array_equal(a[k][0], b[k][0], equal_nan=True)
    assert list((tmp_path / "lib").glob("*.so")) == []           # copies are deleted on finalize
