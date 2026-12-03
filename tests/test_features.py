"""Module 2 tests: labels, horizons, leakage, live-vs-batch consistency and the output schema."""
import numpy as np
import pandas as pd
import pytest

from ml.features import builder
from ml.features.labels import build_labels
from ml.features.schema import nightly_schema
from pipelines import build_features

DAYS = pd.date_range("2025-12-01", "2025-12-20", freq="D")


def make_data(seed=0):
    rng = np.random.default_rng(seed)
    t = pd.date_range(DAYS[0], DAYS[-1] + pd.Timedelta(days=2), freq="h")
    ts = t.strftime("%Y-%m-%dT%H:00:00+05:00")
    hourly = pd.DataFrame({"station": "OPLA", "timestamp_local": ts, "visibility_m": rng.uniform(100, 5000, len(t)).round(),
                           "temp_c": rng.uniform(5, 20, len(t)), "dewpoint_c": rng.uniform(2, 8, len(t)),
                           "rh": rng.uniform(50, 100, len(t)), "wind_kt": rng.uniform(0, 8, len(t)),
                           "n_reports": 2, "wx_codes": "", "quality_flag": "ok"})
    forecast = pd.DataFrame({"station": "OPLA", "timestamp_local": ts, "fc_temp_c": rng.uniform(5, 20, len(t)),
                             "fc_rh": rng.uniform(50, 100, len(t)), "fc_dewpoint_c": rng.uniform(2, 8, len(t)),
                             "fc_wind_kmh": rng.uniform(0, 15, len(t)), "fc_cloud_pct": rng.uniform(0, 100, len(t)),
                             "fc_visibility_m": rng.uniform(100, 24000, len(t)), "pm25": rng.uniform(50, 300, len(t))})
    nights = pd.DataFrame({"station": "OPLA", "night": DAYS.strftime("%Y-%m-%d"), "hours_reported": 13,
                           "peak_hours_reported": 5, "min_visibility_m": [150.0 if i % 3 == 0 else 2000.0 for i in range(len(DAYS))],
                           "labelable": "True"})
    return hourly, forecast, nights


def test_label_rules():
    n = pd.DataFrame({"station": "OPFA", "night": ["2025-12-01"] * 4, "hours_reported": [13, 13, 13, 4],
                      "peak_hours_reported": [5, 5, 2, 1], "min_visibility_m": [193.0, 800.0, 800.0, 100.0],
                      "labelable": ["True", "True", "True", "False"]})
    lab = build_labels(n, "drop")
    assert lab["label_status"].tolist() == ["fog", "no_fog", "uncertain_no_fog", "unlabelled"]
    assert lab["dense_fog"].tolist()[:3] == [1.0, 0.0, 0.0] and np.isnan(lab["dense_fog"].iloc[3])
    assert lab["use_for_training"].tolist() == [True, True, False, False]
    assert build_labels(n, "keep")["sample_weight"].tolist() == [1.0, 1.0, 1.0, 0.0]
    assert build_labels(n, "weight")["sample_weight"].tolist() == [1.0, 1.0, 0.5, 0.0]
    with pytest.raises(ValueError):
        build_labels(n, "nope")


def test_horizon_lags_and_issue_time():
    hourly, forecast, nights = make_data()
    lab = build_labels(nights)
    n = pd.Timestamp("2025-12-10")
    r1 = builder.build(hourly, forecast, lab, 1).set_index("night").loc[n]
    r2 = builder.build(hourly, forecast, lab, 2).set_index("night").loc[n]
    vis = lab.set_index("night")["night_min_vis_m"]
    assert r1["last_night_min_vis_m"] == vis[n - pd.Timedelta(days=1)]     # tonight: uses last night
    assert r2["last_night_min_vis_m"] == vis[n - pd.Timedelta(days=2)]     # tomorrow: night before last
    assert r1["issue_time"] == pd.Timestamp("2025-12-10 15:00")
    assert r2["issue_time"] == pd.Timestamp("2025-12-09 15:00")
    obs = hourly.set_index("timestamp_local").loc["2025-12-10T14:00:00+05:00"]
    assert r1["obs_vis_m"] == obs["visibility_m"]                          # 14:00 observation, not 15:00


def test_no_leakage_perturbation():
    """Changing anything observed after the issue time must not change that row's features."""
    hourly, forecast, nights = make_data()
    lab = build_labels(nights)
    n = pd.Timestamp("2025-12-10")
    for h in (1, 2):
        base = builder.build(hourly, forecast, lab, h)
        builder.check_no_leakage(base)
        issue = base.set_index("night").loc[n, "issue_time"]
        later = builder._local(hourly["timestamp_local"]) >= issue
        h2 = hourly.copy()
        h2.loc[later, ["visibility_m", "temp_c", "rh"]] = -999
        lab2 = lab.copy()
        lab2.loc[lab2["night"] >= n - pd.Timedelta(days=h - 1), "night_min_vis_m"] = 1.0
        changed = builder.build(h2, forecast, lab2, h)
        a = base.set_index("night").loc[n, builder.FEATURES]
        b = changed.set_index("night").loc[n, builder.FEATURES]
        pd.testing.assert_series_equal(a, b, check_names=False)


def test_leakage_check_catches_bad_rows():
    hourly, forecast, nights = make_data()
    df = builder.build(hourly, forecast, build_labels(nights), 1)
    df.loc[5, "inputs_known_by"] = df.loc[5, "issue_time"] + pd.Timedelta(hours=1)
    with pytest.raises(AssertionError):
        builder.check_no_leakage(df)


def test_live_rows_match_batch():
    """Building one night on its own (live path) gives exactly the batch row."""
    hourly, forecast, nights = make_data()
    lab = build_labels(nights)
    n = pd.Timestamp("2025-12-12")
    batch = builder.build(hourly, forecast, lab, 1).set_index("night").loc[[n], builder.FEATURES]
    fc_live = forecast[builder._local(forecast["timestamp_local"]) >= n]           # a live issue only covers the future
    live = builder.build(hourly, fc_live, lab, 1, targets=pd.DataFrame({"station": ["OPLA"], "night": [n]}))
    pd.testing.assert_frame_equal(batch.reset_index(drop=True), live[builder.FEATURES].reset_index(drop=True))


def test_schema_and_pipeline(data_dir):
    hourly, forecast, nights = make_data()
    v = data_dir / "validated"
    v.mkdir()
    hourly.to_csv(v / "metar_hourly.csv", index=False)
    forecast.to_csv(v / "forecast_hourly.csv", index=False)
    nights.to_csv(v / "night_coverage.csv", index=False)
    m = build_features.build_training("drop")
    assert set(m["datasets"]) == {"nightly_h1.csv", "nightly_h2.csv"}
    df = pd.read_csv(data_dir / "features" / "nightly_h1.csv",
                     parse_dates=["night", "issue_time", "inputs_known_by"])
    nightly_schema().validate(df)
    assert (data_dir / "features" / "manifest.json").exists()
    assert m["datasets"]["nightly_h1.csv"]["test_rows"] == 20     # Dec 2025 is in the frozen test season
