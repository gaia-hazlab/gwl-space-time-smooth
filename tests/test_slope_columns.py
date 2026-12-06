"""Checks of the corridor column builder (src/models/slope_columns.py).

Produced with AI assistance (Claude Code)."""
import numpy as np

from src.models.richards1d import VanGenuchten
from src.models.slope_columns import (H_FC, H_WP, column_faces, column_parameters,
                                      fit_van_genuchten, initial_head, rain_fraction, vg_head)


def test_fit_passes_through_both_points():
    rng = np.random.default_rng(0)
    ts = rng.uniform(0.40, 0.57, 500)
    fc = rng.uniform(0.15, 0.30, 500)
    wp = fc * rng.uniform(0.15, 0.6, 500)
    a, n, mis = fit_van_genuchten(ts, fc, wp)
    s = VanGenuchten(theta_r=0.0, theta_s=ts, alpha=a, n=n, Ks=1e-6)
    assert np.allclose(s.theta(np.full(500, -H_FC)), fc, atol=1e-12)
    assert np.allclose(s.theta(np.full(500, -H_WP)), wp, atol=1e-9)
    assert np.abs(mis).max() < 1e-9


def test_head_inverts_theta():
    s = VanGenuchten(theta_r=0.05, theta_s=0.45, alpha=3.0, n=1.4, Ks=1e-6)
    psi = -np.logspace(-2, 2, 30)
    assert np.allclose(vg_head(s.theta(psi), 0.05, 0.45, 3.0, 1.4), psi, rtol=1e-8)


def test_columns_and_start_state():
    z = column_faces()
    zc = 0.5 * (z[:-1] + z[1:])
    assert np.isclose(z[-1], 3.0) and np.isclose(z[1], 0.02)
    par, soil, _ = column_parameters(np.array([0.5, 0.45]), np.array([0.25, 0.2]),
                                     np.array([0.1, 0.08]), np.array([30.0, 60.0]),
                                     np.array([1.0, 2.5]), zc)
    assert soil[0].sum() == (zc < 1.0).sum() and np.isclose(par["Ks"][0, 0], 30.0 / 3.6e6)
    psi = initial_head(np.array([0.3, 0.2]), np.array([1.5, 5.0]), par, zc)
    assert (psi >= zc[None, :] - np.array([1.5, 5.0])[:, None] - 1e-12).all()   # >= hydrostatic
    assert (psi[0, zc > 1.5] > 0).all()                                           # below the WT
    th = VanGenuchten(**par).theta(psi)
    assert np.isclose(th[1, 0], 0.2, atol=1e-6)                                   # filter theta kept


def test_rain_fraction():
    assert np.allclose(rain_fraction([-5, -1, 1, 3, 10]), [0, 0, 0.5, 1, 1])
