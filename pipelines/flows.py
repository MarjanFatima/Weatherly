"""Prefect schedules for Module 1.

  python -m pipelines.flows run-hourly    # run once now (no server needed)
  python -m pipelines.flows run-daily
  python -m pipelines.flows serve         # keep running and trigger on schedule

Schedules (Pakistan time):
  hourly_ingest  at :10 every hour   new airport reports, then validation
  daily_inputs   at 14:30 daily      live weather forecast + CAMS, then validation
                                     (ready before the 3pm forecast is issued)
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
    )


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "serve"
    {"run-hourly": hourly_ingest, "run-daily": daily_inputs, "serve": serve}[cmd]()
