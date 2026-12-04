"""QC flags on the per-depth daily in-situ table: flagged, never dropped, with stated precedence."""

import numpy as np
import pandas as pd

from src.data.download_nwis_domain import _overlaps
from src.data.fetch_insitu_sm import FLATLINE_DAYS, qc_flags


def _days(n):
    return pd.date_range("2026-01-01", periods=n, freq="D")


def test_flags_keep_every_row_and_follow_precedence():
    idx = _days(6)
    theta = pd.Series([0.20, np.nan, 0.75, 0.22, -0.01, 0.30], index=idx)
    temp = pd.Series([5.0, -2.0, -2.0, -0.5, 5.0, np.nan], index=idx)
    f = qc_flags(theta, temp)
    assert len(f) == len(theta)                              # nothing dropped
    assert list(f) == ["ok", "missing", "out_of_range", "frozen", "out_of_range", "ok"]


def test_flatline_needs_the_full_run():
    n = FLATLINE_DAYS
    short = pd.Series([0.25] * (n - 1) + [0.26], index=_days(n))
    long_ = pd.Series([0.25] * n + [0.26], index=_days(n + 1))
    t0 = pd.Series(5.0, index=short.index)
    assert (qc_flags(short, t0) == "ok").all()
    f = qc_flags(long_, pd.Series(5.0, index=long_.index))
    assert (f.iloc[:n] == "flatline").all() and f.iloc[-1] == "ok"


def test_window_overlap():
    s, e = "2025-09-01", "2026-06-30"
    assert _overlaps("2003-01-01T00:00:00", "2026-11-09T23:45:00", s, e)
    assert not _overlaps("2003-01-01T00:00:00", "2024-07-10T00:00:00", s, e)
    assert not _overlaps("2026-07-28T00:00:00", "2026-11-30T00:00:00", s, e)
    assert _overlaps("2026-06-30T12:00:00", None, s, e)           # no end = still running
    assert not _overlaps("2026-07-01T00:00:00", None, s, e)
