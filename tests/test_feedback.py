"""Feedback-loop tests: logs, scoring, monitoring, drift, retraining, promotion, rollback and replay."""
import numpy as np
import pandas as pd
import pytest

from backend.service import ForecastService
from ml.feedback import loop
from ml.feedback.retrain import promote, retrain, rollback
from pipelines import feedback as fb
from pipelines import train as train_cli
from tests.test_models import _write_features


@pytest.fixture
def setup(data_dir, tmp_path):
    _write_features(data_dir)
    out = tmp_path / "out"
    assert train_cli.main(["--no-mlflow", "--out", str(out)]) == 0
    loop.use_folder("feedback")
    return ForecastService(models_dir=out / "models", source="local")


def test_psi_detects_a_shift():
    rng = np.random.default_rng(0)
    base = rng.normal(0, 1, 2000)
    assert loop.psi(base, rng.normal(0, 1, 300)) < 0.1
    assert loop.psi(base, rng.normal(1.5, 1, 300)) > 0.25


def test_logs_replace_same_day(setup):
    loop.append_log("advice", pd.DataFrame({"issue_date": ["2025-12-01"], "corridor": ["M11"], "horizon": [1], "x": [1]}),
                    ["issue_date", "corridor", "horizon"])
    loop.append_log("advice", pd.DataFrame({"issue_date": ["2025-12-01"], "corridor": ["M11"], "horizon": [1], "x": [2]}),
                    ["issue_date", "corridor", "horizon"])
    a = loop.read_log("advice")
    assert len(a) == 1 and a["x"].iloc[0] == 2


def test_forecast_score_monitor(setup):
    service = setup
    for day in pd.date_range("2025-12-01", "2025-12-10"):
        r = loop.record_forecast(service, day.date())
        assert r["forecasts"] == 4                         # 2 airports x tonight + tomorrow
    s = loop.score(pd.Timestamp("2025-12-11").date())
    assert s["scored"] > 0 and s["up_to_night"] == "2025-12-10"
    assert loop.score(pd.Timestamp("2025-12-11").date())["scored"] == 0      # nothing scored twice
    m = loop.monitor(service, pd.Timestamp("2025-12-11").date())
    assert m["performance"][1]["scored"] > 0 and m["scorecard"] is not None
    assert (loop.feedback_dir() / "live_monitoring.md").exists()


def test_retrain_promote_and_rollback_local(setup):
    service = setup
    before = (service.models_dir / "fog_h1.joblib").read_bytes()
    res = retrain(service, pd.Timestamp("2026-02-15"), horizons=(1,), use_mlflow=False)
    assert res[0]["action"] in ("promote", "reject") and res[0]["holdout_rows"] > 0
    log = loop.read_log("promotions")
    assert len(log) >= 1
    if res[0]["action"] == "promote":
        assert (service.models_dir / "fog_h1.joblib").read_bytes() != before
        rollback(1, use_mlflow=False, models_dir=service.models_dir)
        assert (service.models_dir / "fog_h1.joblib").read_bytes() == before
        assert loop.read_log("promotions")["action"].iloc[-1] == "rollback"


def test_promote_and_rollback_in_mlflow(data_dir, tmp_path, monkeypatch):
    pytest.importorskip("mlflow")
    from mlflow import MlflowClient
    _write_features(data_dir)
    monkeypatch.setenv("MLFLOW_TRACKING_URI", f"sqlite:///{tmp_path / 'mlflow.db'}")
    monkeypatch.chdir(tmp_path)
    loop.use_folder("feedback")
    assert train_cli.main(["--horizons", "1", "--out", str(tmp_path / "out")]) == 0
    import joblib
    model = joblib.load(tmp_path / "out" / "models" / "fog_h1.joblib")
    label = promote(model, 1, use_mlflow=True, reason="test")
    client = MlflowClient()
    assert str(client.get_model_version_by_alias("smogready-fog-h1", "champion").version) == label.split(":")[1]
    rollback(1, use_mlflow=True)
    assert str(client.get_model_version_by_alias("smogready-fog-h1", "champion").version) == "1"


def test_replay_runs_the_loop(setup):
    r = fb.replay("2025-12-01", "2026-01-31", models_src=setup.models_dir)
    assert r["final"]["performance"][1]["scored"] > 0
    assert (loop.feedback_dir().parent / "feedback_replay" / "monitoring.csv").exists()
    assert loop.feedback_dir().name == "feedback"           # replay switched back to the live folder
