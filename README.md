# Rasta Clear

*Repository: Weatherly*

**Rasta Clear tells truck dispatchers, by 3pm each day, how likely dense fog is to close each Punjab motorway section tonight and tomorrow night**, so they can decide whether to send their trucks, or hold or reroute them.

It learns from hourly visibility reports at five airports (Lahore, Islamabad, Faisalabad, Multan, Sialkot), weather forecasts and smog data. Every morning, the airports' overnight reports show whether last night's forecast was right. That powers the project's MLOps loop: monitoring, drift detection, retraining, promotion and rollback.

📄 **Full plan:** [docs/implementation_plan.md](docs/implementation_plan.md): architecture, roles, 10-day schedule, evaluation.

---

## Where we are

**Built and running**

| Area | What's done |
|---|---|
| Data pipeline (Module 1) | Hourly airport reports and daily forecasts downloaded on a schedule (Prefect), every row checked (Pandera) |
| Features (Module 2) | One row per airport-night, inputs known by 3pm, leakage tests |
| Data versioning | DVC with Amazon S3; frozen `data-v1` |
| Models (Module 3) | 5 experiments per horizon, tuned and calibrated, tracked and registered in MLflow |
| Evaluation | PKR replay of the test winter and 5 acceptance criteria (the promotion gate) |
| Advice and API (Modules 4–5) | Send or hold/reroute per motorway section, in PKR, with reasons; FastAPI service |
| Feedback loop | Daily forecast log, morning scoring, monitoring, scheduled retraining behind a gate, promotion, rollback, replay of last winter |
| CI and security | 5 checks on every pull request: lint, tests (locked versions), security scans, CodeQL, model gate |
| Monitoring | Prometheus + Grafana dashboard (service, data, model, PKR) and 10 alerts |

**Still to do**

| Item | Status |
|---|---|
| Module 6: dispatcher dashboard | In progress |
| Docker images for the API and dashboard | In progress (Hammas) |
| AWS deployment: one EC2 server running the API, dashboard, Prefect, MLflow, Prometheus and Grafana | Next |
| Continuous deployment: build, scan (Trivy) and deploy on every merge to `main`, with a health check and automatic rollback | Next, with deployment |
| Shared MLflow server, on the deployment server | Next, with deployment |
| Branch protection on `main`: the five checks become compulsory | Repo owner (Marjan) |
| Live API security scan (OWASP ZAP) | After deployment |
| Demo kit: bad-data demo script, run-sheet, backup recording | Before the presentation |
| Urdu advice messages | Optional; needs a native speaker's review |

### Key findings
- **Data:** 4 years (Oct 2022 – Nov 2026) for 5 airports. Under 0.2% of values missing, and no gaps at all in the weather and smog data.
- **Labels:** a night counts as dense fog when visibility falls to 200 m or less between 8pm and 9am. There are 7,520 labelled airport-nights; about 1 in 9 fog-season nights has dense fog.
- **Models:** the selected model (logistic regression, calibrated) scores CSI 0.57 vs. 0.45 for "same as last night" tonight, and 0.54 vs. 0.35 tomorrow night. It catches 86% of fog nights. Details: [reports/model_report.md](reports/model_report.md).
- **Business value:** over the test winter, following Rasta Clear's advice would have cut the cost of fog from PKR 6.4m to PKR 3.4m (46% less) vs. always sending trucks. Holding costs ~PKR 17,000 a night and getting stuck ~PKR 59,500. Details: [reports/model_evaluation.md](reports/model_evaluation.md).
- **Weak spots:**
  - Lahore has about 50% false alarms.
  - Islamabad has too few fog nights to judge.
  - Faisalabad misses many early-morning hours: 42% of its nights lack 2+ hours between 2am and 6am, when fog peaks. Module 2 leaves those "no fog" nights out of training (271 of the 282 dropped nights are Faisalabad's).

---

## Get started (about 10 minutes)

**1. Use Python 3.12.** Python 3.13 or 3.15 won't install everything.
```bash
python3.12 -m venv venv          # no python3.12? install it with: brew install python@3.12
source venv/bin/activate          # Windows: venv\Scripts\activate
python -m pip install -r requirements-lock.txt     # exact versions, same as CI
```

**2. Get the data with DVC.** The data isn't stored on GitHub. It lives in our private S3 bucket. Ask the team lead for the team's AWS access key (a .csv file, shared privately), then:
```bash
dvc remote modify --local shared access_key_id <team Access key ID>
dvc remote modify --local shared secret_access_key <team Secret access key>
dvc pull
dvc status            # expect: Data and pipelines are up to date.
```
Full guide: [docs/data_versioning.md](docs/data_versioning.md).

**3. Run the tests**
```bash
python -m pytest -q
```
Expect `48 passed`.

**4. Rebuild or update the data** (optional)
```bash
dvc repro                                  # re-runs validate → features → train → evaluate, only where something changed
python -m pipelines.ingest incremental     # download the newest reports (then: dvc add data/raw && dvc repro)
```
`data-v1` gives `train 2590 rows (323 fog), test 599 rows (107 fog)` in `data/features/manifest.json`.

**5. Start the API**
```bash
uvicorn backend.main:app --reload --port 8010         # open http://127.0.0.1:8010
```

**6. See the models in MLflow**
```bash
mlflow ui --backend-store-uri sqlite:///mlflow.db     # open http://127.0.0.1:5000
```

**7. Run the schedules and monitoring** (optional)
```bash
prefect server start                                       # Prefect UI on http://127.0.0.1:4200
python -m pipelines.flows serve                            # in a second terminal: the four daily jobs
docker compose -f monitoring/docker-compose.yml up -d      # Grafana on http://127.0.0.1:3000 (needs Docker Desktop)
```
Guides: [docs/feedback_loop.md](docs/feedback_loop.md) and [docs/monitoring.md](docs/monitoring.md).

---

## What's in this repo

| Folder | What it is |
|---|---|
| `docs/` | The implementation plan, the Module 1–5 guides, data versioning, the feedback loop, CI/security and monitoring |
| `ml/ingestion/` | Downloads airport reports, weather forecasts and CAMS smog data |
| `ml/validation/` | Data-quality checks (Pandera) and the validation report |
| `ml/features/` | Fog labels and the feature builder shared by training and live forecasts |
| `ml/models/`, `ml/evaluation/` | The five fog experiments, calibration, scores and the PKR cost model |
| `ml/advice/` | Motorway risk, PKR advice, messages and reasons (Module 4) |
| `ml/feedback/` | The MLOps feedback loop: scoring, monitoring, retraining, promotion, rollback |
| `backend/` | The Rasta Clear API (FastAPI, Module 5) |
| `monitoring/` | Prometheus, alert rules and the Grafana dashboard |
| `pipelines/` | Commands you run: `ingest`, `validate`, `import_snapshot`, `build_features`, `train`, `evaluate`, `feedback`, `flows` (scheduling) |
| `data/registry/` | The airports (`stations.csv`) and motorway sections (`corridors.yaml`) |
| `dvc.yaml`, `params.yaml` | The DVC pipeline (validate → features → train → evaluate) and its settings, incl. PKR costs and retraining rules |
| `tests/` | 48 automated tests; they also run on GitHub on every pull request |
| `.github/workflows/` | CI (`ci.yml`) and CodeQL code scanning (`codeql.yml`) |
| `feasibility/` | The prototype script and its results (reference only) |
| `reports/` | Model results (`model_report.md`) and the evaluation with PKR costs and acceptance criteria (`model_evaluation.md`) |

**The dashboard (Module 6) reads** the API: `/forecast/corridors` for the advice board, `/scorecard` for savings and `/monitoring` for live model health. See [docs/module4_5_api.md](docs/module4_5_api.md).

---

## Team roles

| Role | Owns |
|---|---|
| 1. Data | Module 1 and DVC (built). Next: Sargodha station, bad-data demo |
| 2. ML | Modules 2–3 and evaluation (built) |
| 3. MLOps | MLflow, CI, promotion gate, feedback loop, rollback, monitoring (built). Next: shared MLflow server, continuous deployment |
| 4. Backend | Modules 4–5 (built). Next: confirm alternative roads, help with the dashboard |
| 5. Deployment (Hammas) | Docker, AWS deployment; the dashboard (Module 6) with a teammate |

Day-by-day tasks are in section 6 of the [plan](docs/implementation_plan.md).

---

## Ground rules
- **Work on a branch and open a pull request.** It merges only when all five checks are green: lint, tests, security, CodeQL and the model gate. See [docs/ci_security.md](docs/ci_security.md).
- **Never commit data, API keys or `venv/`.** `.gitignore` already blocks the usual ones. Data is versioned with DVC: always `dvc push` before `git push`. AWS keys go only in `.dvc/config.local`.
- **Run commands from the repo root** with `python -m …`, so the right Python is used.
- **Agree data formats before changing them.** Module 1's output columns are the contract other modules read.

## Data sources
- Iowa Environmental Mesonet (airport METAR reports)
- Open-Meteo (weather forecasts)
- CAMS via Open-Meteo (PM2.5)
- <!-- deploy test 2026-12-11 -->

All are free and need no key. Credit them in reports and on the dashboard.
