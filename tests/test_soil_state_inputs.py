"""Observation loaders for the soil-state filter: well dates in Pacific time, QC applied."""
import pandas as pd

from scripts.soil_state_inputs import OBS_TO_MODEL_DAY_OFFSET, _wells


def test_wells_use_pacific_date_and_qc(tmp_path):
    # 17:00 PST on Dec 9 is 01:00 UTC on Dec 10: it belongs to Pacific calendar day Dec 9
    t_utc = pd.to_datetime(["2025-12-10T01:00:00Z", "2025-12-09T20:00:00Z", "2025-12-09T21:00:00Z"])
    d = pd.DataFrame({"site_no": ["A", "A", "A"], "x_5070": 1.0, "y_5070": 2.0, "datetime": t_utc,
                      "date_pst": (t_utc - pd.Timedelta(hours=8)).floor("D").tz_localize(None),
                      "dtw_m": [3.0, 5.0, 99.0], "qc_ok": [True, True, False]})
    p = tmp_path / "w.parquet"
    d.to_parquet(p)
    obs, sites = _wells(p)
    assert list(obs["date"]) == [pd.Timestamp("2025-12-09")]       # both good readings, one day
    assert obs["value"].iloc[0] == 4.0                             # the qc_ok=False 99 m is dropped
    assert sites.loc["well:A", "var"] == "wt_depth"


def test_offset_is_zero():
    # calendar day D (centre ~12:00 PST) is 8 h after the state at the end of PRISM day D (04:00 PST
    # on D) and 16 h before the state after PRISM day D+1; the lag test on the 2025 run agrees
    assert OBS_TO_MODEL_DAY_OFFSET == 0
