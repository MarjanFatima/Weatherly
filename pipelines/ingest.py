"""Ingestion entry point.

  python -m pipelines.ingest backfill --start 2022-10-01 --end 2026-11-20
  python -m pipelines.ingest incremental
  python -m pipelines.ingest incremental --sources metar --stations OPLA,OPST

backfill:    METAR history, archived forecasts, CAMS history for a date range
incremental: new METAR reports (with a 48 h overlap), today's live forecast issue, recent and coming CAMS

A failing source or station is recorded in data/state/ingest_state.json and the run carries on,
so one outage never blocks the others. The validation step then flags stale data.
"""
from __future__ import annotations

import argparse
import logging
import sys

from ml.config import load_stations
from ml.ingestion import metar, openmeteo, state

log = logging.getLogger("ingest")
SOURCES = ("metar", "forecast", "cams")


def run(mode: str, sources=SOURCES, stations: list[str] | None = None, start: str | None = None,
        end: str | None = None) -> dict:
    reg = load_stations()
    if stations:
        reg = reg[reg["station"].isin(stations)]
    summary = {"ok": 0, "failed": 0, "rows_added": 0, "errors": []}
    for st in reg.itertuples():
        for source in sources:
            try:
                if source == "metar":
                    n = metar.backfill(st.station, start, end) if mode == "backfill" else metar.incremental(st.station)
                elif source == "forecast":
                    n = (openmeteo.backfill_forecast_history(st.station, st.lat, st.lon, start, end)
                         if mode == "backfill" else openmeteo.live_forecast(st.station, st.lat, st.lon))
                elif source == "cams":
                    n = (openmeteo.backfill_cams(st.station, st.lat, st.lon, start, end)
                         if mode == "backfill" else openmeteo.live_cams(st.station, st.lat, st.lon))
                else:
                    raise ValueError(f"unknown source {source}")
                state.record(source, st.station, ok=True, rows_added=n)
                summary["ok"] += 1
                summary["rows_added"] += n
                log.info("%-8s %s: +%s rows", source, st.station, n)
            except Exception as e:  # keep going; validation reports staleness
                state.record(source, st.station, ok=False, error=f"{type(e).__name__}: {e}")
                summary["failed"] += 1
                summary["errors"].append(f"{source}/{st.station}: {e}")
                log.error("%-8s %s FAILED: %s", source, st.station, e)
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["backfill", "incremental"])
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--sources", default=",".join(SOURCES))
    ap.add_argument("--stations", help="comma-separated airport codes (default: all active)")
    a = ap.parse_args(argv)
    if a.mode == "backfill" and not (a.start and a.end):
        ap.error("backfill needs --start and --end (YYYY-MM-DD)")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    s = run(a.mode, a.sources.split(","), a.stations.split(",") if a.stations else None, a.start, a.end)
    print(f"done: {s['ok']} ok, {s['failed']} failed, {s['rows_added']} rows added")
    return 1 if s["ok"] == 0 and s["failed"] > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
