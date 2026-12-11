"""Ingestion state: last success and last error per source and station, for freshness checks."""
from __future__ import annotations

import json

import pandas as pd

from ml.config import STALE_AFTER_H, paths


def load() -> dict:
    f = paths().state_file
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def save(state: dict) -> None:
    f = paths().state_file
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")


def record(source: str, station: str, ok: bool, rows_added: int = 0, error: str | None = None,
           now: pd.Timestamp | None = None) -> None:
    now = now or pd.Timestamp.now(tz="UTC")
    state = load()
    entry = state.setdefault(source, {}).setdefault(station, {})
    entry["last_attempt"] = now.isoformat()
    if ok:
        entry["last_success"] = now.isoformat()
        entry["rows_added"] = int(rows_added)
        entry["last_error"] = None
    else:
        entry["last_error"] = (error or "unknown error")[:500]
    save(state)


def staleness(now: pd.Timestamp | None = None) -> pd.DataFrame:
    """Hours since the last successful ingest per source and station, and whether that is stale."""
    now = now or pd.Timestamp.now(tz="UTC")
    rows = []
    for source, stations in load().items():
        for station, e in stations.items():
            last = e.get("last_success")
            hours = (now - pd.Timestamp(last)).total_seconds() / 3600 if last else None
            limit = STALE_AFTER_H.get(source, 24)
            rows.append({"source": source, "station": station, "hours_since_success": hours,
                         "stale": hours is None or hours > limit, "last_error": e.get("last_error")})
    return pd.DataFrame(rows)
