# Rasta Clear — Technical Architecture & 10-Day Implementation Plan

*Version of 27 Nov 2026. The live, editable copy is the team's Claude doc.*

## Final recommended scope

Rasta Clear forecasts the chance that dense fog (visibility under 200 m) closes each Punjab motorway section tonight and tomorrow night, and tells logistics dispatchers whether to send, hold or reroute trucks. Team: 5 members. Duration: 10 days. Deployment: AWS cloud.

Closures happen every winter. This month dense fog has again closed sections of the M-2 (Lahore to Kot Momin), M-3, M-4 and M-11, and in January 2026 the M-11 was shut to heavy vehicles. Since June 2026, heavy vehicles may enter Lahore only between 11pm and 6:30am, which pushes trucks onto the motorways at exactly the hours fog forms. Fog advisories and live motorway police updates exist, but they are province-wide or arrive once a road is already closed; none gives a dispatcher a route-specific probability at 3pm.

The visibility feasibility test has already confirmed the core assumptions:

- Five Punjab airports (Lahore, Islamabad, Faisalabad, Multan, Sialkot) report visibility through at least 98% of night hours.
- There were 107 dense-fog station-nights in 2025-26, and about 300 more in the three earlier seasons.
- All three motorway closures checked from news reports (20 Dec 2025, 31 Dec 2025, 6 Jan 2026) coincide with visibility under 200 m at a nearby airport.
- A first LightGBM model beat every baseline on alert quality (CSI 0.53 vs. 0.45 tonight; 0.51 vs. 0.39 tomorrow night, an upper bound). It caught 83–87% of dense-fog nights; the free weather model's visibility forecast caught 48%.

The architecture has four principal capabilities:

1. **Reliable data pipeline:** hourly airport weather reports (METAR) and weather forecasts, validated and versioned.
2. **Local ML fog forecasting:** the probability of dense fog at each airport, tonight and tomorrow night.
3. **Corridor risk and route advice:** airport forecasts mapped onto motorway sections, with send, hold or reroute advice per route and departure time.
4. **MLOps with a real feedback loop:** each morning's visibility reports score last night's forecast, so accuracy, drift, retraining and promotion all run on real outcomes.

## 1. Finalized technical architecture

Rasta Clear has five layers: public weather data feeds a validated pipeline, the ML layer turns it into fog probabilities and corridor risk, the application serves dispatchers, and the MLOps layer scores, versions and retrains the models.

```text
 DATA SOURCES     Airport reports (METAR) · Open-Meteo weather + CAMS forecasts · NASA FIRMS (optional)
       │
       ▼
 DATA PIPELINE    Ingest (Prefect, hourly) ──► Validate and correct (Pandera) ──► Versioned store (DVC, PostgreSQL)
       │
       ▼
 ML LAYER         Feature builder ──► Forecasting models ──► Corridor risk            ◄──┐
       │          (issue-time correct)  (baselines, LightGBM)  (probability, route advice) │
       ▼                                                                                   │ daily scoring:
 APPLICATION      FastAPI service ──► Streamlit dashboard ──► Dispatcher alerts (demo)     │ drift, retrain,
       │          (serves the champion model)                                              │ promotion gate
       ▼                                                                                   │
 MLOPS            MLflow (experiments, registry) · GitHub Actions (tests, gate, deploy) · Monitoring (Grafana, Evidently) ──┘
```

Data flows top to bottom; the feedback loop runs from monitoring back into the ML layer. Airport reports are ingested hourly, forecasts for tonight and tomorrow night are issued at 3pm, and last night's forecasts are scored at 10am once the night's visibility reports are in.

## 2. Final technology stack

Freeze these technologies on Day 1 to avoid integration problems later.

| Component | Technology |
| --- | --- |
| Programming language | Python 3.12 |
| Visibility and airport weather | METAR reports from the Iowa Environmental Mesonet archive (Lahore, Islamabad, Faisalabad, Multan, Sialkot) |
| Weather forecasts | Open-Meteo: forecast and historical-forecast APIs |
| Smog input | CAMS PM2.5 via the Open-Meteo air quality API |
| Fire input (optional) | NASA FIRMS area API |
| Scheduling | Prefect |
| Data validation | Pandera |
| Data and feature storage | Parquet/CSV files + PostgreSQL |
| Data versioning | DVC with an S3 remote |
| Models | LightGBM classifier; persistence, climatology and weather-model baselines |
| Probabilities | Isotonic calibration (scikit-learn) |
| Explanations | LightGBM feature contributions |
| Experiment tracking | MLflow |
| Model registry | MLflow Model Registry (champion and challenger aliases) |
| Backend | FastAPI |
| Frontend | Streamlit |
| Containerization | Docker + Docker Compose |
| CI/CD | GitHub Actions |
| Service monitoring | Prometheus + Grafana |
| ML monitoring | Evidently + custom daily scoring job |
| Cloud | AWS EC2 + S3 |
| Testing | pytest |

**Important design choice:** forecast one number per airport per night — the probability that visibility falls below 200 m between 8pm and 9am — rather than hour-by-hour visibility. It matches how dispatchers decide (send tonight or not), and it is what the feasibility test validated.

**Second design choice:** forecast at airports, then map onto motorway sections with simple, transparent rules. There are no visibility sensors along the motorways, so sections far from an airport carry a lower confidence label instead of a made-up precision.

## 3. Implementation scope: What exactly are we building?

We are building a working fog-risk service with a dispatcher dashboard, not a commercial product. The application divides into six functional modules.

### Module 1 — Data ingestion and validation ✅ built (see `docs/module1_data_pipeline.md`)

**Must implement**

- Freeze the history downloaded by the feasibility script (October 2022 to now) as snapshot v1, versioned with DVC.
- Hourly ingestion of new METAR reports for the five airports; daily download of Open-Meteo night forecasts and CAMS PM2.5.
- A station registry with each airport's location and the motorway sections it represents. Try adding Sargodha (`OPSR`) for the middle of the M-2.
- Validation rules: missing night hours, impossible jumps in visibility, temperature below dew point, duplicate reports, and coarse rounding of visibility values.
- Fallback: if a source fails, keep the last good data and mark it stale.

Each hourly record contains:

```json
{
  "station": "OPLA",
  "timestamp_local": "2026-12-18T05:00:00+05:00",
  "visibility_m": 150,
  "temp_c": 7.0,
  "dewpoint_c": 6.5,
  "rh": 96,
  "wind_kt": 2,
  "n_reports": 2,
  "wx_codes": "FG",
  "quality_flag": "ok"
}
```

**Deliverable:** a scheduled, versioned and validated data pipeline.

### Module 2 — Night dataset and feature builder ✅ built (see `docs/module2_features.md`)

**Must implement**

- One row per airport per night (8pm to 9am). Target: 1 if visibility fell to 200 m or less at any point that night. "No fog" nights missing 2+ of the peak fog hours (2am–6am) are marked uncertain and left out of training.
- One feature function shared by training and serving, issued at 3pm for tonight (horizon 1) and tomorrow night (horizon 2):
  - Recent nights: last night's lowest visibility, fog nights in the last 3 nights, lowest visibility in the last 7 nights
  - Conditions at 3pm (the 2pm hourly observation, the latest complete hour): temperature, dew-point depression, humidity, wind, visibility
  - Weather **forecasts** for the night: temperature, humidity, dew-point depression, wind, cloud cover, forecast visibility
  - Smog: CAMS PM2.5 for the night
  - Calendar: day of year; station
- Every feature must be available at 3pm. For back-tests, use Open-Meteo's archived forecasts, never what the weather actually did.

**Deliverable:** a reproducible night-level dataset per airport and horizon.

### Module 3 — Fog forecasting models ✅ built (see `docs/module3_models.md`)

**Core ML component.** Predict the probability of dense fog at each airport, tonight and tomorrow night.

| Experiment | Model | Role |
| --- | --- | --- |
| E1 | Persistence: how often fog follows a fog or clear night, per airport | Rule baseline |
| E2 | Climatology: usual share of fog nights for that month and airport | Seasonal baseline |
| E3 | Weather model's visibility forecast | Physics baseline |
| E4 | Logistic regression, observations + weather forecasts | ML candidate (**selected** on both horizons) |
| E5 | LightGBM, observations + weather forecasts | Main candidate |

Train one model per horizon on all airports together, with the airport as a feature. Calibration, alert thresholds and model choice use season-wise cross-validation on the training seasons; the test season is scored once. Result on data-v1: test CSI 0.59 tonight and 0.54 tomorrow night, vs 0.45 and 0.35 for persistence.

**Deliverable:** a versioned fog model that beats all three baselines.

### Module 4 — Corridor risk and route advice ✅ built (see `docs/module4_5_api.md`)

*As built:* one PKR cost rule for every customer (hold when fog chance > 29%) instead of per-customer thresholds; two options, send or hold/reroute via a named alternative road; reasons from the selected model's per-forecast contributions; messages in English with a `language` option for Urdu later.

**Main product layer.** This turns airport forecasts into decisions a dispatcher can use.

- **Calibration:** isotonic calibration on a validation season, so "60% chance" means fog on about 6 nights in 10.
- **Corridor mapping:** each motorway section takes the highest probability of the airports at its ends:
  - M-2 Lahore–Islamabad: Lahore, Sargodha if available, Islamabad
  - M-3 Lahore–Faisalabad: Lahore, Faisalabad
  - M-4 Faisalabad–Multan: Faisalabad, Multan
  - M-5 Multan southwards: Multan
  - M-11 Lahore–Sialkot: Lahore, Sialkot
- **Confidence:** "high" for sections within about 40 km of an airport, "low" for long stretches between airports.
- **Route advice:** for a route and departure time, recommend send, depart earlier, hold until morning, or reroute, using thresholds each customer sets. A cold-chain fleet can choose a low threshold (more alerts, fewer missed closures); a bulk hauler a higher one.
- **Explanation:** the top drivers of each forecast (high humidity, calm wind, fog last night, clear skies), from LightGBM's feature contributions.

**Deliverable:** per-corridor fog probability with confidence, advice and an explanation.

### Module 5 — Serving API and replay engine ✅ API built (see `docs/module4_5_api.md`); replay of any past date via `data_source: archive`; full replay with retraining comes with the feedback loop

**Must implement**

- FastAPI endpoints: `/forecast/stations`, `/forecast/corridors`, `/route-advice`, `/scorecard`, `/health`, `/metrics`.
- The API loads whichever model version holds the champion alias in MLflow.
- **Replay engine:** steps night by night through December 2025 to January 2026, running ingestion, scoring, drift checks and retraining as if live. Used for the feedback-loop demonstration, and essential because dense fog is still rare in early December.

**Deliverable:** a containerized prediction service plus a deterministic replay mode.

### Module 6 — Dispatcher dashboard and alerts

**Must implement.** The Streamlit dashboard has four screens:

1. **Corridor board:** each motorway section for tonight and tomorrow night, with probability, confidence and the main drivers.
2. **Route planner:** pick origin, destination and departure time; see the risk along the route and the recommendation.
3. **Scorecard:** last night's forecasts against what the airports reported, and rolling accuracy against the baselines.
4. **Settings:** routes, alert thresholds and contacts.

Alerts: generate the 3pm WhatsApp or SMS message for dispatchers and show it on screen. Do not send real messages.

**Deliverable:** a working interface where a dispatcher can decide tonight's departures.

## 4. MLOps implementation scope

This is the part to make most visible in the final demonstration. The correct answer arrives every morning in the airports' visibility reports, so the lifecycle runs on real outcomes rather than a simulation.

### A. Data and experiment versioning

Use Git for code and DVC (S3 remote) for data snapshots, the station registry and the corridor mapping. Track for every run:

- Data snapshot version (DVC hash)
- Station registry and corridor mapping versions
- Validation settings
- Fog threshold (200 m) and night window
- Feature list and training window
- Model hyperparameters and calibration settings
- Evaluation results

### B. Experiment tracking with MLflow

Log the five experiments (E1–E5) for each horizon.

- **E1 Persistence** and **E2 Climatology:** parameters: lookback, weeks pooled.
- **E3 Weather-model visibility:** parameters: forecast source, visibility threshold.
- **E4 LightGBM, observations only:** parameters: features, learning rate, trees, leaves.
- **E5 LightGBM with weather forecasts:** the same, plus the forecast inputs.

Metrics to record:

- Brier score (probability accuracy) per horizon
- CSI, hit rate and false alarm ratio at the chosen alert threshold
- Reliability plot (artifact) after calibration
- Results per airport
- Training time, prediction latency, model size

### C. Model registry

Register the selected pipeline (feature builder + LightGBM models + calibrators) as one versioned MLflow model. The API loads the version with the `champion` alias; a newly trained candidate gets the `challenger` alias. For each version, keep: model version and git commit; data snapshot version; configuration and dependencies; evaluation metrics; approval status and reason.

### D. CI/CD pipeline

1. Developer pushes code to GitHub.
2. GitHub Actions runs data, feature, model and API tests.
3. The evaluation workflow trains a candidate on the pinned data snapshot and compares it with the champion.
4. Metrics and artifacts are logged to MLflow.
5. The promotion gate checks the candidate against fixed rules (below).
6. An approved candidate is built into a Docker image and deployed to AWS EC2.
7. Monitoring tracks the service and forecast quality.

**Promotion gate:** a candidate is promoted only if all of these hold:

- Brier score for tonight is no worse than the champion's.
- CSI for tonight is no more than 0.02 below the champion's.
- It beats persistence and climatology on both Brier score and CSI.
- No airport's Brier score worsens by more than 10%.
- All tests pass, including the leakage test.

For the prototype, add a manual approval step in GitHub Actions before production.

### E. Monitoring ✅ built (see `docs/monitoring.md`)

*As built:* the API's `/metrics` also carries data freshness, live skill, PKR saved, drift, model age and retraining decisions (from the feedback loop), so one Grafana dashboard and 10 Prometheus alerts cover service, data, model and business. Drift uses PSI from the feedback loop instead of Evidently.

| Application monitoring | ML monitoring |
| --- | --- |
| API response time | Last night's hits, misses and false alarms per airport |
| Request count | Rolling 14-night Brier score against the validation score |
| Error rate | Calibration: forecast probability vs. how often fog happened |
| CPU and memory | Feature drift (Evidently) on humidity, temperature, wind and PM2.5 |
| Service availability | Report freshness and night coverage per airport |
| Ingestion job success | Share of reports removed by validation |

Prometheus and Grafana handle service metrics. A daily scoring job computes the ML metrics at 10am and exposes them to Prometheus, so both appear on one Grafana dashboard.

### F. Feedback loop ✅ built (see `docs/feedback_loop.md`)

*As built:* drift is measured with PSI against the same months of the training years (lighter than Evidently) and raises a **warning**; retraining is triggered by live skill vs climatology falling below +0.10 or by a 60-day schedule. Raw Brier was replaced by skill because it rises in foggy months even when the model is fine. Retrained challengers are judged on the most recent 30 days. The replay over Nov 2025 – Feb 2026 shows scheduled retrains, promotions and a rejection.

1. **Score:** at 10am, compare last night's forecasts with what the airports reported.
2. **Detect:** raise an alert if the rolling 14-night Brier score exceeds 1.25× the validation score, calibration drifts beyond a set limit, Evidently reports feature drift, or an airport stops reporting at night.
3. **Retrain:** train a challenger on the most recent data; log it to MLflow.
4. **Revalidate:** compare challenger and champion through the promotion gate.
5. **Decide:** promote and redeploy, or reject with the reason logged.

**Demonstration:** run the replay engine from December 2025 to January 2026. The shift from smog haze in November to deep winter fog in late December changes the inputs, which triggers drift; a challenger is trained and promoted, and a deliberately weakened candidate is rejected by the gate.

**Rollback:** move the `champion` alias back to the previous version in MLflow; the API reloads it without a redeploy.

### MLOps deliverables

By Day 10, demonstrate:

1. Five tracked experiments per horizon.
2. A registered, versioned fog-forecasting pipeline.
3. Automated evaluation in CI.
4. Deployment triggered by GitHub Actions.
5. A promotion gate that both approves and rejects candidates.
6. A working Grafana dashboard covering service and ML metrics.
7. The feedback loop running in replay mode.
8. A documented and demonstrated rollback.

## 5. Five-member work allocation

Each member owns one primary deliverable, with agreed interfaces between them.

| Member | Role | Responsibilities | Primary deliverables |
| --- | --- | --- | --- |
| 1 | Data pipeline owner | Snapshot and hourly METAR ingestion; Open-Meteo forecasts and CAMS; station registry; validation rules; DVC setup | Validated, versioned data pipeline; station registry |
| 2 | ML owner | Night dataset and feature builder (issue-time correct); E1–E5 experiments; back-test; calibration; feature contributions | Five tracked experiments; fog model that beats baselines; calibrated probabilities |
| 3 | MLOps owner | MLflow tracking and registry; promotion gate; GitHub Actions; daily scoring job; drift detection; retraining job; rollback | MLflow and CI/CD; feedback loop; rollback procedure |
| 4 | Backend owner | FastAPI service; model loading by alias; corridor mapping and confidence; route-advice rules; replay engine; PostgreSQL schemas; API tests | Prediction API; replay engine; corridor and route layer |
| 5 | Deployment owner | Streamlit dashboard (four screens) and alert text; Docker Compose; AWS EC2 and S3; Prometheus and Grafana | Dispatcher dashboard; cloud deployment; monitoring dashboards |

**Workload consideration:** Member 3 carries the most integration work. Member 2 should help log experiments to MLflow, Member 4 should help write the retraining job, and Member 5 should help wire the ML metrics into Grafana. Member 1 finishes the core pipeline by Day 5, then prepares replay data and interviews 2–3 fleet operators.

## 6. Ten-day execution schedule

All five members start together and integrate continuously. History already exists from the feasibility test, so modelling can start on Day 1.

| Day | Member 1 (data) | Member 2 (ML) | Member 3 (MLOps) | Member 4 (backend) | Member 5 (deployment) |
| --- | --- | --- | --- | --- | --- |
| 1 | Freeze snapshot v1 with DVC; station registry | Reproduce feasibility back-test | MLflow server; repo and CI skeleton | API design and schemas | AWS EC2 and S3 setup |
| 2 | Validation rules | Night dataset; feature builder; leakage test | Experiment logging conventions | PostgreSQL schemas | Docker Compose skeleton |
| 3 | Try Sargodha station; CAMS input | E1–E3 baselines | Model registry and aliases | Station and corridor endpoints | Dashboard skeleton |
| 4 | Hourly METAR ingestion (Prefect) | E4–E5 LightGBM | Evaluation workflow in CI | Model loading by alias | Corridor board screen |
| 5 | Daily forecast download | Calibration; alert thresholds | Promotion gate | Corridor mapping; route advice | Route planner screen |
| 6 | Data tests; pipeline hardening | Per-airport error analysis; explanations | Daily scoring job | Replay engine | Scorecard; Prometheus and Grafana |
| 7 | Integration testing | Model packaging for registry | Drift detection; retraining job | Backend integration | Cloud deployment |
| 8 | Replay data preparation | Error analysis on closure nights | Feedback loop end to end in replay | API tests; alert text | ML metrics in Grafana |
| 9 | End-to-end testing; operator interviews | Final evaluation report | Rollback test; gate rejection test | Load and failure tests | Deployment testing |
| 10 | Final validation | Model results | MLOps demonstration | Final integration | Final presentation |

### Four mandatory integration checkpoints

1. **Day 2 — Interface agreement.** Everyone agrees on the hourly record schema, the night dataset, station and corridor formats, the forecast JSON returned by the API, and MLflow naming conventions.
2. **Day 4 — First working ML pipeline.** Snapshot → night dataset → E1–E5 back-test, logged in MLflow, with LightGBM beating all baselines.
3. **Day 7 — Complete application integration.** The deployed API serves corridor forecasts and route advice, and the dashboard shows them.
4. **Day 9 — Deployment and MLOps validation.** The replay triggers drift, retraining and promotion; a weak candidate is rejected; rollback works; Grafana shows service and ML metrics.

## 7. Cloud deployment architecture

**Recommended: one AWS EC2 instance running Docker Compose.** Do not introduce Kubernetes or microservices; they cost time without improving the ML demonstration. LightGBM needs no GPU, so a mid-size instance (for example 2 vCPU and 8 GB of memory) is enough.

| Where | Services |
| --- | --- |
| AWS EC2, Docker Compose | Streamlit dashboard; FastAPI service; Prefect (ingestion, scoring and retraining jobs); PostgreSQL; MLflow server; Prometheus; Grafana |
| AWS S3 | DVC data snapshots; MLflow model artifacts |
| GitHub | Code, CI/CD workflows, manual approval step |
| External sources | Iowa Environmental Mesonet (METAR), Open-Meteo, optionally NASA FIRMS — read-only, no keys except FIRMS |

Deployment responsibilities:

- Member 5 configures EC2, Docker Compose, S3 and the monitoring stack.
- Member 3 configures GitHub Actions, the promotion gate and model promotion.
- Member 4 makes sure the API is containerized and loads the champion model correctly.
- Member 1 makes sure the ingestion jobs run inside the container and respect the archive's request limits.

Use private S3 buckets, restricted security groups, HTTPS and environment variables for credentials. Do not expose PostgreSQL, MLflow or Prefect publicly.

## 8. Repository structure

Folders that exist today are marked ✅; the rest are added as each module is built.

```text
Weatherly/
├── README.md                 ✅
├── docs/                     ✅ implementation plan, Module 1–5 guides, data versioning, feedback loop, CI/security, monitoring
├── feasibility/              ✅ prototype script and results
├── data/registry/            ✅ stations.csv, corridors.yaml
├── ml/
│   ├── ingestion/            ✅ METAR, Open-Meteo, CAMS clients
│   ├── validation/           ✅ Pandera schemas, rules, report
│   ├── features/             ✅ labels, shared feature builder, output schema
│   ├── models/               ✅ E1–E5, season-wise CV, isotonic calibration, thresholds, MLflow wrapper
│   └── evaluation/           ✅ Brier, skill score, CSI, reliability
├── pipelines/                ✅ ingest, validate, import_snapshot, flows, build_features, train, evaluate
│                                (later: evaluate, score_nightly, detect_drift, promote, replay)
├── backend/                  ✅ FastAPI: main.py, service.py, schemas.py
├── ml/advice/                ✅ corridor risk, PKR advice, messages, reasons
├── ml/feedback/              ✅ forecast log, scoring, monitoring, drift, retraining, promotion, rollback
├── frontend/                 Streamlit: app.py, pages/, components/
├── monitoring/               ✅ Prometheus config + alerts, Grafana dashboard, docker-compose
├── tests/                    ✅ ingestion, validation, features incl. leakage, models, business, API
├── .github/workflows/        ✅ tests on every push
├── dvc.yaml, params.yaml     ✅ pipeline: validate → features → train → evaluate (gate)
├── Dockerfile, docker-compose.yml
└── requirements.txt          ✅
```

## 9. Evaluation strategy

The project must show that the model beats the free alternatives, that its probabilities can be trusted, and that the MLOps lifecycle works. No labelling is needed: the airports' visibility reports are the ground truth.

### A. Fog forecast evaluation

Train on the 2022-23 to 2024-25 seasons and test on 2025-26, all airports pooled, then report each airport separately. Use archived weather forecasts, never actual weather.

| Experiment | Brier, tonight | CSI, tonight | Brier, tomorrow | CSI, tomorrow | Hit rate / false alarms |
| --- | --- | --- | --- | --- | --- |
| E1 Persistence | Measure | Measure | Measure | Measure | Measure |
| E2 Climatology | Measure | Measure | Measure | Measure | Measure |
| E3 Weather-model visibility | Measure | Measure | Measure | Measure | Measure |
| E4 LightGBM, observations | Measure | Measure | Measure | Measure | Measure |
| E5 LightGBM + forecasts | Measure | Measure | Measure | Measure | Measure |

Do not fill these in beforehand. The feasibility test is early evidence only: its archived forecasts were the latest available for each night, so the tomorrow-night results are an upper bound.

### B. Probability and decision evaluation

- Brier score and reliability plot after calibration.
- Hit rate, false alarm ratio and CSI at several alert thresholds, shown as a trade-off curve for customers to choose from.
- Closure check: of the motorway closures reported in the news this season, how many had a forecast of 50% or more by 3pm that day.

### C. Data quality evaluation

- Night coverage per airport over time.
- Share of reports removed by each validation rule.
- Effect of adding Sargodha on M-2 forecasts, if its data is available.

### D. MLOps evaluation

| Test | Expected outcome |
| --- | --- |
| New experiment | Logged in MLflow with data version and metrics |
| Feature leakage | Test fails if any input is dated after 3pm on the issue day |
| Candidate pipeline | Evaluated against the champion in CI |
| Weak candidate | Rejected by the promotion gate, with the reason logged |
| Good candidate | Registered, promoted and deployed |
| Shift to deep winter fog in replay | Drift alert, retraining triggered |
| Source failure | Error recorded; stale data flagged on the dashboard |
| High load | Latency and resource metrics recorded |
| Airport stops reporting at night | Coverage alert; affected corridors marked low confidence |
| Rollback | Previous version restored without a redeploy |

## 10. Scope boundaries: What we will NOT implement

For the 10-day deadline, exclude:

- Hour-by-hour visibility forecasts or exact closure and reopening times.
- Predicting the motorway police's closure decisions directly (no clean dataset exists; visibility is the proxy).
- Integration with fleet GPS, transport management systems or route optimisation.
- Deep-learning models and LLMs.
- Roads outside Punjab's motorway network.
- Sending real WhatsApp or SMS messages (show generated text only).
- Billing, payments or multi-company accounts with login.
- Kubernetes or distributed infrastructure.
- Fully automatic promotion without the manual approval step.

These are future extensions. The system makes no claim about conditions between airports: sections far from an airport are shown as low confidence, and the pitch should say so openly.

## 11. Final deliverables by Day 10

### Functional application

- [x] Scheduled ingestion of airport reports, weather forecasts and CAMS
- [x] Validation rules and night-coverage checks
- [ ] Station registry and corridor mapping *(registry done; corridor mapping in Module 4)*
- [x] Night dataset and shared feature builder with leakage test
- [x] Five fog-forecasting experiments per horizon
- [ ] Calibrated probabilities and customer alert thresholds *(calibration and default threshold done; customer thresholds in Module 4)*
- [x] Route advice and forecast explanations
- [x] FastAPI service and replay engine *(`python -m pipelines.feedback replay`)*
- [ ] Streamlit dashboard: corridor board, route planner, scorecard, settings

### MLOps infrastructure

- [x] DVC-versioned data snapshots *(data-v1, stored in S3)*
- [x] MLflow experiment tracking *(local; shared server at deployment)*
- [x] MLflow model registry with champion and challenger aliases
- [x] Automated evaluation in CI *(model-gate job: dvc pull, dvc repro, promotion gate; see docs/ci_security.md)*
- [ ] CI/CD with GitHub Actions *(CI done: lint, tests, security, model gate; deployment (CD) with the AWS step)*
- [x] Promotion gate (approve and reject demonstrated) *(in CI and in the feedback loop; a rejection shows in the replay)*
- [ ] AWS deployment
- [x] Prometheus and Grafana with service and ML metrics *(local stack + 10 alerts; moves to the server with deployment; see docs/monitoring.md)*
- [x] Nightly scoring, drift detection and retraining *(Prefect: daily_forecast 15:05, morning_feedback 10:30)*
- [x] Feedback loop demonstrated in replay
- [x] Rollback demonstrated *(`pipelines.feedback rollback`; tested for MLflow and local models)*

### Documentation

- [ ] Technical architecture diagram
- [x] Data feasibility report (visibility)
- [ ] Notes from fleet-operator interviews
- [x] API documentation *(docs/module4_5_api.md and the interactive /docs page)*
- [x] Model evaluation report *(reports/model_evaluation.md: PKR cost replay, confidence ranges, calibration, acceptance criteria)*
- [ ] MLOps lifecycle documentation
- [ ] Deployment instructions
- [ ] Final demonstration

## 12. Final assessment and recommendation

If the team falls behind, protect the forecasting pipeline and the MLOps loop first.

| Component | Priority | Recommendation |
| --- | --- | --- |
| METAR ingestion and validation | Critical | Complete ✅ |
| Night dataset with leakage test | Critical | Complete |
| Baselines and LightGBM experiments | Critical | Complete |
| MLflow and CI/CD with promotion gate | Critical | Complete |
| Feedback loop in replay | Critical | Complete |
| Cloud deployment | Critical | Complete |
| Calibration and alert thresholds | High | One shared threshold if per-customer settings slip |
| Corridor mapping | High | Simple highest-probability rule |
| Monitoring | High | Basic service metrics plus nightly hits and misses |
| Route planner screen | Medium | Corridor board only if time runs short |
| Forecast explanations | Medium | Top three drivers only |
| Sargodha station, FIRMS input | Low | Add only if data is quick to get |

**One potential adjustment:** dense fog is still rare in early December, so run the demonstration from the replay engine and the frozen snapshot. Show live forecasts as a bonus, not as the main act.

### Recommended project positioning

**Rasta Clear — Motorway fog-closure risk for Punjab's logistics fleets**

Rasta Clear uses local machine learning on airport weather reports and weather forecasts to estimate, by 3pm, the chance that dense fog closes each Punjab motorway section tonight and tomorrow night, and advises dispatchers whether to send, hold or reroute. Its MLOps infrastructure scores every forecast against the next morning's visibility reports, detects drift as the season moves from smog to deep fog, retrains, revalidates through a promotion gate, and redeploys or rejects new versions.

| | |
| --- | --- |
| Primary ML contribution | Calibrated dense-fog probabilities that beat persistence, climatology and the weather model |
| Primary MLOps contribution | Nightly feedback loop on real outcomes |
| Deployment | AWS EC2 + S3 |
| Team and duration | 5 members · 10 days |

**Overall recommendation:** freeze this architecture. The one thing to settle before Day 1 coding is a shared contract for the hourly record, the night dataset and the forecast JSON, so integration does not consume the final three days.
