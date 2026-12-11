"""Modules 4 and 5 tests: corridor advice, messages, reasons and the API endpoints."""
import pandas as pd
import pytest
from fastapi.testclient import TestClient

import backend.main as api
from backend.service import ForecastService
from ml.advice import messages
from ml.advice.corridors import Corridor, corridor_advice, load_corridors, station_forecasts
from ml.evaluation.business import CostModel
from pipelines import train as train_cli
from tests.test_models import _write_features, synthetic_features

COSTS = CostModel(hold_pkr=17_000, stuck_pkr=59_500, hold_breakdown={}, stuck_breakdown={})
CORR = [Corridor("M11", "M-11 Lahore–Sialkot", "M-11", ("OPLA", "OPST"), 90, "high", "Lahore–Gujranwala–Sialkot road"),
        Corridor("FAR", "Far section", "M-9", ("OPLA",), 300, "low", "N-5")]


@pytest.fixture
def trained(data_dir, tmp_path):
    _write_features(data_dir)
    out = tmp_path / "out"
    assert train_cli.main(["--no-mlflow", "--out", str(out)]) == 0
    return out / "models"


def _models(models_dir):
    import joblib
    return {h: joblib.load(models_dir / f"fog_h{h}.joblib") for h in (1, 2)}


def test_corridor_registry_is_valid():
    cs = load_corridors()
    assert any("–" in c.name for c in cs)            # en dash read as UTF-8, not as "â€“" (Windows default encoding)
    assert {c.motorway for c in cs} >= {"M-2", "M-3", "M-4", "M-5", "M-11"}
    assert all(c.confidence in ("high", "medium", "low") and c.airports and c.alternative for c in cs)


def test_corridor_takes_highest_airport_and_writes_messages(trained):
    models = _models(trained)
    d = synthetic_features()
    rows = d[d["night"] == pd.Timestamp("2025-12-20")].assign(horizon=1)
    st = station_forecasts(models, rows)
    st.loc[st["station"] == "OPST", "p_fog"] = 0.80         # force a clear hold on one airport
    st.loc[st["station"] == "OPLA", "p_fog"] = 0.05
    adv = {a["corridor"]: a for a in corridor_advice(st, models, COSTS, CORR)}
    m11 = adv["M11"]
    assert m11["p_fog"] == 0.8 and m11["driven_by"] == "OPST" and m11["advice"] == "hold_or_reroute"
    assert len(m11["message"]) == 2                                                      # dispatcher message is 2 lines
    assert m11["message"][0] == "🔴 M-11 Lahore–Sialkot, tonight: HOLD (80% fog chance)"
    assert m11["message"][1] == "Alternative route: Lahore–Gujranwala–Sialkot road"
    assert m11["saving_if_hold_pkr"] == 30_600                                          # 0.8*59,500 - 17,000
    assert "reroute" not in " ".join(m11["message"]).lower()                             # only SEND or HOLD
    far = adv["FAR"]
    assert far["advice"] == "send" and ": SEND (" in far["message"][0] and len(far["message"]) == 2
    assert "Far from an airport" in far["message"][1]                                    # low confidence note


def test_tomorrow_and_missing_messages(trained):
    models = _models(trained)
    st = pd.DataFrame([{"station": "OPLA", "horizon": 2, "night": pd.Timestamp("2025-12-21"), "p_fog": 0.6},
                       {"station": "none", "horizon": 1, "night": pd.Timestamp("2025-12-20"), "p_fog": None}])
    d = synthetic_features()
    extra = d[(d["night"] == pd.Timestamp("2025-12-21")) & (d["station"] == "OPLA")].drop(columns="horizon").assign(horizon=2)
    st = pd.concat([st, extra], ignore_index=True).drop_duplicates(["station", "horizon"], keep="last")
    st.loc[(st["station"] == "OPLA") & (st["horizon"] == 2), "p_fog"] = 0.6
    adv = corridor_advice(st, models, COSTS, CORR[:1])
    tomorrow = next(a for a in adv if a["horizon"] == 2)
    assert "tomorrow night" in tomorrow["message"][0] and len(tomorrow["message"]) == 2
    tonight = next(a for a in adv if a["horizon"] == 1)
    assert tonight["advice"] is None and "NO FORECAST" in tonight["message"][0]


def test_phrases_and_languages():
    t = messages.templates("en")
    assert messages.nights_phrase(0.04, t)[0] == "fewer than 1 night in 10"
    assert messages.nights_phrase(0.62, t) == ("about 6 nights in 10", "get")
    assert messages.risk_level(0.62, 0.286) == "high" and messages.risk_level(0.35, 0.286) == "moderate"
    with pytest.raises(ValueError):
        messages.templates("ur")


@pytest.fixture
def client(trained, monkeypatch):
    monkeypatch.setattr(api, "_service", ForecastService(models_dir=trained, source="local"))
    api._record_model_metrics()
    return TestClient(api.app)


def test_api_endpoints(client):
    h = client.get("/health").json()
    assert h["status"] == "ok" and h["models"]["1"]["source"] == "local"
    r = client.get("/forecast/corridors", params={"date": "2025-12-20"})
    assert r.status_code == 200 and r.json()["data_source"] == "archive"
    advice = r.json()["corridors"]
    assert {a["horizon"] for a in advice} == {1, 2} and all(a["message"] for a in advice)
    st = client.get("/forecast/stations", params={"date": "2025-12-20", "horizon": 1}).json()["stations"]
    assert {s["station"] for s in st} == {"OPLA", "OPST"} and all(0 <= s["p_fog"] <= 1 for s in st)
    one = client.get("/route-advice", params={"corridor": "M11", "night": "tomorrow", "date": "2025-12-20"}).json()
    assert one["corridor"] == "M11" and one["horizon"] == 2
    assert client.get("/route-advice", params={"corridor": "nope"}).status_code == 404
    assert client.get("/forecast/corridors", params={"language": "fr"}).status_code == 400
    sc = client.get("/scorecard", params={"start": "2025-11-01", "end": "2026-02-28"}).json()
    assert sc["nights"] > 0 and "saved_pkr" in sc["totals"]
    assert "smogready_requests_total" in client.get("/metrics").text
    assert client.post("/admin/reload-model").json()["reloaded"] is True


def test_api_without_data_still_answers(client):
    r = client.get("/forecast/corridors", params={"date": "2031-01-01"}).json()
    assert r["data_source"] == "missing" and all(a["advice"] is None for a in r["corridors"])


def test_settings_new_name_wins_and_old_name_still_works(monkeypatch):
    from ml.config import env
    monkeypatch.delenv("RASTACLEAR_MODEL_SOURCE", raising=False)
    monkeypatch.setenv("SMOGREADY_MODEL_SOURCE", "local")              # name from before the rename
    assert env("MODEL_SOURCE", "auto") == "local"
    monkeypatch.setenv("RASTACLEAR_MODEL_SOURCE", "mlflow")
    assert env("MODEL_SOURCE", "auto") == "mlflow"
    monkeypatch.delenv("RASTACLEAR_MODEL_SOURCE"); monkeypatch.delenv("SMOGREADY_MODEL_SOURCE")
    assert env("MODEL_SOURCE", "auto") == "auto"
