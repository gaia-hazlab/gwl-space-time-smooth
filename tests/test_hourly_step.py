"""The step is a parameter: the daily path is unchanged, the hourly path is the same model at a
shorter step, and the hourly forcing keeps the daily totals."""
import numpy as np
import pandas as pd
from affine import Affine

from src.data.stage4_regrid import area_weights, interior_cells, mass_check, source_cell_areas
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

    for shape_name in ("diurnal", "flat"):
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
