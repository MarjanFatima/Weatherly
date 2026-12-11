# The MLOps feedback loop

Every day, Clear Rasta checks its own forecasts against what really happened and decides whether its model still deserves to be the champion. Prefect runs it on a schedule. Every step can also be run by hand.

```
15:05  FORECAST   build today's inputs → champion forecasts each airport → advice per motorway → logged
          ⋮       (the night happens)
10:30  SCORE      last night's airport reports are in → each forecast is matched with what happened
       MONITOR    live skill, PKR scorecard, input drift, model age → report + decision
       RETRAIN    only when needed: new challenger → gate on recent nights → promote or reject
       RELOAD     a promoted (or rolled-back) champion is picked up by the API without a restart
```

## Commands

```bash
python -m pipelines.feedback forecast                  # 3pm step (default date: today, Pakistan time)
python -m pipelines.feedback morning                   # 10:30 step: score, monitor, retrain if needed
python -m pipelines.feedback morning --no-retrain      # monitor only
python -m pipelines.feedback monitor                   # just the report
python -m pipelines.feedback retrain                   # force a retrain (still goes through the gate)
python -m pipelines.feedback rollback --horizon 1      # put the previous champion back
python -m pipelines.feedback replay --start 2025-11-01 --end 2026-02-28   # the demo (see below)
python -m pipelines.flows serve                        # all four Prefect schedules
```

The latest report is at `data/feedback/live_monitoring.md`, and the API serves it at **`GET /monitoring`** for the dashboard. All logs are CSV files in `data/feedback/`:

| Log | What it holds |
|---|---|
| `predictions.csv` | Every forecast: day, airport, horizon, fog chance, model version |
| `inputs.csv` | The 21 inputs behind each forecast (for drift checks) |
| `advice.csv` | Every piece of motorway advice given |
| `scored.csv` | Forecasts matched with what happened |
| `monitoring.csv` | One row per day: skill, scorecard, drift, decision |
| `promotions.csv` | Every promotion, rejection and rollback, with the reason |

## When does it retrain?

All the settings are in `params.yaml` under `monitoring`.

| Trigger | Rule | Why |
|---|---|---|
| **Skill drops** | Live skill vs climatology over the last 30 days falls below **+0.10** (with at least 60 scored airport-nights and 3 fog nights) | The model is no better than "the usual fog rate". Raw Brier isn't used: it rises in foggy months even when the model is fine |
| **Schedule** | The champion's training data ends more than **60 days** ago, in the fog season | Keeps learning from each new winter |

**Drift is a warning, not a trigger.** Each morning the last 30 days of inputs (humidity, dew point, smog, wind) are compared with **the same months in the training years**, using PSI. Above 0.25 counts as a real shift. If 2 or more inputs have shifted, the report says so, for a person to check the data sources.

We made drift a warning because the replay showed the forecast wind and smog inputs differ from earlier years all winter (PSI 0.4–2). The likely cause is the weather and smog services updating their models, yet the model's skill stayed healthy throughout. Retraining on every shift would have meant retraining every day for no gain.

## The gate for retrained models

- **The challenger** is the same model type as the champion, retuned by cross-validation and trained on every labelled fog-season night except the **last 30 days**.
- **Those 30 held-out days** decide whether it replaces the champion. It is promoted only if:
  - its Brier score is no more than 2% worse than the champion's (allowing for noise),
  - it is well calibrated, and
  - its skill vs climatology is at least +0.10.
- **Otherwise it is rejected,** with the reason logged. A retrain isn't attempted again within 14 days.

**Where models go:**
- **MLflow (default):** a new registered version, with the `champion` alias moved to it.
- **Local files (fallback):** `models/fog_h*.joblib`, with earlier versions kept in `models/history/`.

**Rollback** moves the alias (or the file) back. If `RASTACLEAR_API_URL` is set, for example `http://127.0.0.1:8010`, the API is told to reload straight away.

## The demo: replaying last winter

`replay` runs the whole loop day by day over past dates: forecast, score, monitor, retrain. It works in a sandbox (`data/feedback_replay/`, with copies of the models), so the real champion and the live logs are never touched. It takes about a minute.

Result for 1 Nov 2025 – 28 Feb 2026, starting from the data-v1 champion:

| Date | What happened |
|---|---|
| 31 Dec | **Scheduled retrain** (training data 61 days old). Tonight's challenger **rejected** (holdout Brier 0.0993 vs champion 0.0967); tomorrow's promoted |
| 14 Jan | Scheduled retrain, since tonight's model was still old. Both promoted |
| 14 Feb | Scheduled retrain. Both promoted (holdout Brier 0.066 vs 0.072 and 0.084 vs 0.094) |
| All winter | Skill vs climatology stayed between +0.24 and +0.60, so no emergency retrains. Drift **warnings** flagged the changed forecast inputs |
| Last 30 days | 186 motorway-nights, 16 with dense fog: **PKR 314,500 saved** vs always sending |

## Notes

- **On the live system, the first morning run will ask for a scheduled retrain,** because the current champion's training data ends in October 2025. That's expected. It trains a challenger on everything up to a month ago and promotes it only if it passes the gate.
- **Back up the logs in `data/feedback/`** once deployed (S3). They're the system's memory of what it advised.
- **Prometheus/Grafana** can chart `monitoring.csv`. That's part of the monitoring module.
