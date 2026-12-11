"""Clear Rasta API (Module 5).

  uvicorn backend.main:app --reload --port 8010     # then open http://127.0.0.1:8010 (redirects to /docs)

Endpoints
  GET  /health                         service status and which model versions are loaded
  GET  /forecast/stations              fog chance per airport, tonight and tomorrow night
  GET  /forecast/corridors             advice per motorway section, with ready-made messages and reasons
  GET  /route-advice                   advice for one motorway section and night
  GET  /scorecard                      replay of the advice over past nights, in PKR
  GET  /metrics                        Prometheus metrics: requests, latency, advice, model version, plus data
                                       freshness, live skill, PKR saved, drift and retraining (ml_metrics.py)
  GET  /monitoring                     latest live monitoring: skill, PKR scorecard, drift, retrain decision
  POST /admin/reload-model             reload the champion after a promotion or rollback (no redeploy)
Dates are issue days (forecasts are issued at 3pm Pakistan time); default = today.
"""
from __future__ import annotations

import os
import time
from datetime import date as Date
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, Counter, Gauge, Histogram, generate_latest

from backend.ml_metrics import RastaClearCollector
from backend.schemas import CorridorAdvice, CorridorsResponse, Health, Scorecard, StationForecast, StationsResponse
from backend.service import ForecastService, today_karachi
from ml.advice.messages import LANGUAGES

REQUESTS = Counter("smogready_requests_total", "API requests", ["endpoint", "status"])
LATENCY = Histogram("smogready_request_seconds", "API request time", ["endpoint"])
ADVICE = Counter("smogready_advice_total", "Advice given", ["corridor", "horizon", "advice"])
FOG_CHANCE = Gauge("smogready_corridor_fog_probability", "Latest fog chance served", ["corridor", "horizon"])
MODEL_VERSION = Gauge("smogready_model_info", "Loaded model (value 1)", ["horizon", "source", "version", "experiment"])
MISSING = Counter("smogready_missing_inputs_total", "Requests with no input data for the day")
try:
    REGISTRY.register(RastaClearCollector())       # data, model, business and MLOps numbers (see ml_metrics.py)
except ValueError:                               # already registered (e.g. module reloaded in tests)
    pass

app = FastAPI(title="Clear Rasta API", version="1.0",
              description="Dense-fog risk and send / hold-or-reroute advice for Punjab motorways.")
# Let a web UI on another port (e.g. the dispatcher console on :8080) call this API from the browser.
# Set CORS_ORIGINS to a comma-separated list to restrict it.
app.add_middleware(CORSMiddleware, allow_origins=os.environ.get("CORS_ORIGINS", "*").split(","),
                   allow_methods=["GET", "POST"], allow_headers=["*"])
_service: ForecastService | None = None


def service() -> ForecastService:
    global _service
    if _service is None:
        _service = ForecastService()
        _record_model_metrics()
    return _service


def _record_model_metrics():
    MODEL_VERSION.clear()
    for h, i in _service.model_info.items():
        MODEL_VERSION.labels(str(h), i["source"], str(i.get("version", i.get("file", "-"))), i["experiment"]).set(1)


@app.middleware("http")
async def track(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    path = request.scope.get("route").path if request.scope.get("route") else request.url.path
    if path != "/metrics":
        REQUESTS.labels(path, str(response.status_code)).inc()
        LATENCY.labels(path).observe(time.perf_counter() - start)
    return response


def _language(language: str) -> str:
    if language not in LANGUAGES:
        raise HTTPException(400, f"language {language!r} not available yet; choose from {', '.join(LANGUAGES)}")
    return language


@app.get("/", include_in_schema=False)
def home():
    return RedirectResponse("/docs")


@app.get("/health", response_model=Health)
def health():
    s = service()
    return {"status": "ok", "models": {str(h): i for h, i in s.model_info.items()},
            "hold_cost_pkr": s.costs.hold_pkr, "stuck_cost_pkr": s.costs.stuck_pkr,
            "hold_when_fog_chance_above": round(s.costs.break_even, 3), "languages": list(LANGUAGES)}


@app.get("/forecast/stations", response_model=StationsResponse)
def forecast_stations(date: Date | None = None,
                      horizon: int | None = Query(None, ge=1, le=2, description="1 = tonight, 2 = tomorrow night")):
    day = date or today_karachi()
    st, src = service().stations(day)
    if not len(st):
        MISSING.inc()
    if horizon and len(st):
        st = st[st["horizon"] == horizon]
    items = [StationForecast(station=r.station, horizon=int(r.horizon), night=str(r.night.date()),
                             p_fog=round(float(r.p_fog), 3), model=r.model) for r in st.itertuples()] if len(st) else []
    return {"issue_date": str(day), "data_source": src, "stations": items}


@app.get("/forecast/corridors", response_model=CorridorsResponse)
def forecast_corridors(date: Date | None = None, language: str = "en"):
    day = date or today_karachi()
    adv, src = service().corridors_advice(day, _language(language))
    if src == "missing":
        MISSING.inc()
    for a in adv:
        if a["advice"]:
            ADVICE.labels(a["corridor"], str(a["horizon"]), a["advice"]).inc()
            FOG_CHANCE.labels(a["corridor"], str(a["horizon"])).set(a["p_fog"])
    return {"issue_date": str(day), "data_source": src, "corridors": adv}


@app.get("/route-advice", response_model=CorridorAdvice)
def route_advice(corridor: str = Query(..., description="e.g. M2-LHR, M3, M11"),
                 night: Literal["tonight", "tomorrow"] = "tonight", date: Date | None = None, language: str = "en"):
    s = service()
    ids = [c.id for c in s.corridors]
    if corridor not in ids:
        raise HTTPException(404, f"unknown corridor {corridor!r}; choose from {', '.join(ids)}")
    adv, _ = s.corridors_advice(date or today_karachi(), _language(language))
    h = 1 if night == "tonight" else 2
    return next(a for a in adv if a["corridor"] == corridor and a["horizon"] == h)


@app.get("/scorecard", response_model=Scorecard)
def scorecard(start: Date = Date(2025, 11, 1), end: Date = Date(2026, 2, 28)):
    if end < start:
        raise HTTPException(400, "end must be on or after start")
    return service().scorecard(start, end)


@app.get("/monitoring")
def monitoring():
    import json

    from ml.feedback.loop import feedback_dir
    f = feedback_dir() / "live_monitoring.json"
    if not f.exists():
        raise HTTPException(404, "no monitoring report yet; it is written by the morning feedback job "
                                 "(python -m pipelines.feedback morning)")
    return json.loads(f.read_text(encoding="utf-8"))


@app.post("/admin/reload-model")
def reload_model():
    info = service().load_models()
    _record_model_metrics()
    return {"reloaded": True, "models": {str(h): i for h, i in info.items()}}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
