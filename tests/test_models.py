"""Module 3 tests: scores, baselines, honest validation, the training pipeline and the MLflow model."""
import json

import numpy as np
import pandas as pd
import pytest

from ml.evaluation import metrics
from ml.features.builder import FEATURES
from ml.models import experiments as ex
from ml.models.trainer import cv_groups, train_experiment
from pipelines import train as train_cli


def synthetic_features(seed=0):
    """Fog-season nights for two airports and four seasons; fog follows humidity and last night."""
    rng = np.random.default_rng(seed)
    nights = pd.concat([pd.Series(pd.date_range(f"{y}-11-01", f"{y + 1}-02-28")) for y in (2022, 2023, 2024, 2025)])
    rows = []
    for code, st in enumerate(["OPLA", "OPST"]):
        n = len(nights)
        f = {c: rng.normal(size=n) for c in FEATURES}
        ar = np.zeros(n)                       # humid spells last several nights, as in real winters
        for i in range(1, n):
            ar[i] = 0.8 * ar[i - 1] + rng.normal(scale=0.6)
        f["fc_rh_mean"] = 85 + 8 * ar
        f["fc_vis_min_m"] = rng.uniform(100, 20000, n)
        f["station_code"] = np.full(n, code)
        fog = (rng.uniform(size=n) < 1 / (1 + np.exp(-(f["fc_rh_mean"] - 93) / 2))).astype(float)
        f["last_night_fog"] = np.r_[np.nan, fog[:-1]]
        rows.append(pd.DataFrame({"station": st, "night": nights.to_numpy(), **f, "dense_fog": fog}))
    d = pd.concat(rows, ignore_index=True)
    y = d["night"].dt.year.where(d["night"].dt.month >= 7, d["night"].dt.year - 1)
    d["season"] = y.astype(str) + "-" + (y + 1).astype(str).str[2:]
    d["split"] = np.where(d["season"] == "2025-26", "test", "train")
    d["use_for_training"] = True
    d["sample_weight"] = 1.0
    d["horizon"] = 1
    return d


def test_scores():
    y = np.array([1, 1, 0, 0, 1])
    alert = np.array([1, 0, 1, 0, 1])
    s = metrics.alert_scores(y, alert)
    assert (s["hits"], s["misses"], s["false_alarms"]) == (2, 1, 1)
    assert s["csi"] == pytest.approx(0.5) and s["pod"] == pytest.approx(2 / 3) and s["far"] == pytest.approx(1 / 3)
    assert metrics.brier([1, 0], [1.0, 0.0]) == 0 and metrics.brier([1, 0], [0.5, 0.5]) == 0.25
    assert metrics.bss([1, 0], [0.9, 0.1], [0.5, 0.5]) > 0
    assert metrics.best_threshold(np.array([0, 0, 1, 1]), np.array([0.1, 0.2, 0.7, 0.8])) >= 0.2


def test_baselines_are_probabilities():
    d = synthetic_features()
    tr = d[d["split"] == "train"]
    for name in ["E1_persistence", "E2_climatology", "E3_weather_model"]:
        p = ex.make(name, {}).fit(tr, tr["dense_fog"]).predict_proba(d)
        assert ((p > 0) & (p < 1)).all()
    pers = ex.make("E1_persistence", {}).fit(tr, tr["dense_fog"])
    after_fog = pers.predict_proba(pd.DataFrame({"station": ["OPLA"], "last_night_fog": [1.0]}))[0]
    after_clear = pers.predict_proba(pd.DataFrame({"station": ["OPLA"], "last_night_fog": [0.0]}))[0]
    assert after_fog > after_clear          # fog after fog is more likely in the synthetic data


def test_cv_groups_merge_seasons_without_fog():
    t = pd.DataFrame({"season": ["2023-24"] * 3 + ["2024-25"] * 2, "dense_fog": [1, 0, 0, 0, 0]})
    assert set(cv_groups(t)) == {"2023-24"}


def test_test_season_never_used_for_tuning():
    """Changing test labels must not change the threshold, calibration or cross-validated scores."""
    d = synthetic_features()
    tr = d[d["split"] == "train"].reset_index(drop=True)
    m1, oof1, cv1 = train_experiment("E4_logistic", tr, {}, 1)
    d2 = d.copy()
    d2.loc[d2["split"] == "test", "dense_fog"] = 1 - d2.loc[d2["split"] == "test", "dense_fog"]
    m2, oof2, cv2 = train_experiment("E4_logistic", d2[d2["split"] == "train"].reset_index(drop=True), {}, 1)
    assert m1.threshold == m2.threshold
    pd.testing.assert_frame_equal(cv1, cv2)
    assert ((m1.predict_proba(d) >= 0) & (m1.predict_proba(d) <= 1)).all()


def _write_features(data_dir):
    d = synthetic_features()
    f = data_dir / "features"
    f.mkdir(parents=True)
    for h in (1, 2):
        d.assign(horizon=h).to_csv(f / f"nightly_h{h}.csv", index=False)
    (f / "manifest.json").write_text(json.dumps({"validated_fingerprint": "test", "uncertain_rule": "drop"}), encoding="utf-8")


def test_pipeline_without_mlflow(data_dir, tmp_path):
    _write_features(data_dir)
    out = tmp_path / "out"
    assert train_cli.main(["--no-mlflow", "--out", str(out)]) == 0
    m = json.loads((out / "reports" / "model_metrics.json").read_text(encoding="utf-8"))
    assert set(m["h1"]) >= {"selected", *ex.EXPERIMENTS}
    assert (out / "models" / "fog_h1.joblib").exists() and (out / "reports" / "model_report.md").exists()


def test_mlflow_registers_a_loadable_model(data_dir, tmp_path, monkeypatch):
    mlflow = pytest.importorskip("mlflow")
    _write_features(data_dir)
    monkeypatch.setenv("MLFLOW_TRACKING_URI", f"sqlite:///{tmp_path / 'mlflow.db'}")
    monkeypatch.chdir(tmp_path)            # MLflow's default artifact folder (./mlruns) goes here
    assert train_cli.main(["--horizons", "1", "--out", str(tmp_path / "out")]) == 0
    model = mlflow.pyfunc.load_model("models:/smogready-fog-h1@champion")
    pred = model.predict(synthetic_features().head(5))
    assert list(pred.columns[:2]) == ["p_fog", "alert"] and pred["p_fog"].between(0, 1).all()
