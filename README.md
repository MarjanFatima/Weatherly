# Weatherly — SmogReady

**SmogReady tells truck dispatchers, by 3pm each day, how likely dense fog is to close each Punjab motorway section tonight and tomorrow night**, so they can decide whether to send, hold or reroute their trucks.

It learns from hourly visibility reports at five airports (Lahore, Islamabad, Faisalabad, Multan, Sialkot), weather forecasts and smog data. Every morning, the airports' overnight reports show whether last night's forecast was right. That powers the project's MLOps loop: monitoring, drift detection, retraining and redeployment.

📄 **Full plan:** [docs/implementation_plan.md](docs/implementation_plan.md) — architecture, roles, 10-day schedule, evaluation.

---

## Where we are

| Done | Still to do |
|---|---|
| ✅ Feasibility tested: the data exists, is clean, and a first model beats simple baselines | Module 6: dispatcher dashboard |
| ✅ **Module 1 built:** data download, validation, scheduling | Docker image for the API |
| ✅ **Module 2 built:** labels, nightly datasets for tonight and tomorrow, leakage tests | |
| ✅ **Data versioned with DVC** (`data-v1`), stored in Amazon S3 | Shared MLflow server, promotion gate |
| ✅ **Module 3 built:** 5 experiments per horizon, tuned and calibrated, logged and registered in MLflow | CI/CD deployment, AWS server, monitoring, feedback loop |
| ✅ **Model evaluation:** PKR cost replay of the test winter and acceptance criteria (the promotion gate) | |
| ✅ **Modules 4–5 built:** advice per motorway section in PKR with reasons, served by a FastAPI service | |
| ✅ **Feedback loop built:** daily forecast log, morning scoring, monitoring, scheduled retraining with a gate, promotion and rollback, replay of last winter (44 tests in total) | |
| ✅ **CI and security:** lint, tests on locked versions, secret/dependency/code scans, model gate in GitHub Actions | |
| ✅ **Monitoring:** Prometheus + Grafana dashboard (service, data, model, PKR) and 10 alerts (48 tests in total) | |

### Key findings so far
- **Data:** 4 years (Oct 2022 – Nov 2026) for 5 airports. Under 0.2% of values missing, and no gaps at all in the weather and smog data.
- **Labels:** a night counts as dense fog when visibility falls to 200 m or less between 8pm and 9am. There are 7,520 labelled airport-nights, about 11% of fog-season nights.
- **First results:** alert quality (CSI) of 0.54 vs. 0.45 for "same as last night" tonight, and 0.49 vs. 0.35 tomorrow night.
- **Models:** the selected model (logistic regression, calibrated) scores CSI 0.57 vs. 0.45 for "same as last night" tonight, and 0.54 vs. 0.35 tomorrow night. It catches 86% of fog nights. Details: [reports/model_report.md](reports/model_report.md).
- **Business value:** over the test winter, following SmogReady's advice would have cut the cost of fog from PKR 6.4m to PKR 3.4m (46% less) vs. always sending trucks. Holding costs ~PKR 17,000 a night and getting stuck ~PKR 59,500. Details: [reports/model_evaluation.md](reports/model_evaluation.md).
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

---

## What's in this repo

| Folder | What it is |
|---|---|
| `docs/` | The implementation plan, the Module 1–5 guides, data versioning and the feedback loop |
| `ml/ingestion/` | Downloads airport reports, weather forecasts and CAMS smog data |
| `ml/validation/` | Data-quality checks (Pandera) and the validation report |
| `ml/features/` | Fog labels and the feature builder shared by training and live forecasts |
| `ml/models/`, `ml/evaluation/` | The five fog experiments, calibration, and scores |
| `ml/advice/` | Motorway risk, PKR advice, messages and reasons (Module 4) |
| `backend/` | The SmogReady API (FastAPI, Module 5) |
| `monitoring/` | Prometheus, alert rules and the Grafana dashboard ([guide](docs/monitoring.md)) |
| `ml/feedback/` | The MLOps feedback loop: scoring, monitoring, retraining, promotion, rollback |
| `pipelines/` | Commands you run: `ingest`, `validate`, `import_snapshot`, `build_features`, `train`, `evaluate`, `feedback`, `flows` (scheduling) |
| `data/registry/` | The airports (`stations.csv`) and motorway sections (`corridors.yaml`) |
| `dvc.yaml`, `params.yaml` | The DVC pipeline (validate → features → train → evaluate) and its settings, incl. PKR costs |
| `tests/` | Automated tests; they also run on GitHub on every push |
| `feasibility/` | The prototype script and its results (reference only) |
| `reports/` | Model results (`model_report.md`) and the evaluation with PKR costs and acceptance criteria (`model_evaluation.md`) |

**The dashboard (Module 6) reads** the API: `/forecast/corridors` for the advice board and `/scorecard` for savings. See [docs/module4_5_api.md](docs/module4_5_api.md).

---

## Team roles

| Role | Owns |
|---|---|
| 1. Data | Module 1 and DVC (built). Next: Sargodha station, replay data |
| 2. ML | Modules 2–3 and evaluation (built). Next: help with MLflow logging and the promotion gate in CI |
| 3. MLOps | MLflow, CI/CD, promotion gate, feedback loop, rollback |
| 4. Backend | Modules 4–5 (built). Next: confirm alternative roads, Dockerfile, help with the dashboard |
| 5. Deployment | Module 6: dashboard; Docker, AWS, Prometheus/Grafana |
Hammas
Day-by-day tasks are in section 6 of the [plan](docs/implementation_plan.md).

Test Line by Anas

---

## Ground rules
- **Every change goes through a pull request;** it merges only when the four checks (lint, tests, security, model-gate) are green. See [docs/ci_security.md](docs/ci_security.md).
- **Never commit data, API keys or `venv/`.** `.gitignore` already blocks the usual ones. Data is versioned with DVC: always `dvc push` before `git push`. AWS keys go only in `.dvc/config.local`.
- **Work on a branch and open a pull request.** The tests must pass before merging.
- **Run commands from the repo root** with `python -m …`, so the right Python is used.
- **Agree data formats before changing them.** Module 1's output columns are the contract other modules read.

## Data sources
- Iowa Environmental Mesonet (airport METAR reports)
- Open-Meteo (weather forecasts)
- CAMS via Open-Meteo (PM2.5)

All are free and need no key. Credit them in reports and on the dashboard.
