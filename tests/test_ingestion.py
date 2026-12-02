import pandas as pd
import pytest

from ml.ingestion import http, metar, openmeteo, state, storage
from pipelines import ingest

IEM_SAMPLE = """station,valid,lon,lat,vsby,tmpf,dwpf,relh,sknt,wxcodes
OPLA,2025-12-18 22:00,74.4036,31.5216,0.12,46.40,45.50,96.6,2.0,FG
OPLA,2025-12-18 22:30,74.4036,31.5216,0.03,46.40,45.50,96.6,M,FG
OPLA,2025-12-18 22:30,74.4036,31.5216,0.03,46.40,45.50,96.6,M,FG
OPLA,2025-12-18 23:00,74.4036,31.5216,M,46.00,45.00,96.0,1.0,
"""


def test_parse_iem_csv_normalises_and_dedups():
    df = metar.parse_iem_csv(IEM_SAMPLE, "OPLA")
    assert list(df.columns) == metar.RAW_COLUMNS
    assert len(df) == 3                                   # duplicate 22:30 removed
    assert df["utc"].iloc[0] == "2025-12-18T22:00:00Z"
    assert pd.isna(df["vsby"].iloc[2]) and pd.isna(df["sknt"].iloc[1])   # "M" -> missing


def test_parse_rejects_unexpected_answer():
    with pytest.raises(http.SourceError):
        metar.parse_iem_csv("<html>error</html>\n", "OPLA")


def test_append_dedup_keeps_one_copy_per_timestamp(data_dir):
    df = metar.parse_iem_csv(IEM_SAMPLE, "OPLA")
    assert storage.append_dedup("metar", "OPLA", df) == 3
    assert storage.append_dedup("metar", "OPLA", df.iloc[1:]) == 0   # overlap adds nothing
    assert len(storage.read_raw("metar", "OPLA")) == 3
    assert storage.last_key("metar", "OPLA") == "2025-12-18T23:00:00Z"


def test_incremental_fetches_from_last_report_minus_overlap(data_dir, monkeypatch):
    storage.append_dedup("metar", "OPLA", metar.parse_iem_csv(IEM_SAMPLE, "OPLA"))
    seen = {}

    def fake_get(url, params=None, as_json=True, **kw):
        seen.update(dict(params))
        return IEM_SAMPLE

    monkeypatch.setattr(http, "get", fake_get)
    metar.incremental("OPLA", now=pd.Timestamp("2025-12-19T06:00Z"))
    assert seen["sts"] == "2025-12-16T23:00Z"            # last report 23:00 minus 48 h


def test_openmeteo_retries_without_visibility(monkeypatch):
    calls = []

    def fake_get(url, params=None, **kw):
        calls.append(params["hourly"])
        if "visibility" in params["hourly"]:
            raise http.BadRequest("unknown variable visibility")
        return {"hourly": {"time": ["2025-12-18T22:00"], "temperature_2m": [8.1]}}

    monkeypatch.setattr(http, "get", fake_get)
    df = openmeteo.fetch_hourly("u", 31.5, 74.4, ["temperature_2m", "visibility"], "2025-12-18", "2025-12-18")
    assert len(calls) == 2 and "visibility" not in calls[1]
    assert df["time_local"].iloc[0] == "2025-12-18T22:00"


def test_failure_is_recorded_and_run_continues(data_dir, monkeypatch):
    def boom(*a, **k):
        raise http.SourceError("HTTP 503")

    monkeypatch.setattr(http, "get", boom)
    summary = ingest.run("incremental", sources=("metar",), stations=["OPLA", "OPST"])
    assert summary["failed"] == 2 and summary["ok"] == 0
    st = state.staleness()
    assert set(st["station"]) == {"OPLA", "OPST"} and st["stale"].all()
    assert "503" in st["last_error"].iloc[0]


def test_live_forecast_is_stored_with_issue_time(data_dir, monkeypatch):
    times = [f"2025-12-18T{h:02d}:00" for h in range(24)]
    monkeypatch.setattr(http, "get", lambda *a, **k: {"hourly": {"time": times, "temperature_2m": [9.0] * 24}})
    openmeteo.live_forecast("OPLA", 31.5, 74.4, now=pd.Timestamp("2025-12-18T14:30", tz="Asia/Karachi"))
    f = data_dir / "raw" / "forecast_live" / "OPLA" / "issued_20251218T1430.csv"
    assert f.exists() and pd.read_csv(f)["issued_at"].iloc[0] == "2025-12-18T14:30"
