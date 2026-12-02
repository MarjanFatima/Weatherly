# Weatherly — SmogReady

**SmogReady tells truck dispatchers, by 3pm each day, how likely dense fog is to close each Punjab motorway section tonight and tomorrow night**, so they can decide whether to send, hold or reroute their trucks.

It learns from hourly visibility reports at five airports (Lahore, Islamabad, Faisalabad, Multan, Sialkot), weather forecasts and smog data. Every morning, the airports' overnight reports show whether last night's forecast was right. That powers the project's MLOps loop: monitoring, drift detection, retraining and redeployment.

📄 **Full plan:** [docs/implementation_plan.md](docs/implementation_plan.md) — architecture, roles, 10-day schedule, evaluation.

---

## Where we are

| Done | Still to do |
|---|---|
| ✅ Feasibility tested: the data exists, is clean, and a first model beats simple baselines | Module 2: nightly dataset and features |
| ✅ **Module 1 built:** data download, validation, scheduling, 16 tests | Module 3: fog models tracked in MLflow |
| ✅ Live downloads tested on a laptop (2 Dec 2026) | Module 4: motorway corridor risk and route advice |
| | Module 5: API and replay engine |
| | Module 6: dispatcher dashboard |
| | DVC + S3, CI/CD deployment, AWS, monitoring, feedback loop |

### Key findings so far
- **Data:** 4 years (Oct 2022 – Nov 2026) for 5 airports. Under 0.2% of values missing, and no gaps at all in the weather and smog data.
- **Labels:** a night counts as dense fog when visibility falls to 200 m or less between 8pm and 9am. There are 7,520 labelled airport-nights, about 11% of fog-season nights.
- **First results:** alert quality of 0.54 vs. 0.45 for "same as last night" tonight, and 0.49 vs. 0.35 tomorrow night.
- **Weak spots:**
  - Lahore has about 50% false alarms.
  - Islamabad has too few fog nights to judge.
  - Faisalabad misses many early-morning hours: 42% of its nights lack 2+ hours between 2am and 6am, when fog peaks.

---

## Get started (about 10 minutes)

**1. Use Python 3.12.** Python 3.13 or 3.15 won't install everything.
```bash
python3.12 -m venv venv          # no python3.12? install it with: brew install python@3.12
source venv/bin/activate          # Windows: venv\Scripts\activate
python -m pip install -r requirements.txt
```

**2. Load the data.** It isn't stored on GitHub. Ask Sadiq for the `visibility_out/cache` folder (snapshot v1), then:
```bash
python -m pipelines.import_snapshot path/to/visibility_out/cache
python -m pipelines.validate --as-of latest
```
Expect `validation WARN: 154 pass, 8 warn, 0 fail`.

**3. Run the tests**
```bash
python -m pytest -q
```
Expect `16 passed`.

**4. Bring the data up to date** (optional; takes a few minutes)
```bash
python -m pipelines.ingest incremental
python -m pipelines.validate
```

The clean data appears in `data/validated/`, and the check report in `reports/validation_latest.md`.

---

## What's in this repo

| Folder | What it is |
|---|---|
| `docs/` | The implementation plan and the Module 1 guide |
| `ml/ingestion/` | Downloads airport reports, weather forecasts and CAMS smog data |
| `ml/validation/` | Data-quality checks (Pandera) and the validation report |
| `pipelines/` | Commands you run: `ingest`, `validate`, `import_snapshot`, `flows` (scheduling) |
| `data/registry/` | The list of airports and the motorways they cover |
| `tests/` | Automated tests; they also run on GitHub on every push |
| `feasibility/` | The prototype script and its results (reference only) |
| `reports/` | The latest validation report |

**Module 2 starts from** the three files in `data/validated/`. The columns are explained in [docs/module1_data_pipeline.md](docs/module1_data_pipeline.md).

---

## Team roles

| Role | Owns |
|---|---|
| 1. Data | Module 1 (built). Next: DVC, Sargodha station, replay data |
| 2. ML | Modules 2–3: features, models, calibration |
| 3. MLOps | MLflow, CI/CD, promotion gate, feedback loop, rollback |
| 4. Backend | Module 4–5: corridor risk, route advice, FastAPI, replay engine |
| 5. Deployment | Module 6: dashboard; Docker, AWS, Prometheus/Grafana |

Day-by-day tasks are in section 6 of the [plan](docs/implementation_plan.md).

---

## Ground rules
- **Never commit data, API keys or `venv/`.** `.gitignore` already blocks the usual ones. Data is versioned with DVC.
- **Work on a branch and open a pull request.** The tests must pass before merging.
- **Run commands from the repo root** with `python -m …`, so the right Python is used.
- **Agree data formats before changing them.** Module 1's output columns are the contract other modules read.

## Data sources
- Iowa Environmental Mesonet (airport METAR reports)
- Open-Meteo (weather forecasts)
- CAMS via Open-Meteo (PM2.5)

All are free and need no key. Credit them in reports and on the dashboard.
