# Fog and visibility feasibility report
Generated 2026-11-27 22:51. Period 2022-10-01 to 2026-11-20. Fog night = minimum visibility below 200 m between 20:00 and 09:00 local time.

## Summary
| Check | Result | Detail |
|---|---|---|
| 1. Station coverage | PASS | 5 of 5 airports report >= 70% of night hours in 2025-26 (need 3): Lahore, Islamabad, Faisalabad, Multan, Sialkot |
| 2. Fog nights | PASS | 107 station-nights below 200 m in 2025-26 (need 40); 107 below 200 m |
| 3. Matches reported closures | PASS | 3 of 3 reported motorway closures show fog at a nearby airport |
| 4. ML beats baselines | PASS | h=1: Brier 0.077 vs best baseline 0.110; CSI 0.53 vs 0.45; h=2: Brier 0.094 vs best baseline 0.110; CSI 0.51 vs 0.39 |

## 1. Station coverage (share of night hours with a visibility report)
| station   | city       | corridor                      |   reports |   night coverage 2022-23 |   night coverage 2023-24 |   night coverage 2024-25 |   night coverage 2025-26 |   night coverage 2026-27 so far |
|:----------|:-----------|:------------------------------|----------:|-------------------------:|-------------------------:|-------------------------:|-------------------------:|--------------------------------:|
| OPLA      | Lahore     | M-2 / M-3 / M-11 (Lahore end) |     72713 |                     1    |                     1    |                     1    |                        1 |                            0.98 |
| OPIS      | Islamabad  | M-2 (Islamabad end)           |     70689 |                     0.99 |                     0.99 |                     0.98 |                        1 |                            0.98 |
| OPFA      | Faisalabad | M-3 / M-4                     |     41047 |                     0.75 |                     0.64 |                     0.7  |                        1 |                            0.98 |
| OPMT      | Multan     | M-4 / M-5                     |     65473 |                     0.98 |                     0.98 |                     0.97 |                        1 |                            0.98 |
| OPST      | Sialkot    | M-11 (Sialkot end)            |     50199 |                     0.99 |                     0.99 |                     0.99 |                        1 |                            0.98 |

## 2. Fog nights per station and season
| station   | city       | season         |   nights_with_data |   fog nights (<200 m) |   dense fog nights (<200 m) |
|:----------|:-----------|:---------------|-------------------:|----------------------:|----------------------------:|
| OPLA      | Lahore     | 2022-23        |                120 |                    19 |                          19 |
| OPLA      | Lahore     | 2023-24        |                121 |                    20 |                          20 |
| OPLA      | Lahore     | 2024-25        |                120 |                    25 |                          25 |
| OPLA      | Lahore     | 2025-26        |                120 |                    19 |                          19 |
| OPLA      | Lahore     | 2026-27 so far |                 20 |                     0 |                           0 |
| OPIS      | Islamabad  | 2022-23        |                120 |                     2 |                           2 |
| OPIS      | Islamabad  | 2023-24        |                120 |                    15 |                          15 |
| OPIS      | Islamabad  | 2024-25        |                118 |                     0 |                           0 |
| OPIS      | Islamabad  | 2025-26        |                120 |                     5 |                           5 |
| OPIS      | Islamabad  | 2026-27 so far |                 20 |                     0 |                           0 |
| OPFA      | Faisalabad | 2022-23        |                119 |                    20 |                          20 |
| OPFA      | Faisalabad | 2023-24        |                116 |                    24 |                          24 |
| OPFA      | Faisalabad | 2024-25        |                115 |                    22 |                          22 |
| OPFA      | Faisalabad | 2025-26        |                120 |                    20 |                          20 |
| OPFA      | Faisalabad | 2026-27 so far |                 20 |                     0 |                           0 |
| OPMT      | Multan     | 2022-23        |                120 |                    15 |                          15 |
| OPMT      | Multan     | 2023-24        |                121 |                    25 |                          25 |
| OPMT      | Multan     | 2024-25        |                120 |                    25 |                          25 |
| OPMT      | Multan     | 2025-26        |                120 |                    18 |                          18 |
| OPMT      | Multan     | 2026-27 so far |                 20 |                     0 |                           0 |
| OPST      | Sialkot    | 2022-23        |                120 |                    33 |                          33 |
| OPST      | Sialkot    | 2023-24        |                121 |                    47 |                          47 |
| OPST      | Sialkot    | 2024-25        |                120 |                    25 |                          25 |
| OPST      | Sialkot    | 2025-26        |                120 |                    45 |                          45 |
| OPST      | Sialkot    | 2026-27 so far |                 20 |                     0 |                           0 |

## 3. Reported motorway closures vs. airport visibility (that night or the night before)
| reported   | report                                                           | Lahore   | Islamabad   | Faisalabad   | Multan   | Sialkot   | fog seen   |
|:-----------|:-----------------------------------------------------------------|:---------|:------------|:-------------|:---------|:----------|:-----------|
| 2025-12-20 | Arab News: M-2 and M-11 sections closed Saturday night           | 48 m     | 1593 m      | 402 m        | 499 m    | 16 m      | yes        |
| 2025-12-31 | Daily Times: M-2, M-3, M-4 closed; M-11 closed to heavy vehicles | 354 m    | 402 m       | 306 m        | 193 m    | 48 m      | yes        |
| 2026-01-06 | Dawn: M-4 and M-11 closed around 8pm                             | 805 m    | 48 m        | 48 m         | 16 m     | 48 m      | yes        |

## 4. Back-test on 2025-26 (all stations pooled)
Weather inputs: historical forecasts. Horizon 1 = tonight, issued 15:00 the same day; horizon 2 = tomorrow night. CSI = hits / (hits + misses + false alarms), the standard score for fog forecasts.

|   horizon_nights | model                            |   alert_threshold |   Brier |   hit_rate |   false_alarm_ratio |   CSI |   n_nights |   n_fog_nights |
|-----------------:|:---------------------------------|------------------:|--------:|-----------:|--------------------:|------:|-----------:|---------------:|
|                1 | Persistence (same as last night) |              0.5  |   0.137 |      0.617 |               0.383 | 0.446 |        600 |            107 |
|                1 | Climatology (usual for the week) |              0.25 |   0.11  |      0.701 |               0.534 | 0.389 |        600 |            107 |
|                1 | Weather model visibility         |              0.5  |   0.14  |      0.477 |               0.354 | 0.378 |        600 |            107 |
|                1 | LightGBM (observations only)     |              0.35 |   0.083 |      0.72  |               0.342 | 0.524 |        600 |            107 |
|                1 | LightGBM + weather forecast      |              0.1  |   0.077 |      0.832 |               0.403 | 0.533 |        600 |            107 |
|                2 | Persistence (same as last night) |              0.5  |   0.173 |      0.514 |               0.486 | 0.346 |        600 |            107 |
|                2 | Climatology (usual for the week) |              0.25 |   0.11  |      0.701 |               0.534 | 0.389 |        600 |            107 |
|                2 | Weather model visibility         |              0.5  |   0.14  |      0.477 |               0.354 | 0.378 |        600 |            107 |
|                2 | LightGBM (observations only)     |              0.3  |   0.108 |      0.598 |               0.453 | 0.4   |        600 |            107 |
|                2 | LightGBM + weather forecast      |              0.1  |   0.094 |      0.869 |               0.443 | 0.514 |        600 |            107 |
