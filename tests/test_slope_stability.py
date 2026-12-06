"""Checks of the infinite-slope factor of safety with suction stress.

Produced with AI assistance (Claude Code)."""
import numpy as np

from src.models.richards1d import RichardsColumns, VanGenuchten
from src.models.slope_stability import (GAMMA_W, factor_of_safety, failure_summary,
                                        overburden, suction_stress)

LOAM = dict(theta_r=0.078, theta_s=0.43, alpha=3.6, n=1.56, Ks=2.89e-6)


def test_dry_cohesionless_is_tan_ratio():
    nz = 50
    dz = np.full(nz, 0.04)
    fs = factor_of_safety(np.full(nz, -1e3), np.zeros(nz), np.zeros(nz), dz, 35.0, 33.0)
    assert np.allclose(fs, np.tan(np.deg2rad(33)) / np.tan(np.deg2rad(35)))


def test_slope_parallel_seepage_classical_result():
    # fully saturated, pore pressure of slope-parallel seepage to the surface: u = gw z cos^2 b
    beta, phi, ts = 30.0, 36.0, 0.4
    nz = 100
    dz = np.full(nz, 0.02)
    zc = np.cumsum(dz) - dz / 2
    psi = zc * np.cos(np.deg2rad(beta)) ** 2
    fs = factor_of_safety(psi, np.full(nz, ts), np.ones(nz), dz, beta, phi, theta_s=ts)
    gsat = 26500.0 * (1 - ts) + GAMMA_W * ts
    # classical: FS = (1 - gw cos^2 b ... ) reduces to tan(phi)/tan(b) * (1 - gw/gsat)
    expected = np.tan(np.deg2rad(phi)) / np.tan(np.deg2rad(beta)) * (1 - GAMMA_W / gsat)
    assert np.allclose(fs, expected, rtol=1e-12)


def test_suction_raises_and_pore_pressure_lowers_fs():
    nz = 40
    dz = np.full(nz, 0.05)
    soil = VanGenuchten(**LOAM)
    for psi_val, cmp in ((-2.0, np.greater), (0.5, np.less)):
        psi = np.full(nz, psi_val)
        fs = factor_of_safety(psi, soil.theta(psi), soil.Se(psi), dz, 35.0, 33.0,
                              theta_s=LOAM["theta_s"])
        assert cmp(fs, np.tan(np.deg2rad(33)) / np.tan(np.deg2rad(35))).all()


def test_suction_stress_continuous_at_saturation():
    soil = VanGenuchten(**LOAM)
    eps = 1e-8
    below = suction_stress(-eps, soil.Se(np.array(-eps)))
    above = suction_stress(eps, 1.0)
    assert abs(above - below) < 2 * GAMMA_W * eps


def test_storm_lowers_fs_through_time():
    """A loam slope wetted by rain: the minimum FS falls as the front arrives."""
    z = np.linspace(0, 2.0, 101)
    soil = VanGenuchten(**LOAM)
    col = RichardsColumns(z, soil, bottom="free", dt_max=600.0)
    out = col.run(np.full(col.nz, -2.0), np.arange(13) * 3600.0,
                  np.r_[np.full(6, 1.5 * LOAM["Ks"]), np.zeros(6)])
    psi = out["psi"][:, 0]
    th = soil.theta(psi)
    fs = factor_of_safety(psi, th, soil.Se(psi), col.dz, 38.0, 33.0, c_eff=2000.0,
                          theta_s=LOAM["theta_s"])
    fmin, zmin = failure_summary(fs, col.zc, max_depth=1.5)
    assert fmin[5] < fmin[0]                      # wetter after six hours of rain
    assert overburden(th[0], col.dz, LOAM["theta_s"]).shape == (col.nz,)


def test_flat_ground_is_infinitely_stable():
    """Slope 0 has no driving stress: FS is +inf, with no division warning, and min() over a
    grid that includes flat cells still finds the steep ones."""
    import warnings
    from src.models.slope_stability import factor_of_safety
    dz = np.full(5, 0.2)
    psi = np.full((2, 5), -0.5)
    theta = np.full((2, 5), 0.3)
    Se = np.full((2, 5), 0.7)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        fs = factor_of_safety(psi, theta, Se, dz, np.array([0.0, 35.0]), 35.0, theta_s=0.45)
    assert np.isinf(fs[0]).all() and np.isfinite(fs[1]).all()
    assert fs.min() == fs[1].min()
