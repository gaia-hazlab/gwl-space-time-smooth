"""Transforms for bounded variables, and the filter's opt-in use of them."""
import numpy as np
import pytest

from src.models.anamorphosis import EnsembleAnamorphosis, LogitTransform, make_transform
from src.models.soil_state_enkf import FilterConfig, Obs, PerturbationSpec, SoilStateEnKF
from src.models.water_budget import budget_constants


def test_logit_round_trip_and_bounds():
    T = LogitTransform(0.1, 0.5)
    x = np.array([0.1, 0.2, 0.3, 0.5])
    z = T.forward(x)
    assert np.all(np.isfinite(z))
    np.testing.assert_allclose(T.inverse(z[1:3]), x[1:3], atol=1e-12)
    back = T.inverse(np.array([-50.0, 50.0]))
    assert np.all(back >= 0.1) and np.all(back <= 0.5)


def test_anamorphosis_round_trip_with_ties_and_nan():
    rng = np.random.default_rng(0)
    X = np.clip(0.4 + 0.08 * rng.standard_normal((20, 3, 4)), 0.1, 0.45)   # members pile at 0.45
    X[:, 0, 0] = np.nan
    T = EnsembleAnamorphosis(0.1, 0.45)
    Z = T.fit_forward(X)
    assert np.all(np.isnan(Z[:, 0, 0]))
    ok = np.isfinite(X)
    np.testing.assert_allclose(T.inverse(Z)[ok], X[ok], atol=1e-12)
    # scores are standard-normal quantiles of the ranks: mean 0 where there are no ties
    Y = rng.random((30, 5))
    Zy = EnsembleAnamorphosis(0.0, 1.0).fit_forward(Y)
    np.testing.assert_allclose(Zy.mean(axis=0), 0.0, atol=1e-12)


def test_anamorphosis_inverse_stays_inside_bounds():
    rng = np.random.default_rng(1)
    X = 0.2 + 0.25 * rng.random((16, 10))
    T = EnsembleAnamorphosis(0.2, 0.45)
    Z = T.fit_forward(X)
    out = T.inverse(Z + 10.0 * rng.standard_normal(Z.shape))
    assert np.all(out >= 0.2) and np.all(out <= 0.45)


def test_make_transform_rejects_unknown():
    with pytest.raises(ValueError):
        make_transform("boxcox", 0.0, 1.0)
    with pytest.raises(ValueError):
        LogitTransform(1.0, 0.5)


def _wet_filter(transforms):
    """A wet prior (85-99.5 % of saturation) and a confident observation above saturation, as a
    rescaled observation can be: the update pushes the members toward the bound."""
    shape = (5, 5)
    wp, fc, sat = np.full(shape, 0.10), np.full(shape, 0.28), np.full(shape, 0.45)
    c = budget_constants(wp, fc, sat, 3.0, shape, root_depth_m=1.0, dt_days=1.0)
    cfg = FilterConfig(n_members=24, loc_c_m={"insitu": 6000.0, "smap": 6000.0, "well": 6000.0},
                       rtps_alpha=0.0, gross_error_k=0.0, transforms=transforms)
    f = SoilStateEnKF(c, np.ones(shape, bool), 1000.0, 0.0, 0.0, cfg, PerturbationSpec(seed=4))
    rng = np.random.default_rng(5)
    Ssat = np.broadcast_to(c.Ssat, shape)
    f.S = Ssat[None] * (0.85 + 0.145 * rng.random((24, 1, 1)))
    f.assimilate([Obs("insitu", "theta", 0.46, 0.005, np.array([12]), 2000.0, -2000.0)])
    return f.S[:, 2, 2] / Ssat[2, 2]


def test_default_update_unchanged_and_collapses_on_the_bound():
    s = _wet_filter({})
    assert np.isclose(s, 1.0).sum() >= 20       # the update overshoots and the clip stacks them
    assert s.std() < 1e-6                        # the spread is gone, for no physical reason


@pytest.mark.parametrize("kind,max_at_bound", [("logit", 0), ("anamorphosis", 2)])
def test_transformed_update_stays_inside_and_keeps_spread(kind, max_at_bound):
    s = _wet_filter({"S": kind})
    assert np.all(s <= 1.0 + 1e-12)
    assert np.isclose(s, 1.0).sum() <= max_at_bound
    assert s.std() > 1e-3
    assert s.mean() > 0.98                       # it still moved toward the wet observation


def test_transform_on_unbounded_variable_raises():
    shape = (3, 3)
    c = budget_constants(np.full(shape, 0.1), np.full(shape, 0.28), np.full(shape, 0.45), 3.0,
                         shape, root_depth_m=1.0, dt_days=1.0)
    cfg = FilterConfig(n_members=8, transforms={"h": "logit"}, gross_error_k=0.0)
    f = SoilStateEnKF(c, np.ones(shape, bool), 1000.0, 0.0, 0.0, cfg, PerturbationSpec())
    with pytest.raises(ValueError):
        f.assimilate([Obs("well", "wt_depth", 2.0, 0.1, np.array([4]), 1000.0, -1000.0)])
