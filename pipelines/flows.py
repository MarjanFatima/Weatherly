"""Prefect schedules: data downloads (Module 1) and the daily MLOps feedback loop.

  python -m pipelines.flows run-hourly      # run once now (no server needed)
  python -m pipelines.flows run-daily
  python -m pipelines.flows run-forecast
  python -m pipelines.flows run-morning
  python -m pipelines.flows serve           # keep running and trigger on schedule

Schedules (Pakistan time):
  hourly_ingest     at :10 every hour   new airport reports, then validation
  daily_inputs      at 14:30 daily      live weather forecast + CAMS, then validation
  daily_forecast    at 15:05 daily      build today's inputs, forecast with the champion, log forecasts + advice
  morning_feedback  at 10:30 daily      score last night, monitor (skill, PKR scorecard, drift, model age),
                                        retrain + gate + promote when needed, tell the API to reload
"""
from __future__ import annotations

import sys

from prefect import flow, get_run_logger, task

from pipelines import ingest, validate


@task(retries=2, retry_delay_seconds=300)
def ingest_task(sources: tuple[str, ...]) -> dict:
    summary = ingest.run("incremental", sources)
    if summary["ok"] == 0 and summary["failed"]:
        raise RuntimeError(f"every source failed: {summary['errors'][:3]}")
    return summary


@task
def validate_task() -> dict:
    payload = validate.run(as_of="now")
    if payload["status"] == "fail":
        failed = [r for r in payload["results"] if r["status"] == "fail"]
        raise RuntimeError(f"validation failed: {failed[:3]}")
    return {"status": payload["status"], "counts": payload["counts"]}


@flow(name="hourly_ingest")
def hourly_ingest():
    log = get_run_logger()
    s = ingest_task(("metar",))
    v = validate_task()
    log.info("ingest %s | validation %s", {k: s[k] for k in ("ok", "failed", "rows_added")}, v)


@task
def forecast_task() -> dict:
    from backend.service import ForecastService, today_karachi
    from ml.feedback.loop import record_forecast
    from pipelines.build_features import build_live
    day = today_karachi()
    try:
        build_live(str(day))                      # data/features/live_<day>.csv from the 14:30 forecast
    except SystemExit as e:
        raise RuntimeError(f"no live inputs for {day}: {e}")
    return record_forecast(ForecastService(), day)


@task
def morning_task(allow_retrain: bool) -> dict:
    from backend.service import ForecastService, today_karachi
    from pipelines.feedback import morning
    return morning(ForecastService(), today_karachi(), allow_retrain=allow_retrain)


@flow(name="daily_forecast")
def daily_forecast():
    log = get_run_logger()
    log.info("forecast %s", forecast_task())


@flow(name="morning_feedback")
def morning_feedback(allow_retrain: bool = True):
    log = get_run_logger()
    ingest_task(("metar",))                       # make sure last night's reports are in
    validate_task()
    r = morning_task(allow_retrain)
    log.info("scored %s | decision %s | %s", r["scored"], r["decision"], r.get("reasons"))
    if r.get("retrain"):
        log.info("retrain: %s", r["retrain"])


@flow(name="daily_inputs")
def daily_inputs():
    log = get_run_logger()
    s = ingest_task(("forecast", "cams"))
    v = validate_task()
    log.info("ingest %s | validation %s", {k: s[k] for k in ("ok", "failed", "rows_added")}, v)


def serve():
    from prefect import serve as prefect_serve
    from prefect.schedules import Cron
    prefect_serve(
        hourly_ingest.to_deployment(name="hourly", schedule=Cron("10 * * * *", timezone="Asia/Karachi")),
        daily_inputs.to_deployment(name="daily", schedule=Cron("30 14 * * *", timezone="Asia/Karachi")),
        daily_forecast.to_deployment(name="forecast", schedule=Cron("5 15 * * *", timezone="Asia/Karachi")),
        morning_feedback.to_deployment(name="morning", schedule=Cron("30 10 * * *", timezone="Asia/Karachi")),
    )


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "serve"
    {"run-hourly": hourly_ingest, "run-daily": daily_inputs, "run-forecast": daily_forecast,
     "run-morning": morning_feedback, "serve": serve}[cmd]()
