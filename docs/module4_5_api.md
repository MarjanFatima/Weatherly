# Modules 4 and 5 — Motorway advice and the Clear Rasta API

Module 4 turns airport forecasts into advice for each motorway section. Module 5 serves it over an API that the dashboard, alerts and the feedback loop all use.

```bash
uvicorn backend.main:app --reload --port 8010    # then open http://127.0.0.1:8010 to try every endpoint
```

## How advice is made (Module 4)

1. **Fog chance per airport.** The champion model gives a calibrated probability for tonight and tomorrow night.
2. **Fog chance per motorway section.** Each section takes the **highest** chance among its airports, because fog anywhere on it closes it. Sections are listed in `data/registry/corridors.yaml`:

   | Section | Airports | Confidence | Alternative road |
   |---|---|---|---|
   | M-2 Lahore–Kot Momin | Lahore | medium | N-5 GT Road through Gujranwala |
   | M-2 Kot Momin–Islamabad | Islamabad | low | N-5 GT Road through Jhelum |
   | M-3 Lahore–Faisalabad | Lahore, Faisalabad | medium | Lahore–Jaranwala–Faisalabad road |
   | M-4 Faisalabad–Multan | Faisalabad, Multan | medium | Faisalabad–Toba Tek Singh–Multan road |
   | M-5 Multan–Sukkur | Multan | low | N-5 through Bahawalpur |
   | M-11 Lahore–Sialkot | Lahore, Sialkot | high | Lahore–Gujranwala–Sialkot road |

   **Confidence** says how well airports cover the section. "Low" sections get an extra line telling dispatchers to check motorway police (130). Alternative roads usually stay open in fog, but are slower. **Confirm them with the team before the demo.**
3. **Advice with the PKR cost rule** (the one tested in the evaluation report): **HOLD or reroute** when *chance of fog × PKR 59,500 > PKR 17,000* (above 29%), otherwise **SEND**.
4. **Messages and reasons.** Ready-made lines, plus the top 3 reasons. For logistic regression these are exact: each input's weight × its value. Example (15 Jan 2026, a real fog night):

   > 🔴 M-2 Lahore–Kot Momin, tonight: HOLD or reroute via N-5 GT Road through Gujranwala
   > Holding saves about PKR 28,900 per truck on average.
   > High fog risk: about 8 nights in 10 like this one get dense fog, and if the motorway closes, a stuck truck costs about PKR 59,500. Holding costs about PKR 17,000.
   > Why: moist afternoon air, very humid night forecast, heavy smog forecast.

   Templates are in `ml/advice/messages.py`. **To add Urdu,** add a second template set with the same keys and have a native speaker review it. `?language=ur` then works with no other changes.

## The API (Module 5)

| Endpoint | What it returns |
|---|---|
| `GET /health` | Status, the loaded model versions (from the MLflow registry or local files), PKR costs, languages |
| `GET /forecast/stations?date=&horizon=` | Fog chance per airport |
| `GET /forecast/corridors?date=&language=en` | Advice for every section, tonight and tomorrow night: probability, advice, PKR figures, reasons, messages |
| `GET /route-advice?corridor=M2-LHR&night=tonight` | The same for one section and night |
| `GET /scorecard?start=&end=` | Replay of tonight's advice over past nights, per section, in PKR (default: the test winter) |
| `GET /metrics` | Prometheus metrics: requests, latency, advice given, latest fog chance per section, loaded model version |
| `POST /admin/reload-model` | Reload the champion after a promotion or rollback, without restarting |

`date` is the issue day (3pm Pakistan time); the default is today. Every response says where its inputs came from (`data_source`):

| `data_source` | Where the inputs came from |
|---|---|
| `live` | Today's downloaded forecast (`python -m pipelines.ingest incremental`, then `python -m pipelines.validate`) |
| `archive` | Past days in the nightly datasets. Lets anyone replay any date since 2022 |
| `missing` | No data for that day. Every section gets a "NO FORECAST" message instead of an error |

**Model source.** By default the API loads the `champion` versions from MLflow (`mlflow.db`, or `MLFLOW_TRACKING_URI` when the shared server exists). If MLflow isn't available, it falls back to `models/fog_h*.joblib`. Force a source with `RASTACLEAR_MODEL_SOURCE=mlflow` or `local`.

**Try it:**
```bash
curl "http://127.0.0.1:8010/route-advice?corridor=M2-LHR&date=2026-01-15"
curl "http://127.0.0.1:8010/scorecard"
```

## For the next modules

- **Dashboard (Module 6):** read `/forecast/corridors` and show `message` lines, coloured by `advice`. Read `/scorecard` for the savings page. The `confidence`, `reasons` and `airports` fields are there for detail views.
- **Monitoring:** Prometheus scrapes `/metrics`. Grafana can chart requests, latency, advice counts and the loaded model version.
- **Feedback loop:** after a retrained model passes the gate and gets the `champion` alias, call `POST /admin/reload-model`. The same works for rollback.
- **Still to do:** a Dockerfile for the API, done with the deployment work.
