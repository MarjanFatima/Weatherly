# Module 2 — Night dataset and feature builder

Module 2 turns Module 1's clean data into the tables the fog models learn from. It makes one row per airport per night, with the inputs known at 3pm and the answer (fog or not) for that night.

```bash
python -m pipelines.build_features                    # build both datasets (a few seconds)
python -m pipelines.build_features --rule keep        # keep uncertain "no fog" nights instead of dropping them
python -m pipelines.build_features --live 2026-12-18  # inputs for tonight and tomorrow night, as of 3pm that day
```

## Outputs (`data/features/`, not in Git)

| File | What it is |
|---|---|
| `nightly_h1.csv` | **Tonight.** Forecast issued at 3pm on the same day |
| `nightly_h2.csv` | **Tomorrow night.** Forecast issued at 3pm the day before |
| `manifest.json` | The data fingerprint, settings, row counts and feature list. Log it with every MLflow run |
| `live_<date>.csv` | Live inputs for one day (from `--live`) |

Results on snapshot v1 (data fingerprint `c082795103a4`):

| | Training (Oct 2022 – Oct 2025, Oct–Mar only) | Test (Nov 2025 – Feb 2026, frozen) |
|---|---|---|
| Rows | 2,590 | 599 |
| Fog nights | 323 | 107 |

Both horizons have the same counts.

## The label

Night N runs from 8pm on N to 9am on N+1.

| `label_status` | Meaning | `dense_fog` | Used for training? |
|---|---|---|---|
| `fog` | Lowest visibility was 200 m or less | 1 | yes |
| `no_fog` | Above 200 m, and the peak fog hours (2am–6am) were reported | 0 | yes |
| `uncertain_no_fog` | Above 200 m, but 2 or more peak fog hours were missing, so fog may have been missed | 0 | **no** by default |
| `unlabelled` | Fewer than 6 hours were reported | empty | no |

Use `use_for_training` and `sample_weight` when training. `--rule keep` or `--rule weight` (weight 0.5) changes how uncertain nights are used.

**Why drop them?** 271 of the 282 uncertain training nights are Faisalabad's. A quick LightGBM check on the test season, with the threshold chosen on the last 20% of training:

| Rule | Tonight CSI | Tomorrow CSI | Training rows |
|---|---|---|---|
| **drop** (default) | **0.55** | 0.50 | 2,590 |
| keep | 0.52 | 0.51 | 2,872 |
| weight | 0.53 | 0.50 | 2,872 |
| *"Same as last night"* | *0.45* | *0.35* | |

Module 3 can revisit this as an experiment. The test set is the same for every rule, so the scores are comparable.

## The features (21)

All inputs must be known by 3pm on the issue day. For tonight, that is day N. For tomorrow night, it is day N−1.

| Group | Columns | Source |
|---|---|---|
| Recent nights | `last_night_min_vis_m`, `last_night_fog`, `fog_nights_prev3`, `min_vis_prev7_m` | Last complete night: N−1 for tonight, N−2 for tomorrow night |
| Conditions at 3pm | `obs_temp_c`, `obs_dewpoint_dep_c`, `obs_rh`, `obs_wind_kt`, `obs_vis_m` | The 2pm hourly observation (falls back to 1pm, then noon). The 3pm hour isn't used because it includes reports after 3pm |
| Night forecast (8pm–8am) | `fc_temp_mean_c`, `fc_rh_mean`, `fc_rh_max`, `fc_dewpoint_dep_mean_c`, `fc_dewpoint_dep_min_c`, `fc_wind_mean_kmh`, `fc_cloud_mean_pct`, `fc_vis_min_m` | Open-Meteo forecasts (archived for training, the live issue for serving) |
| Smog | `fc_pm25_mean` | CAMS PM2.5 forecast for the night |
| Calendar | `doy_sin`, `doy_cos`, `station_code` | Day of year; airport (fixed codes, OPLA = 0 … OPST = 4) |

Other columns: `station`, `night`, `horizon`, `issue_time`, `inputs_known_by`, `season`, `split` (train / test / live / unused), and the night's own label columns. **Never use the label columns as features.**

## Safeguards

- **One builder for training and live use.** `ml/features/builder.py:build()` makes both. A test checks that building one night on its own gives exactly the batch row. A run on real data gave identical features too.
- **Leakage check.** Every row records `inputs_known_by`. The build fails if any observation used is from after the 3pm issue time. A second test changes all data after 3pm and checks that the features don't change.
- **Schema.** The output is checked with Pandera (`ml/features/schema.py`) before it is saved.

## Known limits

- **Tomorrow-night results are an upper bound.** The archive keeps the latest forecast run for each hour, which is fresher than what a dispatcher would have had the day before. Live forecasts are saved with their issue time, so from now on we collect the real ones.
- **Islamabad has only 5 fog nights in the test season**, so its scores are unreliable.
- `forecast_hourly.csv` ends on 20 Nov 2026 until the forecast backfill is re-run (see the Module 1 guide).
