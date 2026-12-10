# Fog model results

Data `data-v1` (fingerprint `d6db87f0b9f2`), code `7af0773`, uncertain nights: `drop`.

Model choice, calibration and alert thresholds use training-season cross-validation only. The test season (Nov 2025 – Feb 2026) is scored once.

## Tonight (issued 3pm the same day)

Training rows: 2590 · test rows: 599 · **selected: E4_logistic** (lowest cross-validated Brier score)

| Experiment | CV Brier | CV CSI | Test Brier | Skill vs climatology | Test CSI | Hit rate | False alarms | Threshold |
|---|---|---|---|---|---|---|---|---|
| E1_persistence | 0.0717 | 0.46 | 0.1064 | +0.19 | 0.45 | 62% | 38% | 0.27 |
| E2_climatology | 0.0925 | 0.31 | 0.1308 | +0.00 | 0.29 | 68% | 66% | 0.22 |
| E3_weather_model | 0.1103 | 0.13 | 0.1546 | -0.18 | 0.14 | 71% | 85% | 0.10 |
| E4_logistic ✅ | 0.0550 | 0.57 | 0.0748 | +0.43 | 0.57 | 86% | 37% | 0.37 |
| E5_lightgbm | 0.0579 | 0.55 | 0.0718 | +0.45 | 0.54 | 90% | 43% | 0.33 |

Selected model by airport (test season):

| Airport | Nights | Fog nights | Brier | CSI | Hit rate | False alarms |
|---|---|---|---|---|---|---|
| OPFA | 120 | 20 | 0.086 | 0.53 | 95% | 46% |
| OPIS | 120 | 5 | 0.019 | 0.50 | 80% | 43% |
| OPLA | 120 | 19 | 0.071 | 0.57 | 89% | 39% |
| OPMT | 120 | 18 | 0.060 | 0.56 | 83% | 38% |
| OPST | 119 | 45 | 0.138 | 0.62 | 82% | 29% |

## Tomorrow night (issued 3pm the day before)

Training rows: 2590 · test rows: 599 · **selected: E4_logistic** (lowest cross-validated Brier score)

| Experiment | CV Brier | CV CSI | Test Brier | Skill vs climatology | Test CSI | Hit rate | False alarms | Threshold |
|---|---|---|---|---|---|---|---|---|
| E1_persistence | 0.0826 | 0.38 | 0.1243 | +0.05 | 0.35 | 50% | 47% | 0.44 |
| E2_climatology | 0.0925 | 0.31 | 0.1308 | +0.00 | 0.29 | 68% | 66% | 0.22 |
| E3_weather_model | 0.1103 | 0.13 | 0.1546 | -0.18 | 0.14 | 71% | 85% | 0.10 |
| E4_logistic ✅ | 0.0624 | 0.51 | 0.0844 | +0.35 | 0.54 | 84% | 40% | 0.42 |
| E5_lightgbm | 0.0671 | 0.48 | 0.0821 | +0.37 | 0.52 | 76% | 37% | 0.39 |

Selected model by airport (test season):

| Airport | Nights | Fog nights | Brier | CSI | Hit rate | False alarms |
|---|---|---|---|---|---|---|
| OPFA | 120 | 20 | 0.100 | 0.53 | 95% | 46% |
| OPIS | 120 | 5 | 0.036 | 0.12 | 20% | 75% |
| OPLA | 120 | 19 | 0.078 | 0.56 | 95% | 42% |
| OPMT | 120 | 18 | 0.067 | 0.58 | 83% | 35% |
| OPST | 119 | 45 | 0.142 | 0.57 | 82% | 35% |
