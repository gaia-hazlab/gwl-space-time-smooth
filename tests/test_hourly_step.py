"""The step is a parameter: the daily path is unchanged, the hourly path is the same model at a
shorter step, and the hourly forcing keeps the daily totals."""
import numpy as np
import pandas as pd
from affine import Affine

from src.data.stage4_regrid import (Stage4Hourly, area_weights, block_hours, interior_cells,
                                    mass_check, source_cell_areas, stage4_path)
from src.models.forecast import snow_step
from src.models.soil_state_enkf import (FilterConfig, ForcingPerturber, Obs, PerturbationSpec,
                                        SoilStateEnKF)
from src.models.subdaily_forcing import (daylight_weights, diurnal_temperature, prism_day,
                                         prism_day_hours)
from src.models.water_budget import budget_constants, water_budget_step

# Stage IV's HRAP grid, from the header of ST4.2025121012.01h.grib
HRAP_CRS = "+proj=stere +lat_0=90 +lat_ts=60 +lon_0=255 +x_0=0 +y_0=0 +R=6371200 +units=m +no_defs"
HRAP_TRANSFORM = Affine(4762.5, 0.0, -1904912.92, 0.0, -4762.5, -3424223.68)
HRAP_SHAPE = (881, 1121)


def _small_case(seed=11):
    rng = np.random.default_rng(seed)
    shape = (12, 10)
    wp = 0.08 + 0.04 * rng.random(shape)
    hand = 3 + 15 * rng.random(shape)
    return rng, shape, wp, wp + 0.18, wp + 0.38, hand


def test_daily_path_matches_values_from_before_the_change():
    # Frozen from commit 29ab772 (before the step became a parameter) with the same script.
    # The real-data check is scripts/check_step_repro.py, which matched cal2025_nosmap bit for bit.
    rng, shape, wp, fc, sat, hand = _small_case()
    c = budget_constants(wp, fc, sat, 3.0, shape, root_depth_m=1.0, dt_days=1.0, hand_m=hand,
                         slope_tan=0.15)
    f = SoilStateEnKF(c, np.ones(shape, bool), 1000.0, 0.0, 0.0, FilterConfig(n_members=6),
                      PerturbationSpec(coarse_m=4000.0, seed=5))
    f.n_threads = 1
    P = rng.gamma(0.6, 10.0, 20)
    T = rng.normal(2.0, 4.0, 20)
    for d in range(20):
        f.forecast(np.full(shape, P[d]), np.full(shape, T[d]), np.full(shape, 1.0))
        if d % 5 == 4:
            f.assimilate([Obs("well", "wt_depth", float(f.wt_depth[:, 4, 4].mean() + 0.2), 0.1,
                              np.array([4 * shape[1] + 4]), 4000.0, -4000.0, "w")])
    got = [float(f.S.sum()), float(f.h.sum()), float(f.swe.sum())]
    np.testing.assert_allclose(got, [193410.44526930945, -256.5817978887234, 9133.560248892703],
                               rtol=1e-12)


def test_held_noise_repeats_the_daily_draw_every_hour():
    shape, spec = (9, 8), PerturbationSpec(coarse_m=3000.0)
    daily = ForcingPerturber(5, shape, 1000.0, spec, np.random.default_rng(3))
    hourly = ForcingPerturber(5, shape, 1000.0, spec, np.random.default_rng(3), noise_dt_days=1.0)
    one = np.ones(shape)
    for d in range(3):
        pd_, td, ed = daily(one, one, one)
        for h in range(24):
            ph, th, eh = hourly(one, one, one, advance=(h == 0))
            np.testing.assert_array_equal(ph, pd_)
            np.testing.assert_array_equal(th, td)
            np.testing.assert_array_equal(eh, ed)


def test_hourly_filter_gets_the_daily_rain_per_member():
    # same seed, warm (all rain): 24 hourly steps of P/24 deliver each member's daily total
    rng, shape, wp, fc, sat, hand = _small_case()
    kw = dict(root_depth_m=1.0, hand_m=hand, slope_tan=0.15)
    cd = budget_constants(wp, fc, sat, 3.0, shape, dt_days=1.0, **kw)
    ch = budget_constants(wp, fc, sat, 3.0, shape, dt_days=1 / 24, **kw)
    spec = PerturbationSpec(coarse_m=4000.0, seed=2)
    fd = SoilStateEnKF(cd, np.ones(shape, bool), 1000.0, 0, 0, FilterConfig(n_members=4), spec)
    fh = SoilStateEnKF(ch, np.ones(shape, bool), 1000.0, 0, 0, FilterConfig(n_members=4), spec,
                       dt_days=1 / 24, noise_dt_days=1.0)
    for P in (12.0, 30.0):
        fd.forecast(np.full(shape, P), np.full(shape, 15.0), np.zeros(shape), keep_fluxes=("liquid",))
        tot = 0.0
        for _ in range(24):
            fh.forecast(np.full(shape, P / 24), np.full(shape, 15.0), np.zeros(shape),
                        keep_fluxes=("liquid",))
            tot = tot + fh.fluxes["liquid"].astype("float64")
        np.testing.assert_allclose(tot, fd.fluxes["liquid"], rtol=1e-5)   # float32 fluxes


def test_forecast_refuses_another_step():
    rng, shape, wp, fc, sat, hand = _small_case()
    c = budget_constants(wp, fc, sat, 3.0, shape, dt_days=1 / 24, hand_m=hand)
    f = SoilStateEnKF(c, np.ones(shape, bool), 1000.0, 0, 0, FilterConfig(n_members=2),
                      PerturbationSpec(), dt_days=1 / 24)
    z = np.zeros(shape)
    f.forecast(z, z, z)
    try:
        f.forecast(z, z, z, dt_days=1.0)
    except ValueError:
        pass
    else:
        raise AssertionError("a daily step on an hourly filter must raise")
    try:
        SoilStateEnKF(c, np.ones(shape, bool), 1000.0, 0, 0, FilterConfig(n_members=2),
                      PerturbationSpec(), dt_days=1 / 24, noise_dt_days=0.3)
    except ValueError:
        pass
    else:
        raise AssertionError("a noise step that is not a whole number of steps must raise")


def test_pure_drainage_is_step_independent():
    # no rain, no PET, table out of capillary reach: drainage is exponential in time, so 24 hourly
    # steps and one daily step leave the same storage and drain the same water
    rng, shape, wp, fc, sat, _ = _small_case()
    kw = dict(root_depth_m=1.0, slope_tan=0.2)
    cd = budget_constants(wp, fc, sat, 40.0, shape, dt_days=1.0, **kw)
    ch = budget_constants(wp, fc, sat, 40.0, shape, dt_days=1 / 24, **kw)
    S0 = cd.Sfc + 0.8 * (cd.Ssat - cd.Sfc)
    z = np.zeros(shape)
    Sd, _, fd = water_budget_step(S0, z, z, z, cd)
    Sh, hh, drained = S0, z, 0.0
    for _ in range(24):
        Sh, hh, fh = water_budget_step(Sh, hh, z, z, ch)
        drained = drained + fh["recharge"] + fh["interflow"]
    np.testing.assert_allclose(Sh, Sd, rtol=1e-12)
    np.testing.assert_allclose(drained, fd["recharge"] + fd["interflow"], rtol=1e-10)


def test_degree_day_melt_is_step_independent_at_constant_temperature():
    swe0, t = np.full(3, 500.0), np.array([2.0, 5.0, 9.0])
    liq_d, swe_d = snow_step(swe0, 0.0, t, 1.0)
    swe_h, tot = swe0, 0.0
    for _ in range(24):
        liq, swe_h = snow_step(swe_h, 0.0, t, 1 / 24)
        tot = tot + liq
    np.testing.assert_allclose(tot, liq_d, rtol=1e-12)
    np.testing.assert_allclose(swe_h, swe_d, rtol=1e-12)


def test_prism_day_labels():
    assert prism_day(pd.Timestamp("2025-12-01T12:00")) == pd.Timestamp("2025-12-01")
    assert prism_day(pd.Timestamp("2025-12-01T13:00")) == pd.Timestamp("2025-12-02")
    assert prism_day(pd.Timestamp("2025-11-30T13:00")) == pd.Timestamp("2025-12-01")
    h = prism_day_hours("2025-12-01")
    assert h[0] == pd.Timestamp("2025-11-30T13:00") and h[-1] == pd.Timestamp("2025-12-01T12:00")
    assert len(h) == 24 and (prism_day(h) == pd.Timestamp("2025-12-01")).all()


def test_diurnal_temperature_keeps_the_daily_mean():
    rng = np.random.default_rng(4)
    tmin = rng.normal(0, 4, (5, 6))
    tmax = tmin + rng.uniform(0, 12, (5, 6))
    tmean = 0.5 * (tmin + tmax)
    hours = prism_day_hours("2025-12-10")
    T = diurnal_temperature(tmean, tmin, tmax, hours)
    assert T.shape == (24, 5, 6)
    np.testing.assert_allclose(T.mean(axis=0), tmean, rtol=0, atol=1e-12)
    assert np.all(T.max(axis=0) <= tmax + 1e-12) and np.all(T.min(axis=0) >= tmin - 1e-12)
    # warmest hours: 14-16 PST = 22-24 UTC
    assert hours[int(np.argmax(T[:, 0, 0]))].hour in (22, 23, 0)


def test_daylight_weights_sum_to_one_and_are_zero_at_night():
    hours = prism_day_hours("2025-12-10")
    lat, lon = np.array([46.8, 47.3]), np.array([-121.7, -122.4])
    w = daylight_weights(hours, lat, lon)
    np.testing.assert_allclose(w.sum(axis=0), 1.0, rtol=1e-12)
    night = (hours.hour >= 2) & (hours.hour <= 15)          # 18:00-07:00 PST: dark in December
    assert np.all(w[night] == 0.0)
    assert hours[int(np.argmax(w[:, 0]))].hour in (20, 21)  # solar noon near 12:00 PST


def _corridor_grid(nx=220, ny=200, res=90.0):
    xs = -1960000.0 + res * np.arange(nx)
    ys = 2950000.0 - res * np.arange(ny)
    return xs, ys, res


def test_stage4_remap_rows_sum_to_one_and_keep_a_uniform_field():
    xs, ys, res = _corridor_grid()
    W, win = area_weights(xs, ys, res, HRAP_CRS, HRAP_TRANSFORM, HRAP_SHAPE, sub=5)
    np.testing.assert_allclose(np.asarray(W.sum(axis=1)).ravel(), 1.0, rtol=1e-12)
    n = (win[1] - win[0]) * (win[3] - win[2])
    np.testing.assert_allclose(W @ np.full(n, 3.7), 3.7, rtol=1e-12)


def test_stage4_daily_sum_of_hourly_remap_equals_remap_of_daily_sum():
    xs, ys, res = _corridor_grid()
    W, win = area_weights(xs, ys, res, HRAP_CRS, HRAP_TRANSFORM, HRAP_SHAPE, sub=5)
    n = (win[1] - win[0]) * (win[3] - win[2])
    rng = np.random.default_rng(8)
    hourly = rng.gamma(0.4, 3.0, (24, n)) * (rng.random((24, n)) < 0.6)
    a = sum(W @ hourly[h] for h in range(24))
    b = W @ hourly.sum(axis=0)
    np.testing.assert_allclose(a, b, rtol=1e-12, atol=1e-12)


def test_stage4_remap_conserves_area_on_interior_cells():
    xs, ys, res = _corridor_grid()
    W, win = area_weights(xs, ys, res, HRAP_CRS, HRAP_TRANSFORM, HRAP_SHAPE, sub=5)
    areas = source_cell_areas(HRAP_CRS, HRAP_TRANSFORM, win)
    inner = interior_cells(HRAP_CRS, HRAP_TRANSFORM, win, xs, ys, res)
    worst, mean, n = mass_check(W, res, areas, inner)
    assert n >= 4
    assert worst < 1e-3                        # 90 m area given to each Stage IV cell vs its area


def test_hourly_clock_preserves_daily_totals():
    from scripts.soil_state_clock import HourlyClock

    rng = np.random.default_rng(9)
    shape = (6, 5)
    days = pd.date_range("2025-12-01", "2025-12-03")
    fields = {(v, d): rng.uniform(0.5, 3.0, shape) for v in ("tmean_c", "pet_mm") for d in days}
    for d in days:
        fields[("tmin_c", d)] = fields[("tmean_c", d)] - 2.0
        fields[("tmax_c", d)] = fields[("tmean_c", d)] + 2.0
    hourly_p = {t: rng.gamma(0.5, 1.0, shape) for t in pd.date_range("2025-11-30T13", "2025-12-03T12", freq="h")}

    class Inp:
        valid = np.ones(shape, bool)
        xs = -1960000.0 + 90.0 * np.arange(shape[1])
        ys = 2950000.0 - 90.0 * np.arange(shape[0])

        def field(self, v, d):
            return fields[(v, pd.Timestamp(d))]

    Inp.days = days

    class S4:
        def hour(self, t):
            return hourly_p[pd.Timestamp(t)]

        def day_sum(self, hours):
            return np.sum([hourly_p[pd.Timestamp(t)] for t in hours], axis=0)

        def block_mean(self, t, n=6):
            return self.day_sum(block_hours(t, n)) / n

    from scripts.soil_state_clock import SHAPES
    for shape_name in sorted(SHAPES):
        clk = HourlyClock(Inp(), S4(), "2025-11-30T12", "2025-12-03T12", shape=shape_name)
        assert len(clk) == 72 and list(clk.days) == list(days)
        P = np.zeros((3,) + shape)
        T = np.zeros((3,) + shape)
        E = np.zeros((3,) + shape)
        for k in range(len(clk)):
            p, t, e = clk.forcing(k)
            i = days.get_loc(clk.pday[k])
            P[i] += p
            T[i] += t / 24
            E[i] += e
            ends = clk.day_end(k)
            assert (ends is not None) == (clk.times[k].hour == 12)
        for i, d in enumerate(days):
            np.testing.assert_allclose(P[i], S4().day_sum(prism_day_hours(d)), rtol=1e-12)
            np.testing.assert_allclose(T[i], fields[("tmean_c", d)], rtol=1e-12)
            np.testing.assert_allclose(E[i], fields[("pet_mm", d)], rtol=1e-12)
        assert clk.obs_times(pd.Series([pd.Timestamp("2025-12-02")]))[0] == \
            pd.Timestamp("2025-12-02T20:00")


def test_hourly_discharge_is_labelled_by_the_hour_it_ends(monkeypatch):
    import dataretrieval.nwis as nwis

    from src.data.fetch_usgs_discharge import CFS_TO_M3S, fetch_discharge_mm_hour

    t = pd.date_range("2025-12-01T12:15", "2025-12-01T14:00", freq="15min", tz="UTC")
    q = pd.Series(100.0, index=t)
    q[t > pd.Timestamp("2025-12-01T13:00", tz="UTC")] = 200.0      # the hour ending 14:00
    q.iloc[2] = -999999.0                                            # a sentinel, masked
    iv = pd.DataFrame({"00060": q, "00060_cd": "A", "site_no": "1"}, index=t)
    info = pd.DataFrame({"site_no": ["1"], "drain_area_va": [1.0]})
    monkeypatch.setattr(nwis, "get_info", lambda **k: (info, None))
    monkeypatch.setattr(nwis, "get_iv", lambda **k: (iv, None))
    out = fetch_discharge_mm_hour(["1"], "2025-12-01", "2025-12-02").set_index("time")
    mm_h = lambda cfs: cfs * CFS_TO_M3S * 3600.0 / 2.589988e6 * 1000.0
    assert list(out.index) == [pd.Timestamp("2025-12-01T13:00"), pd.Timestamp("2025-12-01T14:00")]
    np.testing.assert_allclose(out.loc["2025-12-01T13:00", "q_mm_h"], mm_h(100.0), rtol=1e-12)
    np.testing.assert_allclose(out.loc["2025-12-01T14:00", "q_mm_h"], mm_h(200.0), rtol=1e-12)
    assert out.loc["2025-12-01T13:00", "n"] == 3                     # 4 readings, 1 masked


def test_hourly_clock_with_held_noise_must_start_at_the_end_of_a_prism_day():
    from scripts.soil_state_clock import HourlyClock

    class Inp:
        days = pd.date_range("2025-12-01", "2025-12-03")
    try:
        HourlyClock(Inp(), None, "2025-11-30T18", "2025-12-02T12", shape="flat")
    except ValueError:
        pass
    else:
        raise AssertionError("held noise with a start off 12:00 UTC must raise")
    clk = HourlyClock(Inp(), None, "2025-11-30T18", "2025-12-02T12", shape="flat",
                      noise_dt_days=1 / 24)
    assert clk.times[0] == pd.Timestamp("2025-11-30T19")


def test_block_hours_are_the_stage4_six_hour_windows():
    assert list(block_hours("2025-12-01T13")) == list(pd.date_range("2025-12-01T13",
                                                                     "2025-12-01T18", freq="h"))
    assert list(block_hours("2025-12-01T18")) == list(block_hours("2025-12-01T13"))
    assert block_hours("2025-12-02T00")[0] == pd.Timestamp("2025-12-01T19")
    # the four blocks of a PRISM day are exactly its 24 hours
    day = pd.Timestamp("2025-12-02")
    hrs = prism_day_hours(day)
    got = sorted({t for h in hrs for t in block_hours(h)})
    assert got == list(hrs)


def _write_stage4(directory, hours, values, window_pad=2):
    """Small GeoTIFFs on the HRAP grid named like Stage IV files (rasterio reads them the same)."""
    import rasterio
    xs, ys, res = _corridor_grid(nx=60, ny=50)
    _, (r0, r1, c0, c1) = area_weights(xs, ys, res, HRAP_CRS, HRAP_TRANSFORM, HRAP_SHAPE, sub=1)
    r0, c0 = r0 - window_pad, c0 - window_pad
    shape = (r1 - r0 + window_pad, c1 - c0 + window_pad)
    tr = HRAP_TRANSFORM * Affine.translation(c0, r0)
    for t, v in zip(hours, values):
        a = np.broadcast_to(np.asarray(v, "float32"), shape)
        with rasterio.open(stage4_path(directory, t), "w", driver="GTiff", height=shape[0],
                           width=shape[1], count=1, dtype="float32", crs=HRAP_CRS,
                           transform=tr) as d:
            d.write(a, 1)
    return xs, ys, res, shape


def test_stage4_hourly_reads_remaps_and_averages_blocks(tmp_path):
    hours = prism_day_hours(pd.Timestamp("2025-12-02"))
    rng = np.random.default_rng(4)
    xs, ys, res, shape = _write_stage4(tmp_path, hours, [0.0] * 24)
    fields = [rng.gamma(0.5, 2.0, shape).astype("float32") for _ in hours]
    _write_stage4(tmp_path, hours, fields)
    valid = np.ones((len(ys), len(xs)), bool)
    valid[0, :5] = False
    s4 = Stage4Hourly(tmp_path, hours, xs, ys, res, valid)
    assert s4.n_missing == 0
    total = s4.day_sum(hours)
    np.testing.assert_allclose(sum(s4.hour(t) for t in hours), total, rtol=1e-10, atol=1e-12)
    blocks = sum(s4.block_mean(t) for t in hours)
    np.testing.assert_allclose(blocks, total, rtol=1e-10, atol=1e-12)
    b = s4.block_mean(hours[2])
    np.testing.assert_allclose(b, s4.day_sum(hours[:6]) / 6, rtol=1e-12)
    np.testing.assert_array_equal(s4.block_mean(hours[0]), s4.block_mean(hours[5]))
    assert (total[~valid] == 0).all() and (total[valid] > 0).all()


def test_stage4_hourly_raises_on_missing_values(tmp_path):
    hours = pd.date_range("2025-12-01T13", periods=3, freq="h")
    xs, ys, res, shape = _write_stage4(tmp_path, hours, [1.0, 9999.0, 2.0])
    valid = np.ones((len(ys), len(xs)), bool)
    try:
        Stage4Hourly(tmp_path, hours, xs, ys, res, valid)
    except ValueError:
        pass
    else:
        raise AssertionError("a missing Stage IV value must raise")
    s4 = Stage4Hourly(tmp_path, hours, xs, ys, res, valid, allow_missing=True)
    r0, r1, c0, c1 = s4.window                 # only the window W reads is checked
    assert s4.n_missing == (r1 - r0) * (c1 - c0)
    np.testing.assert_array_equal(s4.hour(hours[1]), 0.0)


def test_perturber_without_hold_refuses_to_repeat_a_draw():
    p = ForcingPerturber(2, (4, 4), 1000.0, PerturbationSpec(coarse_m=2000.0),
                         np.random.default_rng(0), hold=False)
    one = np.ones((4, 4))
    p(one, one, one)
    try:
        p(one, one, one, advance=False)
    except ValueError:
        pass
    else:
        raise AssertionError("advance=False without hold must raise")


def test_run_with_an_hourly_clock(caplog):
    """run() steps the hourly clock, assimilates a daily observation at 20:00 UTC of its day,
    writes fields at 12:00 UTC only, starts from init_state, and logs observations it drops."""
    import logging

    from scripts.run_soil_state_enkf import run
    from scripts.soil_state_clock import HourlyClock

    rng, shape, wp, fc, sat, hand = _small_case()
    days = pd.date_range("2025-12-01", "2025-12-02")
    temp = {d: np.full(shape, 6.0 + i) for i, d in enumerate(days)}
    hourly_p = {t: np.full(shape, 0.8 * (t.hour % 5 == 0))
                for t in pd.date_range("2025-11-30T13", "2025-12-02T12", freq="h")}

    class Inp:
        theta_wp, theta_fc, theta_sat, wt0 = wp, fc, sat, 3.0
        valid = np.ones(shape, bool)
        root_depth_m, slope_tan, res, x0, y0 = 1.0, 0.15, 1000.0, 0.0, 0.0
        smap_blocks = None
        sites = pd.DataFrame({"kind": ["insitu", "insitu"], "var": ["theta", "theta"],
                              "cell": [3 * shape[1] + 3, 8 * shape[1] + 6],
                              "x": [3000.0, 6000.0], "y": [-3000.0, -8000.0]},
                             index=pd.Index(["a", "b"], name="site"))

        def field(self, v, d):
            d = pd.Timestamp(d)
            if v in ("tmean_c", "tmin_c", "tmax_c"):
                return temp[d] + {"tmean_c": 0.0, "tmin_c": -3.0, "tmax_c": 3.0}[v]
            return np.full(shape, 0.5)

    Inp.hand, Inp.days = hand, days

    class S4:
        def hour(self, t):
            return hourly_p[pd.Timestamp(t)]

        def day_sum(self, hours):
            return np.sum([hourly_p[pd.Timestamp(t)] for t in hours], axis=0)

    inp, cfg = Inp(), FilterConfig(n_members=5)
    spec = PerturbationSpec(coarse_m=4000.0, seed=3)
    clock = HourlyClock(inp, S4(), "2025-11-30T12", "2025-12-02T12", shape="stage4")
    init = {"S": np.full((5,) + shape, 250.0), "h": np.full((5,) + shape, -1.5),
            "swe": np.zeros((5,) + shape)}

    # the same model stepped by hand: run() must give the same open-loop site values
    c = budget_constants(wp, fc, sat, 3.0, shape, root_depth_m=1.0, dt_days=1 / 24, hand_m=hand,
                         slope_tan=0.15)
    f = SoilStateEnKF(c, inp.valid, 1000.0, 0.0, 0.0, cfg, spec, dt_days=1 / 24,
                      noise_dt_days=1.0)
    f.S, f.h, f.swe = (init[k].copy() for k in ("S", "h", "swe"))
    f._fill_invalid()
    want = []
    for k in range(len(clock)):
        f.forecast(*clock.forcing(k))
        want.append(f.theta.reshape(5, -1)[:, inp.sites["cell"]].mean(0))
    ol, _, _ = run(inp, cfg, spec, assimilate=False, train={"a"}, rescaled=None, clock=clock,
                   init_state=init)
    got = ol.pivot(index="date", columns="site", values="model")[["a", "b"]].to_numpy()
    np.testing.assert_array_equal(got, np.array(want))

    written = []
    resc = pd.DataFrame({"site": ["a", "b", "a"], "kind": "insitu",
                         "date": pd.to_datetime(["2025-12-01", "2025-12-01", "2025-12-02"]),
                         "value": [0.30, 0.30, 0.30], "scale": 1.0})
    with caplog.at_level(logging.WARNING):
        _, diags, _ = run(inp, cfg, spec, assimilate=True, train={"a"}, rescaled=resc,
                          clock=clock, init_state=init,
                          out_zarr=lambda i, d, filt: written.append((i, d)))
    # one training observation in the window, at 20:00 UTC on its day; "b" is held out;
    # the 2 December one would be at 20:00 UTC, after the run ends at 12:00 UTC
    assert list(diags["date"]) == [pd.Timestamp("2025-12-01T20:00")]
    assert list(diags["site"]) == ["a"]
    assert written == [(0, days[0]), (1, days[1])]
    assert "1 of 3 observations fall on no step" in caplog.text


def test_perturber_skip_continues_the_noise_of_a_longer_run():
    shape, spec = (9, 8), PerturbationSpec(coarse_m=3000.0)
    one = np.ones(shape)
    full = ForcingPerturber(4, shape, 1000.0, spec, np.random.default_rng(7))
    for _ in range(5):
        full(one, one, one)
    want = full(one, one, one)
    restart = ForcingPerturber(4, shape, 1000.0, spec, np.random.default_rng(7))
    restart.skip(5)
    got = restart(one, one, one)
    for a, b in zip(got, want):
        np.testing.assert_array_equal(a, b)


def test_daily_clock_precip_hook_replaces_only_precipitation():
    from scripts.soil_state_clock import DailyClock

    days = pd.date_range("2025-12-01", periods=2)

    class Inp:
        def forcing(self, d):
            return np.full(2, 1.0), np.full(2, 5.0), np.full(2, 0.3)
    Inp.days = days
    clk = DailyClock(Inp(), precip=lambda d: np.full(2, float(d.day)))
    p, t, e = clk.forcing(1)
    np.testing.assert_array_equal(p, 2.0)
    np.testing.assert_array_equal(t, 5.0)
    np.testing.assert_array_equal(e, 0.3)
    assert clk.day_end(1) == (1, days[1])


def test_noise_seed_changes_the_forcing_noise_and_keeps_the_parameters():
    from scripts.run_soil_state_enkf import reseed_forcing_noise

    rng, shape, wp, fc, sat, hand = _small_case()
    c = budget_constants(wp, fc, sat, 3.0, shape, dt_days=1 / 24, root_depth_m=1.0, hand_m=hand,
                         slope_tan=0.15)
    spec = PerturbationSpec(coarse_m=4000.0, seed=2)

    def build(noise_seed=None):
        f = SoilStateEnKF(c, np.ones(shape, bool), 1000.0, 0, 0, FilterConfig(n_members=4), spec,
                          dt_days=1 / 24, noise_dt_days=1.0)
        if noise_seed is not None:
            reseed_forcing_noise(f, noise_seed)
        return f

    one = np.ones(shape)
    ref, same, other = build(), build(2), build(5)
    for k in ref.params:
        np.testing.assert_array_equal(other.params[k], ref.params[k])
    assert other.perturb.hold and other.steps_per_draw == 24
    for _ in range(2):
        want = ref.perturb(one, one, one)
        for a, b in zip(same.perturb(one, one, one), want):
            np.testing.assert_array_equal(a, b)        # the filter's own seed: its own stream
        p_other = other.perturb(one, one, one)[0]
        assert not np.allclose(p_other, want[0])
