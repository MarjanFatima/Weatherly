# Clear Rasta — Module 1: Data ingestion and validation

Module 1 turns public data into a checked, versioned hourly dataset that the rest of Clear Rasta reads:

```
Sources ──► Ingest ──► Raw store ──► Validate ──► Validated data + report ──► Module 2 (features)
IEM METAR   backfill /   data/raw/    Pandera      data/validated/
Open-Meteo  incremental  (DVC)        schemas +    reports/validation_latest.md
CAMS                                   rules
```

## What is in this folder

```
data/registry/stations.csv   airports, coordinates, motorway corridors, active flag
ml/config.py                 sources, paths and every validation threshold in one place
ml/ingestion/
  http.py                    GET with retries for rate limits and server errors
  metar.py                   airport reports from the Iowa Environmental Mesonet (no key)
  openmeteo.py               archived + live weather forecasts, CAMS PM2.5 (no key)
  storage.py                 raw CSV store with de-duplication; data fingerprint
  state.py                   last success / last error per source and airport (freshness)
ml/validation/
  schemas.py                 Pandera schemas: raw structure and the two output contracts
  rules.py                   data-quality rules (ranges, duplicates, jumps, stuck readings, coverage…)
  report.py                  JSON + Markdown validation report
pipelines/
  import_snapshot.py         load the feasibility download as snapshot v1
  ingest.py                  backfill a date range, or fetch what is new
  validate.py                run all checks, write validated data and the report
  flows.py                   Prefect schedules: hourly reports, daily forecasts
tests/                       16 tests (pytest), no network needed
```

## Setup (once)

```bash
python3 -m venv venv
source venv/bin/activate            # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

Run every command from this folder (the repository root).

## Quick start: from the feasibility snapshot (about 1 minute)

```bash
python -m pipelines.import_snapshot path/to/visibility_out/cache
python -m pipelines.validate --as-of latest
pytest -q
```

`--as-of latest` checks coverage up to the newest data in the snapshot. Without it, validation
checks coverage up to *now*, which fails for an old snapshot (by design: stale data must stop the pipeline).

## Getting new data

```bash
# everything for a date range (polite to the archive: one airport-year per request, 3 s apart)
python -m pipelines.ingest backfill --start 2026-11-20 --end 2026-12-02

# what is new since the last run: reports with a 48 h overlap, today's forecast issue, recent CAMS
python -m pipelines.ingest incremental
python -m pipelines.validate
```

A failing source or airport is recorded in `data/state/ingest_state.json` and the run carries on;
validation then reports it as stale. To try Sargodha, set `active` to `true` for `OPSR` in
`data/registry/stations.csv` and run a backfill for it alone (`--stations OPSR`).

## Scheduling (Prefect)

```bash
python -m pipelines.flows run-hourly   # run once now
python -m pipelines.flows run-daily
python -m pipelines.flows serve        # stay running; triggers on schedule
```

| Flow | When (Pakistan time) | Does |
|---|---|---|
| `hourly_ingest` | :10 every hour | new airport reports → validation |
| `daily_inputs` | 14:30 daily | live forecast + CAMS → validation (ready for the 3pm forecast) |

Both stop with an error if validation has a critical failure, so later steps never run on bad data.

## Versioning with DVC

```bash
pip install "dvc[s3]"
dvc init
dvc add data/raw data/validated          # creates data/raw.dvc, data/validated.dvc
git add data/*.dvc data/.gitignore .dvc
git commit -m "Data snapshot v1 (feasibility download, validated)"
git tag data-v1
dvc remote add -d storage s3://<your-bucket>/smogready-dvc
dvc push
```

Each time new data is ingested and validated: `dvc add data/raw data/validated`, commit, tag `data-v2`,
`dvc push`. Teammates get the same data with `git pull && dvc pull`. Log the tag (and the report's
data fingerprint) with every MLflow run, so each model can be traced to the exact data it was trained on.

## Output contract (what Module 2 reads)

`data/validated/metar_hourly.csv` — one row per airport per local hour:

| Column | Meaning |
|---|---|
| `station` | airport code (OPLA, OPIS, OPFA, OPMT, OPST) |
| `timestamp_local` | start of the hour, Pakistan time, e.g. `2025-12-18T05:00:00+05:00` |
| `visibility_m` | lowest visibility reported in the hour, metres |
| `temp_c`, `dewpoint_c` | °C (hourly mean) |
| `rh` | relative humidity, % |
| `wind_kt` | wind speed, knots |
| `n_reports` | reports in the hour (1 or 2; specials add more) |
| `wx_codes` | weather codes seen in the hour (FG fog, BR mist, HZ haze, FU smoke) |
| `quality_flag` | `ok`, or flags such as `visibility_jump`, `dewpoint_above_temp`, `missing_visibility` |

`data/validated/forecast_hourly.csv` — archived forecasts + CAMS per airport and hour:
`fc_temp_c, fc_rh, fc_dewpoint_c, fc_wind_kmh, fc_cloud_pct, fc_visibility_m, pm25`.

`data/validated/night_coverage.csv` — one row per airport-night (night = 20:00 to 08:59, labelled with
the date it starts): `hours_reported`, `peak_hours_reported` (02:00–06:59), `min_visibility_m`, `labelable`.

All three files are checked against Pandera schemas before they are written; if a contract check
fails, the file is not overwritten and the run fails.

## Checks

| Check | Severity | What happens |
|---|---|---|
| Raw structure (columns, types, known airport) | critical | airport skipped, run fails |
| No raw data for an active airport | critical | run fails |
| Coverage in the last 7 days < 50% | critical | run fails |
| Output contracts (hourly, forecast) | critical | file not written, run fails |
| Coverage in the last 7 days < 90% | warning | reported |
| Values outside physical ranges | warning | set to missing, row flagged |
| Dew point above temperature (+1 °C) | warning | dew point and humidity set to missing, flagged |
| Duplicate reports | warning | removed |
| Visibility jump > 5 km within an hour | info | flagged, kept |
| 24+ identical reports < 1 km with no fog code | warning | flagged as `stuck_suspect` (runs with FG/BR are accepted as real fog) |
| Nights with < 6 reported hours | warning | `labelable = false` |
| Peak fog hours (02–06) missing on > 10% of nights | warning | reported; use `peak_hours_reported` in Module 2 |
| Reporting interval changed between seasons | warning | reported |
| Forecast gaps, nulls, ranges | warning | reported / set to missing |
| Live forecast covers < 48 future hours | warning | reported |
| Source not refreshed (METAR > 3 h, forecasts > 30 h) | warning | reported with the last error |

Thresholds live in `ml/config.py`.

## Result on snapshot v1

`python -m pipelines.validate --as-of latest` on the feasibility download (Oct 2022 – Nov 2026):
**WARN — 154 pass, 8 warn, 0 fail.** 175,539 hourly rows; 7,565 airport-nights, 7,520 labelable;
181,440 forecast rows (no gaps). Findings:

- Very few bad values: 8 wind readings out of range, 1 impossible dew point, 57 hours with no visibility.
- All long runs of identical low visibility (Lahore 179, Sialkot 220, Islamabad 108, Multan 31 reports)
  carry FG/BR codes, so they are genuine persistent fog, not stuck sensors.
- Faisalabad and Sialkot changed from hourly to half-hourly reports in 2025-26. Use
  `--hourly-rule first` to compare seasons at equal frequency.
- **Faisalabad: 41.6% of labelled fog-season nights miss two or more of the peak fog hours (02:00–06:59).**
  Fog there may be under-counted. Module 2 should treat a "no fog" Faisalabad night with
  `peak_hours_reported < 4` as uncertain (exclude it from training, or give it a lower weight).

Full report: `reports/validation_latest.md`.

## Handover to Module 2

Read the three validated files above; never read `data/raw/` directly. Build nightly features from
`metar_hourly.csv` + `forecast_hourly.csv`, take the label from `night_coverage.csv`
(`min_visibility_m <= 200` where `labelable` is true), and remember that visibility comes in fixed
steps (…, 145, 193, 306 m…), so "under 200 m" means "200 m or less".

## Troubleshooting

- `503 Service Unavailable` from the archive: it is busy or rate-limiting; the client retries. Re-run later.
- `HTTP 400` naming `visibility`: the forecast source lacks it for that period; ingestion retries without it.
- Validation fails on `recent_coverage` right after importing an old snapshot: add `--as-of latest`,
  or run `python -m pipelines.ingest incremental` first.
