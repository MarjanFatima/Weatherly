"""Validation entry point: raw data -> checked, flagged, contract-shaped validated data + report.

  python -m pipelines.validate                 # live mode: coverage checked up to now, staleness checked
  python -m pipelines.validate --as-of latest  # snapshot mode: coverage checked up to the newest data
  python -m pipelines.validate --hourly-rule first   # one report per hour (equal frequency everywhere)

Outputs (data/validated/):
  metar_hourly.csv     the agreed hourly record (station, timestamp_local, visibility_m, temp_c,
                       dewpoint_c, rh, wind_kt, n_reports, wx_codes, quality_flag)
  forecast_hourly.csv  archived forecasts + CAMS per airport and hour
  night_coverage.csv   per airport-night: hours reported, lowest visibility, whether it can be labelled
Report: reports/validation_<time>.{json,md} and reports/validation_latest.{json,md}
Exit code 1 when a critical check fails, so CI and the scheduler stop downstream steps.
"""
from __future__ import annotations

import argparse
import logging
import sys

import pandas as pd
import pandera.pandas as pa

from ml.config import HOURLY_RULE, TZ, load_stations, paths
from ml.ingestion import state, storage
from ml.validation import report, rules, schemas
from ml.validation.rules import RuleResult

log = logging.getLogger("validate")


def _seasons(first_year: int, last_year: int) -> dict:
    return {f"{y}-{str(y + 1)[2:]}": (f"{y}-11-01", f"{y + 1}-02-28") for y in range(first_year, last_year + 1)}


def _schema_errors(schema, df, scope) -> list[RuleResult]:
    try:
        schema.validate(df, lazy=True)
        return [RuleResult(f"schema_{schema.name}", scope, "critical", "pass", 0, "structure as agreed")]
    except pa.errors.SchemaErrors as e:
        fc = e.failure_cases
        checks = ", ".join(sorted(fc["check"].astype(str).unique())[:5])
        return [RuleResult(f"schema_{schema.name}", scope, "critical", "fail", len(fc), f"failed: {checks}")]


def run(as_of: str = "now", hourly_rule: str = HOURLY_RULE) -> dict:
    p = paths()
    reg = load_stations()
    codes = reg["station"].tolist()
    results: list[RuleResult] = []
    hourly_all, cov_all, fc_all = [], [], []
    now_local = pd.Timestamp.now(tz=TZ).tz_localize(None)

    for st in codes:
        raw = storage.read_raw("metar", st)
        if raw.empty:
            results.append(RuleResult("metar_present", st, "critical", "fail", 1, "no raw airport reports"))
            continue
        structure = _schema_errors(schemas.raw_metar(codes), raw, st)
        results += structure
        if structure[0].status == "fail":
            continue
        hourly, res, cleaned = rules.clean_metar(raw, st, hourly_rule)
        results += res
        years = cleaned["utc_ts"].dt.year
        results += rules.reporting_interval(cleaned, st, _seasons(int(years.min()), int(years.max())))
        cov, res = rules.night_coverage(hourly, st)
        results += res
        ref = hourly["time_naive"].max() if as_of == "latest" else now_local
        results += rules.recent_coverage(hourly, st, ref)
        hourly_all.append(hourly)
        cov_all.append(cov)

        fc, res = rules.clean_forecast(storage.read_raw("forecast_history", st), storage.read_raw("cams", st), st)
        results += res
        if len(fc):
            fc_all.append(fc)
        issues = sorted((p.raw / "forecast_live" / st).glob("issued_*.csv"))
        if issues:
            results += rules.check_live_issue(pd.read_csv(issues[-1]), st, now_local)

    if as_of != "latest":
        stale = state.staleness()
        for row in stale.itertuples():
            if row.station in codes:
                hrs = "never" if row.hours_since_success is None else f"{row.hours_since_success:.1f} h ago"
                results.append(RuleResult(f"fresh_{row.source}", row.station, "warning",
                                          "warn" if row.stale else "pass", int(row.stale),
                                          f"last success {hrs}" + (f"; last error: {row.last_error}" if row.last_error else "")))

    outputs = {}
    p.validated.mkdir(parents=True, exist_ok=True)
    if hourly_all:
        hourly = pd.concat(hourly_all, ignore_index=True)[rules.HOURLY_COLUMNS]
        hres = _schema_errors(schemas.hourly_contract(codes), hourly, "all")
        results += hres
        if hres[0].status == "pass":
            hourly.to_csv(p.validated / "metar_hourly.csv", index=False)
            outputs["metar_hourly.csv"] = f"{len(hourly):,} rows"
        cov = pd.concat(cov_all, ignore_index=True)
        cov.to_csv(p.validated / "night_coverage.csv", index=False)
        outputs["night_coverage.csv"] = f"{len(cov):,} airport-nights, {int(cov['labelable'].sum()):,} labelable"
    if fc_all:
        fc = pd.concat(fc_all, ignore_index=True)
        fres = _schema_errors(schemas.forecast_contract(codes), fc, "all")
        results += fres
        if fres[0].status == "pass":
            fc.to_csv(p.validated / "forecast_hourly.csv", index=False)
            outputs["forecast_hourly.csv"] = f"{len(fc):,} rows"

    meta = {"data_fingerprint": storage.data_fingerprint(), "stations": codes, "as_of": as_of,
            "hourly_rule": hourly_rule, "outputs": outputs}
    return report.write(results, p.reports, meta)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--as-of", choices=["now", "latest"], default="now")
    ap.add_argument("--hourly-rule", choices=["min", "first"], default=HOURLY_RULE)
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    payload = run(a.as_of, a.hourly_rule)
    c = payload["counts"]
    print(f"validation {payload['status'].upper()}: {c['pass']} pass, {c['warn']} warn, {c['fail']} fail")
    for k, v in payload["outputs"].items():
        print(f"  {k}: {v}")
    print(f"report: {paths().reports / 'validation_latest.md'}")
    return 1 if payload["status"] == "fail" else 0


if __name__ == "__main__":
    sys.exit(main())
