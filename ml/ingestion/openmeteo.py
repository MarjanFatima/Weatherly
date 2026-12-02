"""Weather forecasts and CAMS PM2.5 from Open-Meteo (no key).

- Historical Forecast API: archived forecasts for training and back-tests
- Forecast API: live forecasts for the coming nights; each run is stored with its issue time
- Air Quality API: CAMS PM2.5 (history and forecast)
Times are requested in Asia/Karachi and stored as local time.
"""
from __future__ import annotations

import logging

import pandas as pd

from ml.config import (CAMS_VARS, FORECAST_VARS, LIVE_FORECAST_DAYS, OM_AIR_URL, OM_FORECAST_URL,
                       OM_HIST_FORECAST_URL, TZ)
from ml.ingestion import http, storage

log = logging.getLogger(__name__)


def fetch_hourly(url: str, lat: float, lon: float, variables: list[str], start: str | None = None,
                 end: str | None = None, forecast_days: int | None = None, past_days: int | None = None) -> pd.DataFrame:
    params = {"latitude": lat, "longitude": lon, "hourly": ",".join(variables), "timezone": TZ}
    if start:
        params.update(start_date=start, end_date=end)
    if forecast_days is not None:
        params["forecast_days"] = forecast_days
    if past_days is not None:
        params["past_days"] = past_days
    try:
        js = http.get(url, params=params)
    except http.BadRequest:
        if "visibility" in variables:  # not every model or period offers visibility
            log.warning("visibility rejected by %s; retrying without it", url)
            return fetch_hourly(url, lat, lon, [v for v in variables if v != "visibility"],
                                start, end, forecast_days, past_days)
        raise
    df = pd.DataFrame(js.get("hourly", {}))
    if df.empty or "time" not in df:
        raise http.SourceError(f"no hourly data from {url}")
    df = df.rename(columns={"time": "time_local"})
    df["time_local"] = pd.to_datetime(df["time_local"]).dt.strftime("%Y-%m-%dT%H:%M")
    df["ingested_at"] = pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ")
    return df


def _chunks(start: str, end: str):
    s, e = pd.Timestamp(start), pd.Timestamp(end)
    for y in range(s.year, e.year + 1):
        a, b = max(s, pd.Timestamp(f"{y}-01-01")), min(e, pd.Timestamp(f"{y}-12-31"))
        if a <= b:
            yield a.strftime("%Y-%m-%d"), b.strftime("%Y-%m-%d")


def backfill_forecast_history(station: str, lat: float, lon: float, start: str, end: str) -> int:
    added = 0
    for a, b in _chunks(start, end):
        df = fetch_hourly(OM_HIST_FORECAST_URL, lat, lon, FORECAST_VARS, a, b)
        df.insert(0, "station", station)
        added += storage.append_dedup("forecast_history", station, df)
    return added


def backfill_cams(station: str, lat: float, lon: float, start: str, end: str) -> int:
    added = 0
    for a, b in _chunks(start, end):
        df = fetch_hourly(OM_AIR_URL, lat, lon, CAMS_VARS, a, b)
        df.insert(0, "station", station)
        added += storage.append_dedup("cams", station, df)
    return added


def live_forecast(station: str, lat: float, lon: float, now: pd.Timestamp | None = None) -> int:
    """Store today's forecast for the next nights as one issue file (keeps the issue time)."""
    now = now or pd.Timestamp.now(tz=TZ)
    df = fetch_hourly(OM_FORECAST_URL, lat, lon, FORECAST_VARS, forecast_days=LIVE_FORECAST_DAYS)
    df.insert(0, "station", station)
    df.insert(1, "issued_at", now.tz_convert(TZ).strftime("%Y-%m-%dT%H:%M"))
    storage.write_live_issue(station, now.tz_convert(TZ), df)
    return len(df)


def live_cams(station: str, lat: float, lon: float) -> int:
    df = fetch_hourly(OM_AIR_URL, lat, lon, CAMS_VARS, forecast_days=LIVE_FORECAST_DAYS, past_days=2)
    df.insert(0, "station", station)
    return storage.append_dedup("cams", station, df)
