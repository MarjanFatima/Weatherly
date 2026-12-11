"""Monitoring tests: /metrics exposes the ML numbers, never breaks, and alerts/dashboard use real metric names."""
import json
import re
from pathlib import Path

import pandas as pd
import yaml
from fastapi.testclient import TestClient

import backend.main as api

ROOT = Path(__file__).resolve().parents[1]
MON = ROOT / "monitoring"


def test_metrics_include_ml_numbers(data_dir):
    v = data_dir / "validated"
    v.mkdir()
    pd.DataFrame({"station": ["OPLA", "OPLA"], "timestamp_local": ["2026-12-10T10:00:00+05:00", "2026-12-10T11:00:00+05:00"]}) \
        .to_csv(v / "metar_hourly.csv", index=False)
    fb = data_dir / "feedback"
    fb.mkdir()
    (fb / "live_monitoring.json").write_text(json.dumps({
        "performance": {"1": {"skill_vs_climatology": 0.4, "brier": 0.05, "csi": 0.5, "scored": 150, "baseline_brier": 0.075}},
        "retrain": False, "warnings": [], "model_age_days": 30, "drift_psi": {"fc_rh_mean": 0.12},
        "scorecard": {"saved_pkr": 314500, "cost_smogready_pkr": 637500, "cost_always_send_pkr": 952000, "holds": 20}}))
    pd.DataFrame({"recorded_at": ["2026-12-10T15:05:00+05:00"]}).to_csv(fb / "predictions.csv", index=False)
    pd.DataFrame({"action": ["promote", "reject", "promote"]}).to_csv(fb / "promotions.csv", index=False)
    text = TestClient(api.app).get("/metrics").text
    assert 'smogready_data_age_hours{station="OPLA"}' in text
    assert 'smogready_live_skill{horizon="tonight"} 0.4' in text
    assert 'smogready_scorecard_pkr{kind="saved"} 314500.0' in text
    assert 'smogready_last_run_timestamp_seconds{task="forecast"}' in text
    assert 'smogready_model_decisions_total{action="promote"} 2.0' in text
    assert "smogready_drift_psi" in text and "smogready_model_age_days 30.0" in text


def test_metrics_work_without_any_files(data_dir):
    r = TestClient(api.app).get("/metrics")
    assert r.status_code == 200 and "smogready_requests_total" in r.text


def _metric_names(text):
    return set(re.findall(r"smogready_[a-z_]+", text))


def test_alerts_and_dashboard_use_real_metrics():
    code = (ROOT / "backend" / "ml_metrics.py").read_text(encoding="utf-8") + (ROOT / "backend" / "main.py").read_text(encoding="utf-8")
    defined = _metric_names(code)
    known = defined | {n + s for n in defined for s in ("_total", "_bucket", "_count", "_sum", "_created")}
    rules = yaml.safe_load((MON / "prometheus" / "alerts.yml").read_text(encoding="utf-8"))
    alerts = [r for g in rules["groups"] for r in g["rules"]]
    assert alerts and all(r["labels"]["severity"] in ("critical", "warning", "info") for r in alerts)
    used = _metric_names(json.dumps(alerts)) | _metric_names((MON / "grafana" / "dashboards" / "smogready.json").read_text(encoding="utf-8"))
    assert used - known == set(), f"unknown metrics: {used - known}"


def test_dashboard_is_well_formed():
    d = json.loads((MON / "grafana" / "dashboards" / "smogready.json").read_text(encoding="utf-8"))
    ids = [p["id"] for p in d["panels"]]
    assert d["uid"] == "smogready" and len(ids) == len(set(ids))
    assert all(t["datasource"]["uid"] == "prometheus" for p in d["panels"] for t in p.get("targets", []))
    assert all(p["gridPos"]["x"] + p["gridPos"]["w"] <= 24 for p in d["panels"])
