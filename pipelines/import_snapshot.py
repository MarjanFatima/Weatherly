"""Import the feasibility download (visibility_out/cache) as raw snapshot v1.

  python -m pipelines.import_snapshot path/to/visibility_out/cache

Writes data/raw/metar/, data/raw/forecast_history/ and data/raw/cams/ in the pipeline's format,
so nobody has to re-download four years of data. Freeze the result with DVC afterwards.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

from ml.config import load_stations
from ml.ingestion import storage

FC_COLS = ["temperature_2m", "relative_humidity_2m", "dew_point_2m", "wind_speed_10m", "cloud_cover", "visibility"]


def run(cache: Path) -> dict:
    counts = {}
    for st in load_stations(active_only=False)["station"]:
        mf, wf = cache / f"metar_{st}.csv", cache / f"wx_{st}.csv"
        if mf.exists():
            m = pd.read_csv(mf, low_memory=False)
            m["utc"] = pd.to_datetime(m["utc"], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            m["station"] = st
            m["ingested_at"] = "snapshot_v1"
            cols = ["station", "utc", "lat", "lon", "vsby", "tmpf", "dwpf", "relh", "sknt", "wxcodes", "ingested_at"]
            for c in cols:
                if c not in m:
                    m[c] = pd.NA
            counts[f"metar/{st}"] = storage.append_dedup("metar", st, m[cols])
        if wf.exists():
            w = pd.read_csv(wf)
            w["time_local"] = pd.to_datetime(w["time"]).dt.strftime("%Y-%m-%dT%H:%M")
            w["station"] = st
            w["ingested_at"] = "snapshot_v1"
            fc = w[["station", "time_local"] + [c for c in FC_COLS if c in w] + ["ingested_at"]]
            counts[f"forecast_history/{st}"] = storage.append_dedup("forecast_history", st, fc)
            if "pm2_5" in w:
                counts[f"cams/{st}"] = storage.append_dedup("cams", st, w[["station", "time_local", "pm2_5", "ingested_at"]])
    return counts


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cache", type=Path, help="the visibility_out/cache folder from the feasibility run")
    a = ap.parse_args(argv)
    if not a.cache.is_dir():
        ap.error(f"{a.cache} is not a folder")
    counts = run(a.cache)
    for k, v in counts.items():
        print(f"{k:28} {v:>8} rows")
    if not counts:
        print("no metar_*.csv or wx_*.csv files found")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
