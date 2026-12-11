# Module 3 — Fog forecasting models

Module 3 trains five fog forecasters for each horizon (tonight and tomorrow night), scores them the same way, logs every run to MLflow and saves the best one.

```bash
dvc repro                                     # runs training too, if data, code or params.yaml changed
python -m pipelines.train                     # or run training directly (about 30 seconds)
mlflow ui --backend-store-uri sqlite:///mlflow.db     # then open http://127.0.0.1:5000
```

Results are in `reports/model_report.md` (tables) and `reports/model_metrics.json` (`dvc metrics show --md`).
The business evaluation and deployment check are in **`reports/model_evaluation.md`** (see the last sections).

## The five experiments

All five output a **probability of dense fog** for each airport-night, so they can be compared fairly.

| | Experiment | How it works | Role |
|---|---|---|---|
| E1 | Persistence | How often fog followed a fog (or clear) night at that airport | Rule baseline |
| E2 | Climatology | The usual fog rate for the airport and month | Seasonal baseline; the reference for skill scores |
| E3 | Weather model | How often fog happened for each band of the weather model's forecast visibility | What forecasters see |
| E4 | Logistic regression | All 21 features, scaled, airport as a category | Simple ML |
| E5 | LightGBM | All 21 features, small trees | Main ML candidate |

Settings live in `params.yaml` under `train`. Change one and run `dvc repro`, and only training re-runs.

**Light tuning.** A small grid per ML model (`train.tune` in `params.yaml`: 6 values of C for logistic regression, 4 tree settings for LightGBM). Each setting is judged by cross-validation only and logged in MLflow as a nested run. The best is used automatically. Tuning changed little: logistic regression's CV Brier went from 0.0551 to 0.0550, so the model was already close to its best.

## How we avoid fooling ourselves

The test season (Nov 2025 – Feb 2026) is **never** used for any choice. Everything that is tuned uses **season-wise cross-validation** on the training seasons: each winter is predicted by a model trained on the other winters, as if it were new.

1. **Calibration** (E4, E5). Isotonic regression makes the probabilities honest: of the nights given "30%", fog should happen on about 30%.
2. **Alert threshold.** The probability above which we alert, chosen for the best CSI.
3. **Model selection.** The experiment with the lowest cross-validated Brier score wins.
4. **Test.** The final model is refitted on all training seasons and scored **once** on the test season.

A test checks that changing the test season's labels doesn't change any threshold or cross-validated score.

## Results (data-v1)

| | Tonight: test CSI | Tonight: Brier | Tomorrow: test CSI | Tomorrow: Brier |
|---|---|---|---|---|
| E1 Persistence | 0.45 | 0.106 | 0.35 | 0.124 |
| E2 Climatology | 0.29 | 0.131 | 0.29 | 0.131 |
| E3 Weather model | 0.14 | 0.155 | 0.14 | 0.155 |
| **E4 Logistic (selected; tuned C = 0.1 / 0.3)** | **0.57** | 0.075 | **0.54** | 0.084 |
| E5 LightGBM | 0.56 | 0.072 | 0.51 | 0.083 |

- **Both ML models clearly beat all three baselines** on both horizons. The selected model catches 86% of fog nights tonight (84% tomorrow), and about 4 in 10 of its alerts are false alarms.
- **E4 and E5 are statistically tied.** Their 95% ranges overlap (see the evaluation report). The features matter more than the algorithm.
- **E4 was selected by cross-validation.** On the test season, E5 has a slightly better Brier score but a lower CSI. The two are close. We keep the rule (choose by cross-validation) rather than switch after seeing test results.
- **The weather model's own visibility forecast is a weak signal on its own** (CSI 0.14). Our features add most of the skill.
- **Tomorrow-night scores are an upper bound,** because the archived forecasts are fresher than what a dispatcher would have had the day before (see the Module 2 guide).
- Per-airport scores are in `reports/model_report.md`. Islamabad has only 5 fog nights in the test season, so its scores are unreliable.

## What gets saved

| Where | What |
|---|---|
| `models/fog_h1.joblib`, `models/fog_h2.joblib` | The selected model per horizon, with its calibration, threshold and lineage (DVC output) |
| `reports/model_metrics.json` | Every experiment's scores (in Git; `dvc metrics diff` compares versions) |
| `reports/model_report.md` | The comparison tables (in Git) |
| MLflow experiment `smogready-fog-h1` / `-h2` | One run per experiment: settings, CV and test scores, per-airport and per-season tables, reliability table, test predictions, the model |
| MLflow registry `smogready-fog-h1` / `-h2` | The selected model as a new version with alias **`challenger`**. The first version also gets **`champion`** |

Every MLflow run is tagged with `git_commit`, `data_version` (e.g. `data-v1`), `validated_fingerprint` and `uncertain_rule`, so every model can be traced to its code and data.

## Using a model (Module 5, the API)

```python
import mlflow
mlflow.set_tracking_uri("sqlite:///mlflow.db")          # later: the shared MLflow server
model = mlflow.pyfunc.load_model("models:/smogready-fog-h1@champion")
model.predict(features)      # rows from data/features/live_<date>.csv -> p_fog, alert, threshold, model
```

The API loads whichever version holds the `champion` alias. Moving the alias promotes or rolls back a model without redeploying.

## Notes for the MLOps owner

- **MLflow is local for now** (`mlflow.db` and `mlruns/`, not in Git). When the shared server is up, set `MLFLOW_TRACKING_URI` to its address. Nothing else changes.
- **The promotion gate** decides when a `challenger` replaces the `champion`. That isn't built yet. For now the first model became champion automatically.
- **Customer alert thresholds** (e.g. a cautious fleet alerting at a lower probability) belong in Module 4. The threshold here is the CSI-best default.

## Business evaluation and the promotion gate

`python -m pipelines.evaluate` (also a DVC stage) answers two questions in `reports/model_evaluation.md`:

**1. Does it solve the business problem?** It replays the test winter night by night, in PKR, for one truck per airport-night:
- **Holding or rerouting costs PKR 17,000:** 6 hours of truck time at PKR 2,500/hour, plus driver allowance.
- **Getting stuck costs PKR 59,500:** 10 hours of truck time, idling diesel at PKR 340/litre, late delivery and accident risk.
- **The advice rule:** hold when *chance of fog × 59,500 > 17,000*, i.e. above **29%**. The same rule is used daily by the API.

| Tonight's advice, test winter | Cost | Saved vs always sending |
|---|---|---|
| Always send | PKR 6.4m | – |
| Weather app rule (forecast visibility under 1 km) | PKR 4.2m | 34% |
| Same as last night | PKR 4.2m | 33% |
| **Clear Rasta** | **PKR 3.4m** | **46%** (64% of what a perfect forecast saves) |

Clear Rasta saves money for every stuck/hold cost ratio from 2× to 8×, so the conclusion doesn't hinge on our PKR guesses. All figures are in `params.yaml` under `business`. Change one and `dvc repro` re-runs only the evaluation.

**2. May it be deployed?** It checks the acceptance criteria in `params.yaml`:
- beats persistence on CSI
- skill vs climatology ≥ 0.10
- calibration error ≤ 0.05
- CSI ≥ 0.30 at every airport with ≥ 10 test fog nights
- saves ≥ 30% vs always sending

If any criterion fails, the command exits with an error, so `dvc repro` and later CI stop there. **This is the promotion gate.** data-v1 passes all of them.

*Note:* the per-airport rule was limited to airports with at least 10 fog nights after the first run. Islamabad had only 5, and its tomorrow-night score (CSI 0.12) swings on one or two nights. It is still shown in the report.

## Possible next experiments

- E6: LightGBM with observations only, no weather forecasts, to show how much the forecasts add.
- Comparing `uncertain_rule: keep` vs `drop`. Change `params.yaml`, run `dvc repro`, then compare in MLflow.
