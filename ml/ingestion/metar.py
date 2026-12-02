"""Airport weather reports (METAR) from the Iowa Environmental Mesonet archive.

API: https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py (no key; rate-limited by IP).
Raw rows are stored as downloaded (UTC, US units); conversion happens in validation.
"""
from __future__ import annotations

import logging
import time
from io import StringIO

import pandas as pd

from ml.config import IEM_PAUSE_S, IEM_URL, INCREMENTAL_OVERLAP_H, METAR_VARS
from ml.ingestion import http, storage

log = logging.getLogger(__name__)
RAW_COLUMNS = ["station", "utc", "lat", "lon"] + METAR_VARS + ["ingested_at"]


def parse_iem_csv(text: str, station: str) -> pd.DataFrame:
    """Turn the archive's CSV answer into normalised raw rows."""
    if not text.strip():
        return pd.DataFrame(columns=RAW_COLUMNS)
    df = pd.read_csv(StringIO(text), comment="#", na_values=["M"], keep_default_na=True, low_memory=False)
    if "valid" not in df.columns:
        raise http.SourceError(f"unexpected archive answer for {station}: {text[:200]}")
    df = df.rename(columns={"valid": "utc"})
    df["utc"] = pd.to_datetime(df["utc"], utc=True, errors="coerce")
    df = df.dropna(subset=["utc"])
    df["utc"] = df["utc"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    df["station"] = station
    for c in RAW_COLUMNS:
        if c not in df.columns:
            df[c] = pd.NA
    for c in ["vsby", "tmpf", "dwpf", "relh", "sknt"]:
        df[c] = pd.to_numeric(df[c].replace("T", pd.NA), errors="coerce")
    df["ingested_at"] = pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ")
    return df[RAW_COLUMNS].drop_duplicates("utc", keep="last")


def fetch(station: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    params = [("station", station), ("tz", "Etc/UTC"), ("format", "onlycomma"), ("latlon", "yes"),
              ("missing", "M"), ("trace", "T"), ("report_type", "3"), ("report_type", "4"),
              ("sts", start.strftime("%Y-%m-%dT%H:%MZ")), ("ets", end.strftime("%Y-%m-%dT%H:%MZ"))]
    params += [("data", v) for v in METAR_VARS]
    return parse_iem_csv(http.get(IEM_URL, params=params, as_json=False), station)


def backfill(station: str, start: str, end: str) -> int:
    """Download a date range one calendar year at a time (keeps each request small)."""
    s = pd.Timestamp(start, tz="UTC")
    e = pd.Timestamp(end, tz="UTC") + pd.Timedelta(days=1)
    added = 0
    for year in range(s.year, e.year + 1):
        a = max(s, pd.Timestamp(f"{year}-01-01", tz="UTC"))
        b = min(e, pd.Timestamp(f"{year + 1}-01-01", tz="UTC"))
        if a >= b:
            continue
        added += storage.append_dedup("metar", station, fetch(station, a, b))
        log.info("METAR %s %s: total new rows %s", station, year, added)
        time.sleep(IEM_PAUSE_S)
    return added


def incremental(station: str, now: pd.Timestamp | None = None) -> int:
    """Fetch from (last stored report - overlap) to now."""
    now = now or pd.Timestamp.now(tz="UTC")
    last = storage.last_key("metar", station)
    start = (pd.Timestamp(last) if last else now - pd.Timedelta(days=7)) - pd.Timedelta(hours=INCREMENTAL_OVERLAP_H)
    added = storage.append_dedup("metar", station, fetch(station, start, now + pd.Timedelta(hours=1)))
    time.sleep(IEM_PAUSE_S)
    return added
