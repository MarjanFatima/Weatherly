# Monitoring: Prometheus and Grafana

One Grafana dashboard shows whether Clear Rasta is **up**, whether its **data is fresh**, whether the **model is still good** and how much **money it saves**. Prometheus collects the numbers every 30 seconds from the API's `/metrics` page and raises alerts.

```
API /metrics ──(every 30 s)──► Prometheus ──► Grafana dashboard "Clear Rasta"
   ├─ requests, response times, errors, advice given, model version   (from the API itself)
   └─ data age, live skill, PKR saved, drift, model age, retraining   (backend/ml_metrics.py reads
                                                                         data/validated and data/feedback)
```

## Run it on your laptop

You need **Docker Desktop** (free) installed and running.
```bash
uvicorn backend.main:app --port 8010                       # terminal 1: the API
docker compose -f monitoring/docker-compose.yml up -d      # terminal 2: Prometheus + Grafana
```

| Open | What |
|---|---|
| http://127.0.0.1:3000 | **Grafana.** Log in as `admin` / `smogready` (set your own with `GRAFANA_PASSWORD`). The Clear Rasta dashboard opens as the home page |
| http://127.0.0.1:9090 | **Prometheus.** Check **Status → Targets** (`smogready-api` should be **UP**) and **Alerts** |

Stop it with `docker compose -f monitoring/docker-compose.yml down`. If port 3000 or 9090 is taken, change the left-hand number in `ports:` (e.g. `"3001:3000"`).

**The panels fill as the system runs.** Request numbers appear as soon as anyone uses the API. The model and business panels come from the morning feedback check: run `python -m pipelines.feedback morning` once, or let Prefect run it at 10:30.

## The dashboard

| Row | Panels |
|---|---|
| **Service right now** | API up/down · requests per minute · response time (95%) · failed requests · time since the last 3pm forecast · model version in use |
| **Forecasts and advice** | Fog chance served per motorway section (red line = 29% hold threshold) · advice given in the last 24 h |
| **Model quality (last 30 days)** | Skill vs climatology (line at +0.10, the retrain trigger) · Brier, live vs test winter · hold-advice CSI · nights scored |
| **Business value (last 30 days)** | PKR saved vs always sending · cost with Clear Rasta vs always sending · holds / unnecessary holds / times stuck |
| **Data and MLOps** | Hours since the newest report per airport · input drift (PSI) per input · model age · retraining decisions (promoted / rejected / rolled back) |

The dashboard is built by `monitoring/grafana/build_dashboard.py`. Edit the panels there, run it, and restart Grafana.

## Alerts (`monitoring/prometheus/alerts.yml`)

| Alert | Fires when | Severity |
|---|---|---|
| ApiDown | `/metrics` unreachable for 2 min | critical |
| ApiErrors | More than 5% of requests fail for 5 min | critical |
| ForecastMissing | The 3pm forecast is more than 25.5 h old | critical |
| ApiSlow | 95% of requests take over 2 s for 10 min | warning |
| AirportDataStale | No new report from an airport for more than 3 h | warning |
| IngestFailing | A download source keeps failing for 1 h | warning |
| MorningCheckMissing | The feedback check hasn't run for 2 days | warning |
| ModelSkillLow | Live skill below +0.10 (with 60+ scored nights) | warning |
| RetrainRecommended | The morning check asks for a retrain | info |
| InputDrift | Inputs differ from the same months of training | info |

Alerts show in Prometheus (**Alerts**) and are reflected on the dashboard. Sending them by email or Slack (Alertmanager) can be added on the server.

**Tested:**
- `promtool` accepts the config and all 10 rules.
- A real Prometheus scraped the running API. 17 of the 19 dashboard panels returned data. The other two were empty only because no drift or retraining decisions had happened yet; they show "none yet".
- `AirportDataStale` fired correctly on old data.
- Tests check that every metric used by the alerts and the dashboard exists in the API.

## On the server (deployment)

- **Add `prometheus` and `grafana`** to the main `docker-compose` next to the API, and change the scrape target to `api:8010`.
- **Keep Grafana and Prometheus private.** Only the dashboard and API should be public. Use a strong `GRAFANA_PASSWORD`.
- **Optional:** use Alertmanager to email or Slack the team when a critical alert fires.
