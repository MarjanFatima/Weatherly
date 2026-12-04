# Weatherly — SmogReady

**SmogReady tells truck dispatchers, by 3pm each day, how likely dense fog is to close each Punjab motorway section tonight and tomorrow night**, so they can decide whether to send, hold or reroute their trucks.

It learns from hourly visibility reports at five airports (Lahore, Islamabad, Faisalabad, Multan, Sialkot), weather forecasts and smog data. Every morning, the airports' overnight reports show whether last night's forecast was right. That powers the project's MLOps loop: monitoring, drift detection, retraining and redeployment.

📄 **Full plan:** [docs/implementation_plan.md](docs/implementation_plan.md) — architecture, roles, 10-day schedule, evaluation.

---

## Where we are

| Done | Still to do |
|---|---|
| ✅ Feasibility tested: the data exists, is clean, and a first model beats simple baselines | Module 3: fog models tracked in MLflow |
| ✅ **Module 1 built:** data download, validation, scheduling | Module 4: motorway corridor risk and route advice |
| ✅ Live downloads tested on a laptop (2 Dec 2026) | Module 5: API and replay engine |
| ✅ **Module 2 built:** labels, nightly datasets for tonight and tomorrow, leakage tests (22 tests in total) | Module 6: dispatcher dashboard |
| ✅ **Data versioned with DVC** (`data-v1`), stored in Amazon S3 | CI/CD deployment, AWS server, monitoring, feedback loop |

### Key findings so far
- **Data:** 4 years (Oct 2022 – Nov 2026) for 5 airports. Under 0.2% of values missing, and no gaps at all in the weather and smog data.
- **Labels:** a night counts as dense fog when visibility falls to 200 m or less between 8pm and 9am. There are 7,520 labelled airport-nights, about 11% of fog-season nights.
- **First results:** alert quality (CSI) of 0.54 vs. 0.45 for "same as last night" tonight, and 0.49 vs. 0.35 tomorrow night.
- **Module 2 check:** a quick LightGBM on the new datasets gives 0.55 vs. 0.45 tonight and 0.50 vs. 0.35 tomorrow night, so the pipeline matches the prototype.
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
python -m pip install -r requirements.txt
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
Expect `22 passed`.

**4. Rebuild or update the data** (optional)
```bash
dvc repro                                  # re-runs validation and features only if code or settings changed
python -m pipelines.ingest incremental     # download the newest reports (then: dvc add data/raw && dvc repro)
```
`data-v1` gives `train 2590 rows (323 fog), test 599 rows (107 fog)` in `data/features/manifest.json`.

**5. Build the model datasets** (Module 2; takes a few seconds)
```bash
python -m pipelines.build_features
```
Expect `train 2590 rows (323 fog), test 599 rows (107 fog)` for both horizons. The files appear in `data/features/`.

---

## What's in this repo

| Folder | What it is |
|---|---|
| `docs/` | The implementation plan and the Module 1 and 2 guides |
| `ml/ingestion/` | Downloads airport reports, weather forecasts and CAMS smog data |
| `ml/validation/` | Data-quality checks (Pandera) and the validation report |
| `ml/features/` | Fog labels and the feature builder shared by training and live forecasts |
| `pipelines/` | Commands you run: `ingest`, `validate`, `import_snapshot`, `build_features`, `flows` (scheduling) |
| `data/registry/` | The list of airports and the motorways they cover |
| `dvc.yaml`, `params.yaml` | The DVC data pipeline (validate → features) and its settings |
| `tests/` | Automated tests; they also run on GitHub on every push |
| `feasibility/` | The prototype script and its results (reference only) |
| `reports/` | The latest validation report |

**Module 3 starts from** `data/features/nightly_h1.csv` (tonight) and `nightly_h2.csv` (tomorrow night). See [docs/module2_features.md](docs/module2_features.md).

---

## Team roles

| Role | Owns |
|---|---|
| 1. Data | Module 1 and DVC (built). Next: Sargodha station, replay data |
| 2. ML | Module 2 (built). Next: Module 3 models and calibration |
| 3. MLOps | MLflow, CI/CD, promotion gate, feedback loop, rollback |
| 4. Backend | Module 4–5: corridor risk, route advice, FastAPI, replay engine |
| 5. Deployment | Module 6: dashboard; Docker, AWS, Prometheus/Grafana |

Day-by-day tasks are in section 6 of the [plan](docs/implementation_plan.md).

---

## Ground rules
- **Never commit data, API keys or `venv/`.** `.gitignore` already blocks the usual ones. Data is versioned with DVC: always `dvc push` before `git push`. AWS keys go only in `.dvc/config.local`.
- **Work on a branch and open a pull request.** The tests must pass before merging.
- **Run commands from the repo root** with `python -m …`, so the right Python is used.
- **Agree data formats before changing them.** Module 1's output columns are the contract other modules read.

## Data sources
- Iowa Environmental Mesonet (airport METAR reports)
- Open-Meteo (weather forecasts)
- CAMS via Open-Meteo (PM2.5)

All are free and need no key. Credit them in reports and on the dashboard.
