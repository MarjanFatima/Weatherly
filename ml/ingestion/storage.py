"""Raw storage: one CSV per source and station, appended with de-duplication.

Layout under data/raw/:
  metar/{station}.csv              airport reports, UTC, as downloaded
  forecast_history/{station}.csv   archived forecasts (Historical Forecast API), local time
  forecast_live/{station}/issued_YYYYmmddTHHMM.csv   each live forecast as issued
  cams/{station}.csv               CAMS PM2.5, local time
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pandas as pd

from ml.config import paths

KEYS = {"metar": "utc", "forecast_history": "time_local", "cams": "time_local"}


def raw_file(kind: str, station: str) -> Path:
    return paths().raw / kind / f"{station}.csv"


def read_raw(kind: str, station: str) -> pd.DataFrame:
    f = raw_file(kind, station)
    if not f.exists():
        return pd.DataFrame()
    return pd.read_csv(f, low_memory=False)


def _atomic_write(df: pd.DataFrame, f: Path) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    df.to_csv(tmp, index=False)
    os.replace(tmp, f)


def append_dedup(kind: str, station: str, new: pd.DataFrame) -> int:
    """Append rows, keep the newest copy of each key, sort. Returns the number of new keys."""
    if new is None or new.empty:
        return 0
    key = KEYS[kind]
    old = read_raw(kind, station)
    before = set(old[key].astype(str)) if not old.empty else set()
    both = pd.concat([old, new], ignore_index=True) if not old.empty else new.copy()
    both[key] = both[key].astype(str)
    both = both.drop_duplicates(key, keep="last").sort_values(key)
    _atomic_write(both, raw_file(kind, station))
    return len(set(both[key]) - before)


def last_key(kind: str, station: str):
    df = read_raw(kind, station)
    return None if df.empty else df[KEYS[kind]].astype(str).max()


def write_live_issue(station: str, issued_at: pd.Timestamp, df: pd.DataFrame) -> Path:
    f = paths().raw / "forecast_live" / station / f"issued_{issued_at:%Y%m%dT%H%M}.csv"
    _atomic_write(df, f)
    return f


def data_fingerprint(kinds=("metar", "forecast_history", "cams")) -> str:
    """Short hash of the raw files, logged with each validation run (DVC holds the real version)."""
    h = hashlib.sha256()
    for kind in kinds:
        for f in sorted((paths().raw / kind).glob("*.csv")):
            h.update(f.name.encode())
            with open(f, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
    return h.hexdigest()[:12]
