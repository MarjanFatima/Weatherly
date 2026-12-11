"""ML, data and MLOps numbers for Prometheus, read fresh on every scrape of /metrics.

The API already counts requests, response times and advice given. This collector adds what the rest of the
system knows, so one Grafana dashboard (and Prometheus alerts) can show everything:

  data       hours since the newest airport report per airport; ingest job errors
  forecast   when the last 3pm forecast and morning check ran
  model      live skill vs climatology, Brier, CSI, scored nights (per horizon); model age; retrain flag
  business   PKR saved over the monitoring window
  drift      PSI per input vs the same months of the training years
  MLOps      promotions, rejections and rollbacks so far
Sources: data/validated/metar_hourly.csv, data/state/ingest_state.json, data/feedback/*.
Every value is optional: a missing file just means that metric is absent, never an API error.
"""
from __future__ import annotations

import json
import logging

import pandas as pd
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily

from ml.config import paths

log = logging.getLogger("smogready.metrics")
_cache: dict = {}


def _newest_reports() -> dict:
    """Newest hourly airport observation per station (cached until the file changes)."""
    f = paths().validated / "metar_hourly.csv"
    if not f.exists():
        return {}
    mtime = f.stat().st_mtime
    if _cache.get("metar_mtime") != mtime:
        d = pd.read_csv(f, usecols=["station", "timestamp_local"])
        newest = pd.to_datetime(d.groupby("station")["timestamp_local"].max(), utc=True)
        _cache.update(metar_mtime=mtime, newest=newest.to_dict())
    return _cache["newest"]


def _feedback_dir():
    from ml.feedback.loop import feedback_dir
    return feedback_dir()


def _last_time(csv_name: str, column: str):
    f = _feedback_dir() / csv_name
    if not f.exists() or not f.stat().st_size:
        return None
    s = pd.read_csv(f, usecols=[column])[column].dropna()
    return pd.to_datetime(s, utc=True, format="mixed").max() if len(s) else None


class RastaClearCollector:
    def collect(self):
        try:
            yield from self._data()
            yield from self._jobs()
            yield from self._monitoring()
            yield from self._promotions()
        except Exception as e:                       # monitoring must never break the API
            log.warning("ML metrics collection failed: %s", e)

    def _data(self):
        now = pd.Timestamp.now(tz="UTC")
        age = GaugeMetricFamily("smogready_data_age_hours", "Hours since the newest validated airport report",
                                labels=["station"])
        for st, ts in _newest_reports().items():
            age.add_metric([st], (now - ts).total_seconds() / 3600)
        yield age
        errors = GaugeMetricFamily("smogready_ingest_error", "1 if the last download for this source/station failed",
                                   labels=["source", "station"])
        f = paths().state_file
        if f.exists():
            for source, stations in json.loads(f.read_text(encoding="utf-8")).items():
                for st, e in stations.items():
                    errors.add_metric([source, st], 1.0 if e.get("last_error") else 0.0)
        yield errors

    def _jobs(self):
        g = GaugeMetricFamily("smogready_last_run_timestamp_seconds", "When a daily job last completed (Unix time)",
                              labels=["task"])
        for task, csv_name, col in (("forecast", "predictions.csv", "recorded_at"),
                                   ("morning_check", "scored.csv", "scored_on")):
            t = _last_time(csv_name, col)
            if t is not None:
                g.add_metric([task], t.timestamp())
        yield g

    def _monitoring(self):
        f = _feedback_dir() / "live_monitoring.json"
        if not f.exists():
            return
        m = json.loads(f.read_text(encoding="utf-8"))
        per_h = {k: GaugeMetricFamily(name, d, labels=["horizon"]) for k, name, d in (
            ("skill", "smogready_live_skill",
             "Live skill vs climatology over the monitoring window (above 0 beats the usual fog rate)"),
            ("brier", "smogready_live_brier", "Live Brier score over the monitoring window (lower is better)"),
            ("csi", "smogready_live_csi", "Live CSI of hold advice over the monitoring window"),
            ("scored_nights", "smogready_live_scored_nights", "Airport-nights scored in the monitoring window"),
            ("baseline_brier", "smogready_live_baseline_brier", "Brier score on the frozen test winter (reference)"))}
        src = {"skill": "skill_vs_climatology", "brier": "brier", "csi": "csi", "scored_nights": "scored",
               "baseline_brier": "baseline_brier"}
        for h, p in (m.get("performance") or {}).items():
            label = "tonight" if str(h) == "1" else "tomorrow"
            for k, fam in per_h.items():
                v = p.get(src[k])
                if v is not None:
                    fam.add_metric([label], float(v))
        yield from per_h.values()

        yield GaugeMetricFamily("smogready_retrain_recommended", "1 if the last morning check asked for a retrain",
                                value=1.0 if m.get("retrain") else 0.0)
        yield GaugeMetricFamily("smogready_drift_warning", "1 if inputs differ from the same months of training",
                                value=1.0 if m.get("warnings") else 0.0)
        if m.get("model_age_days") is not None:
            yield GaugeMetricFamily("smogready_model_age_days", "Days since the champion's training data ends",
                                    value=float(m["model_age_days"]))
        drift = GaugeMetricFamily("smogready_drift_psi", "Input drift (PSI) vs the same months of training",
                                  labels=["feature"])
        for feat, v in (m.get("drift_psi") or {}).items():
            if v is not None:
                drift.add_metric([feat], float(v))
        yield drift
        sc = m.get("scorecard") or {}
        biz = GaugeMetricFamily("smogready_scorecard_pkr", "PKR over the monitoring window", labels=["kind"])
        for kind, key in (("saved", "saved_pkr"), ("cost_smogready", "cost_smogready_pkr"),
                          ("cost_always_send", "cost_always_send_pkr")):
            if sc.get(key) is not None:
                biz.add_metric([kind], float(sc[key]))
        yield biz
        counts = GaugeMetricFamily("smogready_scorecard_count", "Motorway-nights over the monitoring window",
                                   labels=["kind"])
        for kind in ("holds", "unnecessary_holds", "times_stuck", "fog_corridor_nights"):
            if sc.get(kind) is not None:
                counts.add_metric([kind], float(sc[kind]))
        yield counts

    def _promotions(self):
        c = CounterMetricFamily("smogready_model_decisions", "Retraining decisions so far", labels=["action"])
        f = _feedback_dir() / "promotions.csv"
        if f.exists() and f.stat().st_size:
            for action, n in pd.read_csv(f, usecols=["action"])["action"].value_counts().items():
                c.add_metric([str(action)], float(n))
        yield c
