"""The MLOps feedback loop, from the command line (Prefect runs the same steps on a schedule).

  python -m pipelines.feedback forecast [--date D]      3pm: forecast with the champion, log forecasts + advice
  python -m pipelines.feedback morning  [--date D]      morning: score last night, monitor, retrain if needed
  python -m pipelines.feedback monitor  [--date D]      just the monitoring report
  python -m pipelines.feedback retrain  [--date D]      force a retrain + gate (+ promotion if it passes)
  python -m pipelines.feedback rollback --horizon 1     put the previous champion back
  python -m pipelines.feedback replay --start 2025-11-01 --end 2026-02-28
        run the whole loop day by day over past days, in a sandbox (data/feedback_replay, local model copies):
        shows forecasts being scored, drift and retraining decisions, without touching the real champion

Logs: data/feedback/ (predictions, inputs, advice, scored, monitoring, promotions; live_monitoring.md).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys

import pandas as pd

from backend.service import ForecastService, today_karachi
from ml.config import ROOT, paths
from ml.feedback import loop
from ml.feedback.retrain import retrain, rollback


def _day(s):
    return pd.Timestamp(s).date() if s else today_karachi()


def morning(service, day, allow_retrain=True) -> dict:
    s = loop.score(day)
    m = loop.monitor(service, day)
    out = {"scored": s, "decision": "retrain" if m["retrain"] else "keep", "reasons": m["reasons"]}
    if m["retrain"] and allow_retrain:
        promos = loop.read_log("promotions")
        cooldown = int(loop.monitoring_params().get("retrain_cooldown_days", 14))
        recent = promos[pd.to_datetime(promos["at"], utc=True).dt.tz_convert(None) >=
                        pd.Timestamp(day) - pd.Timedelta(days=cooldown)] if len(promos) else promos
        if len(recent) and not getattr(service, "_replay", False):
            out["retrain"] = f"skipped: last retrain attempt within {cooldown} days"
        else:
            out["retrain"] = retrain(service, day, use_mlflow=False if getattr(service, "_replay", False) else None)
    return out


def replay(start, end, allow_retrain=True, models_src=None) -> dict:
    """Day-by-day simulation of the loop over past days, isolated from the live logs and the real champion."""
    loop.use_folder("feedback_replay")
    box = paths().data / "feedback_replay"
    if box.exists():
        shutil.rmtree(box)
    (box / "models").mkdir(parents=True)
    for h in (1, 2):
        shutil.copy((models_src or ROOT / "models") / f"fog_h{h}.joblib", box / "models" / f"fog_h{h}.joblib")
    service = ForecastService(models_dir=box / "models", source="local")
    service._replay = True
    last_retrain = None
    cooldown = int(loop.monitoring_params().get("retrain_cooldown_days", 14))
    events = []
    for day in pd.date_range(start, end, freq="D"):
        loop.record_forecast(service, day.date())
        loop.score(day.date())
        m = loop.monitor(service, day.date())
        if m["retrain"] and allow_retrain and (last_retrain is None or (day - last_retrain).days >= cooldown):
            res = retrain(service, day, use_mlflow=False)
            last_retrain = day
            events.append({"day": str(day.date()), "reasons": m["reasons"],
                           "results": [{k: r.get(k) for k in ("horizon", "action", "reason", "brier_challenger",
                                                               "brier_champion")} for r in res]})
    final = loop.monitor(service, pd.Timestamp(end).date())
    loop.use_folder("feedback")
    return {"days": len(pd.date_range(start, end)), "retrain_events": events, "final": final,
            "logs": str(box)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["forecast", "morning", "monitor", "retrain", "rollback", "replay"])
    ap.add_argument("--date", help="issue day / as-of day (default: today, Pakistan time)")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--horizon", type=int, choices=[1, 2])
    ap.add_argument("--no-retrain", action="store_true", help="monitor only; never retrain automatically")
    a = ap.parse_args(argv)

    if a.command == "replay":
        if not (a.start and a.end):
            ap.error("replay needs --start and --end")
        r = replay(a.start, a.end, allow_retrain=not a.no_retrain)
        f = r["final"]
        print(f"replayed {r['days']} days; logs in {r['logs']}")
        for h, p in f["performance"].items():
            print(f"  h{h}: {p['scored']} scored airport-nights, Brier {p['brier']:.3f} (test winter {p['baseline_brier']:.3f})"
                  if p["brier"] is not None else f"  h{h}: nothing scored")
        if f["scorecard"]:
            print(f"  last {f['window_days']} days: PKR {f['scorecard']['saved_pkr']:,.0f} saved vs always sending")
        for e in r["retrain_events"]:
            print(f"  {e['day']}: retrain because {'; '.join(e['reasons'])}")
            for x in e["results"]:
                print(f"      h{x['horizon']}: {x['action']}" + (f" ({x['reason']})" if x.get("reason") else "")
                      + (f", holdout Brier {x['brier_challenger']} vs {x['brier_champion']}" if x.get("brier_challenger") else ""))
        if not r["retrain_events"]:
            print("  no retraining was needed")
        return 0

    if a.command == "rollback":
        if not a.horizon:
            ap.error("rollback needs --horizon 1 or 2")
        print(f"horizon {a.horizon}: champion is now {rollback(a.horizon)}")
        return 0

    service = ForecastService()
    day = _day(a.date)
    if a.command == "forecast":
        print(json.dumps(loop.record_forecast(service, day)))
    elif a.command == "morning":
        print(json.dumps(morning(service, day, allow_retrain=not a.no_retrain), indent=2, default=str))
    elif a.command == "monitor":
        m = loop.monitor(service, day)
        print(f"decision: {'retrain' if m['retrain'] else 'keep'}; report: data/feedback/live_monitoring.md")
        for r in m["reasons"]:
            print(f"  - {r}")
    elif a.command == "retrain":
        for r in retrain(service, day):
            print(json.dumps(r, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
