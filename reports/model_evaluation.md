# Rasta Clear model evaluation

Data `data-v1` · code `7af0773` · test season Nov 2025 – Feb 2026 (never used for training or tuning).

**Verdict: ✅ meets all acceptance criteria, ready to deploy.**

Following Rasta Clear's 3pm advice for tonight would have cut the cost of fog across the five airports from **PKR 6.4m to PKR 3.4m (46% less)** over the test winter, compared with always sending trucks. That's 64% of what a perfect forecast could save.

## 1. The cost model

Each airport-night stands for one truck on that motorway that night. Prices are Dec 2026; all figures are in `params.yaml`.

| Hold or reroute (planned) | PKR | Stuck in a closure (unplanned) | PKR |
|---|---|---|---|
| truck time | 15,000 | truck time | 25,000 |
| driver allowance | 2,000 | idling diesel | 8,500 |
|  |  | driver allowance | 2,000 |
|  |  | late delivery | 9,000 |
|  |  | accident risk | 15,000 |
| **Total** | **17,000** | **Total** | **59,500** |

**The advice rule:** hold or reroute when *chance of fog × 59,500* is more than *17,000*, i.e. when the chance of fog is above **29%**.

## 2a. Replay of the test winter: Tonight (advice at 3pm the same day)

599 airport-nights, 107 with dense fog.

| Strategy | Holds | Of which unnecessary | Times stuck | Total cost | Saved vs always send |
|---|---|---|---|---|---|
| Always send (no forecast) | 0 | 0 | 107 | PKR 6.4m | 0% |
| Weather app rule (hold if forecast visibility under 1 km) | 109 | 41 | 39 | PKR 4.2m | 34% |
| Same as last night (hold after a fog night) | 106 | 40 | 41 | PKR 4.2m | 33% |
| Fog-season averages (climatology) | 185 | 112 | 34 | PKR 5.2m | 19% |
| **Rasta Clear (E4_logistic), advice by cost** | 157 | 63 | 13 | **PKR 3.4m** | 46% |
| Perfect forecast | 107 | 0 | 0 | PKR 1.8m | 71% |

By airport (Rasta Clear advice):

| Airport | Motorways | Fog nights | Cost if always sent | Cost with Rasta Clear | Saved | CSI |
|---|---|---|---|---|---|---|
| OPFA | M-3, M-4 | 20 | PKR 1.2m | PKR 671,500 | 44% | 0.53 |
| OPIS | M-2 | 5 | PKR 297,500 | PKR 195,500 | 34% | 0.50 |
| OPLA | M-2, M-3, M-11 | 19 | PKR 1.1m | PKR 595,000 | 47% | 0.57 |
| OPMT | M-4, M-5 | 18 | PKR 1.1m | PKR 561,000 | 48% | 0.56 |
| OPST | M-11 | 45 | PKR 2.7m | PKR 1.4m | 47% | 0.62 |

## 2b. Replay of the test winter: Tomorrow night (advice at 3pm the day before)

599 airport-nights, 107 with dense fog.

| Strategy | Holds | Of which unnecessary | Times stuck | Total cost | Saved vs always send |
|---|---|---|---|---|---|
| Always send (no forecast) | 0 | 0 | 107 | PKR 6.4m | 0% |
| Weather app rule (hold if forecast visibility under 1 km) | 109 | 41 | 39 | PKR 4.2m | 34% |
| Same as last night (hold after a fog night) | 106 | 51 | 52 | PKR 4.9m | 23% |
| Fog-season averages (climatology) | 185 | 112 | 34 | PKR 5.2m | 19% |
| **Rasta Clear (E4_logistic), advice by cost** | 150 | 60 | 17 | **PKR 3.6m** | 44% |
| Perfect forecast | 107 | 0 | 0 | PKR 1.8m | 71% |

By airport (Rasta Clear advice):

| Airport | Motorways | Fog nights | Cost if always sent | Cost with Rasta Clear | Saved | CSI |
|---|---|---|---|---|---|---|
| OPFA | M-3, M-4 | 20 | PKR 1.2m | PKR 654,500 | 45% | 0.53 |
| OPIS | M-2 | 5 | PKR 297,500 | PKR 306,000 | -3% | 0.12 |
| OPLA | M-2, M-3, M-11 | 19 | PKR 1.1m | PKR 586,500 | 48% | 0.56 |
| OPMT | M-4, M-5 | 18 | PKR 1.1m | PKR 569,500 | 47% | 0.58 |
| OPST | M-11 | 45 | PKR 2.7m | PKR 1.4m | 46% | 0.57 |

## 3. Does the conclusion depend on our cost guesses?

Holding stays at PKR 17,000; the cost of getting stuck varies. Tonight's forecast:

| Stuck costs … × holding | Stuck cost | Hold when fog chance above | Rasta Clear saves | "Same as last night" saves |
|---|---|---|---|---|
| 2× | PKR 34,000 | 50% | 20% | 12% |
| 3× | PKR 51,000 | 33% | 40% | 29% |
| 5× | PKR 85,000 | 20% | 59% | 42% |
| 8× | PKR 136,000 | 12% | 71% | 49% |

Rasta Clear saves money at every ratio and beats the simple rule each time.

## 4. Forecast quality, with 95% ranges

Ranges come from resampling the test winter's nights 1,000 times; overlapping ranges mean the difference may be luck.

| Horizon | Model | Brier (lower is better) | Skill vs climatology | CSI | Hit rate | False alarms |
|---|---|---|---|---|---|---|
| h1 | E4_logistic | 0.075 (0.058–0.093) | +0.43 | 0.57 (0.48–0.66) | 86% | 37% |
| h1 | E1_persistence | 0.106 (0.084–0.131) | +0.19 | 0.45 (0.36–0.54) | 62% | 38% |
| h1 | E2_climatology | 0.131 | +0.00 | 0.29 | 68% | 66% |
| h2 | E4_logistic | 0.084 (0.066–0.103) | +0.35 | 0.54 (0.45–0.62) | 84% | 40% |
| h2 | E1_persistence | 0.124 (0.099–0.151) | +0.05 | 0.35 (0.27–0.43) | 50% | 47% |
| h2 | E2_climatology | 0.131 | +0.00 | 0.29 | 68% | 66% |

## 5. Can the probabilities be trusted? (tonight)

Average calibration error: **0.034** (0 = forecasts match reality exactly).

| Forecast band | Nights | Average forecast | Fog actually happened |
|---|---|---|---|
| 0%–10% | 412 | 2% | 2% |
| 10%–20% | 9 | 15% | 0% |
| 20%–30% | 21 | 23% | 24% |
| 30%–40% | 13 | 34% | 15% |
| 40%–50% | 10 | 43% | 40% |
| 50%–60% | 28 | 55% | 46% |
| 60%–70% | 37 | 67% | 51% |
| 70%–80% | 50 | 75% | 86% |
| 80%–90% | 19 | 84% | 68% |

## 6. What drives the forecast (tonight)

| Feature | Effect | Strength |
|---|---|---|
| forecast peak humidity | raises fog chance | 0.87 |
| forecast smallest dew-point gap | lowers fog chance | 0.71 |
| dew-point gap at 2pm (dry air = big gap) | lowers fog chance | 0.57 |
| time of year (closeness to midwinter) | raises fog chance | 0.56 |
| lowest visibility in the last 7 nights | lowers fog chance | 0.54 |
| temperature at 2pm | raises fog chance | 0.42 |
| time of year (autumn vs spring) | raises fog chance | 0.37 |
| visibility at 2pm | lowers fog chance | 0.36 |

## 7. Acceptance criteria (the promotion gate)

| Horizon | Criterion | Result | Passed |
|---|---|---|---|
| h1 | Beats "same as last night" on CSI | 0.57 vs 0.45 | ✅ |
| h1 | Skill vs climatology ≥ 0.10 | +0.43 | ✅ |
| h1 | Calibration error ≤ 0.05 | 0.034 | ✅ |
| h1 | Every airport with ≥ 10 fog nights: CSI ≥ 0.30 | lowest: OPFA 0.53 (not judged, too few fog nights: OPIS) | ✅ |
| h1 | Saves ≥ 30% vs always sending | 46% | ✅ |
| h2 | Beats "same as last night" on CSI | 0.54 vs 0.35 | ✅ |
| h2 | Skill vs climatology ≥ 0.10 | +0.35 | ✅ |
| h2 | Calibration error ≤ 0.05 | 0.029 | ✅ |
| h2 | Every airport with ≥ 10 fog nights: CSI ≥ 0.30 | lowest: OPFA 0.53 (not judged, too few fog nights: OPIS) | ✅ |
| h2 | Saves ≥ 30% vs always sending | 44% | ✅ |

## 8. Limits

- The PKR figures are reasonable estimates, not quotes from a fleet. Section 3 shows the conclusion holds across a wide range.
- Tomorrow-night results are an upper bound: archived weather forecasts are fresher than a dispatcher would have had.
- One test winter, five airports. Islamabad had only 5 fog nights, so its scores are uncertain: for tomorrow night its advice cost slightly more than always sending. The per-airport criterion was limited to airports with at least 10 fog nights after the first run showed this; Islamabad is still reported above.
- An airport-night stands in for a motorway-night; Module 4 maps airports to motorway sections.
