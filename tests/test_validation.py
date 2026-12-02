import numpy as np
import pandas as pd

from ml.config import STUCK_RUN
from ml.ingestion import storage
from ml.validation import report, rules, schemas
from pipelines import validate

STATIONS = ["OPLA", "OPIS", "OPFA", "OPMT", "OPST"]


def raw_frame(times_utc, vsby, tmpf=46.0, dwpf=45.0, relh=96.0, sknt=2.0, wx="FG"):
    n = len(times_utc)
    return pd.DataFrame({
        "station": "OPLA", "utc": pd.to_datetime(times_utc, utc=True).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "lat": 31.52, "lon": 74.40, "vsby": vsby,
        "tmpf": tmpf if np.ndim(tmpf) else [tmpf] * n, "dwpf": dwpf if np.ndim(dwpf) else [dwpf] * n,
        "relh": relh if np.ndim(relh) else [relh] * n, "sknt": sknt if np.ndim(sknt) else [sknt] * n,
        "wxcodes": wx if np.ndim(wx) else [wx] * n, "ingested_at": "test"})


def by_rule(res):
    return {r.rule: r for r in res}


def test_units_hourly_min_and_contract():
    raw = raw_frame(["2025-12-18 17:00", "2025-12-18 17:30"], [0.12, 0.03])   # 22:00 and 22:30 local
    hourly, res, _ = rules.clean_metar(raw, "OPLA")
    assert len(hourly) == 1
    row = hourly.iloc[0]
    assert row["timestamp_local"] == "2025-12-18T22:00:00+05:00"
    assert row["visibility_m"] == 48                 # min of 193 m and 48 m
    assert row["n_reports"] == 2 and row["quality_flag"] == "ok"
    assert abs(row["temp_c"] - 7.78) < 0.01
    schemas.hourly_contract(STATIONS).validate(hourly[rules.HOURLY_COLUMNS])


def test_first_report_rule():
    raw = raw_frame(["2025-12-18 17:00", "2025-12-18 17:30"], [0.12, 0.03])
    hourly, _, _ = rules.clean_metar(raw, "OPLA", hourly_rule="first")
    assert hourly["visibility_m"].iloc[0] == 193


def test_impossible_values_are_flagged_and_removed():
    raw = raw_frame(["2025-12-18 17:00", "2025-12-18 18:00", "2025-12-18 19:00"], [0.12, 5.0, 1.0],
                    tmpf=[46.0, 46.0, 46.0], dwpf=[45.0, 50.0, 45.0], sknt=[2.0, 2.0, 250.0])
    hourly, res, _ = rules.clean_metar(raw, "OPLA")
    r = by_rule(res)
    assert r["dewpoint_above_temperature"].count == 1 and r["dewpoint_above_temperature"].status == "warn"
    assert r["range_wind_kt"].count == 1
    assert pd.isna(hourly["dewpoint_c"].iloc[1]) and pd.isna(hourly["wind_kt"].iloc[2])
    assert "dewpoint_above_temp" in hourly["quality_flag"].iloc[1]


def test_duplicates_and_visibility_jump():
    raw = raw_frame(["2025-12-18 17:00", "2025-12-18 17:00", "2025-12-18 17:30"], [0.03, 0.03, 6.0])
    _, res, _ = rules.clean_metar(raw, "OPLA")
    r = by_rule(res)
    assert r["duplicate_reports"].count == 1
    assert r["visibility_jump"].count == 1


def test_stuck_run_without_fog_code_is_flagged_but_fog_is_accepted():
    times = pd.date_range("2025-12-18 15:00", periods=STUCK_RUN, freq="30min", tz="UTC")
    stuck = rules.clean_metar(raw_frame(times, [0.03] * STUCK_RUN, wx=""), "OPLA")[1]
    fog = rules.clean_metar(raw_frame(times, [0.03] * STUCK_RUN, wx="FG"), "OPLA")[1]
    assert by_rule(stuck)["stuck_low_visibility"].count == STUCK_RUN
    assert by_rule(fog)["stuck_low_visibility"].count == 0


def test_night_labels_and_thin_nights():
    # night of 18 Dec: 10 hours 20:00-05:00 local; night of 19 Dec: only 3 hours
    t1 = pd.date_range("2025-12-18 20:00", periods=10, freq="h", tz="Asia/Karachi")
    t2 = pd.date_range("2025-12-19 21:00", periods=3, freq="h", tz="Asia/Karachi")
    times = t1.append(t2).tz_convert("UTC")
    hourly, _, _ = rules.clean_metar(raw_frame(times, [0.12] * 13), "OPLA")
    cov, res = rules.night_coverage(hourly, "OPLA")
    c = cov.set_index(cov["night"].dt.strftime("%Y-%m-%d"))
    assert c.loc["2025-12-18", "hours_reported"] == 10       # 03:00 on 19 Dec belongs to the 18 Dec night
    assert bool(c.loc["2025-12-18", "labelable"]) and not bool(c.loc["2025-12-19", "labelable"])
    assert by_rule(res)["thin_nights"].count == 1


def test_recent_coverage_fails_when_data_stops():
    times = pd.date_range("2025-12-01", periods=24, freq="h", tz="UTC")
    hourly, _, _ = rules.clean_metar(raw_frame(times, [3.0] * 24), "OPLA")
    r = rules.recent_coverage(hourly, "OPLA", pd.Timestamp("2025-12-08"))[0]
    assert r.status == "fail" and r.severity == "critical"
    assert report.overall_status([r]) == "fail"


def test_forecast_ranges_gaps_and_contract():
    hist = pd.DataFrame({"time_local": ["2025-12-18T22:00", "2025-12-18T23:00", "2025-12-19T01:00"],
                         "temperature_2m": [8.0, 7.5, 7.0], "relative_humidity_2m": [97, 140, 99],
                         "dew_point_2m": [7.5, 7.0, 9.5], "wind_speed_10m": [3.0, 2.0, 1.0],
                         "cloud_cover": [10, 0, 0], "visibility": [200, 150, 80]})
    cams = pd.DataFrame({"time_local": hist["time_local"], "pm2_5": [180.0, 190.0, 210.0]})
    fc, res = rules.clean_forecast(hist, cams, "OPLA")
    r = by_rule(res)
    assert r["range_fc_rh"].count == 1 and r["forecast_missing_hours"].count == 1
    assert r["forecast_dewpoint_above_temperature"].count == 1
    schemas.forecast_contract(STATIONS).validate(fc)


def test_pipeline_end_to_end(data_dir):
    times = pd.date_range("2025-11-01", "2025-12-31 23:30", freq="30min", tz="UTC")
    vs = np.where((times.hour >= 20) | (times.hour <= 2), 0.12, 4.0)
    storage.append_dedup("metar", "OPLA", raw_frame(times, vs))
    payload = validate.run(as_of="latest")
    out = data_dir / "validated" / "metar_hourly.csv"
    assert out.exists() and "metar_hourly.csv" in payload["outputs"]
    assert (data_dir / "reports" / "validation_latest.md").exists()
    fails = {(r["scope"], r["rule"]) for r in payload["results"] if r["status"] == "fail"}
    assert ("OPIS", "metar_present") in fails            # stations with no data fail loudly
    assert payload["status"] == "fail"
