"""Builds grafana/dashboards/smogready.json. Edit panels here, then: python monitoring/grafana/build_dashboard.py"""
import json
from pathlib import Path

DS = {"type": "prometheus", "uid": "prometheus"}
panels, y = [], 0


def row(title):
    global y
    panels.append({"type": "row", "title": title, "collapsed": False, "gridPos": {"h": 1, "w": 24, "x": 0, "y": y},
                   "id": len(panels) + 1, "panels": []})
    y += 1


def panel(kind, title, targets, w, h, x, unit=None, thresholds=None, desc="", opts=None, defaults=None):
    t = [{"datasource": DS, "expr": e, "legendFormat": l, "refId": chr(65 + i), "instant": kind in ("stat", "bargauge")}
         for i, (e, l) in enumerate(targets)]
    fd = {"unit": unit} if unit else {}
    fd["noValue"] = "none yet"
    if thresholds:
        fd["thresholds"] = {"mode": "absolute", "steps": [{"color": c, "value": v} for v, c in thresholds]}
        fd["color"] = {"mode": "thresholds"}
    fd.update(defaults or {})
    p = {"type": kind, "title": title, "description": desc, "datasource": DS, "targets": t,
         "gridPos": {"h": h, "w": w, "x": x, "y": y}, "id": len(panels) + 1,
         "fieldConfig": {"defaults": fd, "overrides": []}, "options": opts or {}}
    panels.append(p)


GOOD_BAD = [(None, "red"), (1, "green")]
# --- row 1 ----------------------------------------------------------------------------------------
row("Service right now")
panel("stat", "API up", [('up{job="smogready-api"}', "")], 4, 4, 0, thresholds=GOOD_BAD,
      defaults={"mappings": [{"type": "value", "options": {"0": {"text": "DOWN"}, "1": {"text": "UP"}}}]})
panel("stat", "Requests per minute", [("sum(rate(smogready_requests_total[5m])) * 60", "")], 4, 4, 4, unit="short")
panel("stat", "Response time (95%)", [("histogram_quantile(0.95, sum by (le) (rate(smogready_request_seconds_bucket[5m])))", "")],
      4, 4, 8, unit="s", thresholds=[(None, "green"), (1, "orange"), (2, "red")])
panel("stat", "Failed requests", [('(sum(rate(smogready_requests_total{status=~"5.."}[5m])) or vector(0)) / clamp_min(sum(rate(smogready_requests_total[5m])), 1e-9)', "")],
      4, 4, 12, unit="percentunit", thresholds=[(None, "green"), (0.01, "orange"), (0.05, "red")])
panel("stat", "Since the last 3pm forecast", [('time() - smogready_last_run_timestamp_seconds{task="forecast"}', "")],
      4, 4, 16, unit="s", thresholds=[(None, "green"), (86400, "orange"), (91800, "red")],
      desc="Should stay under ~24 hours. Red: today's forecast did not run.")
panel("stat", "Model in use", [("smogready_model_info", "{{horizon}}: v{{version}} {{experiment}}")], 4, 4, 20,
      opts={"textMode": "name", "colorMode": "none", "reduceOptions": {"calcs": ["lastNotNull"]}})
y += 4
# --- row 2 ----------------------------------------------------------------------------------------
row("Forecasts and advice")
panel("timeseries", "Fog chance served per motorway section", [("smogready_corridor_fog_probability", "{{corridor}} ({{horizon}})")],
      16, 8, 0, unit="percentunit", thresholds=[(None, "green"), (0.286, "red")],
      desc="Above the red line (29%) the advice is HOLD or reroute.",
      defaults={"min": 0, "max": 1, "custom": {"thresholdsStyle": {"mode": "line"}}})
panel("bargauge", "Advice given (last 24 h)", [("sum by (advice) (increase(smogready_advice_total[24h]))", "{{advice}}")],
      8, 8, 16, unit="short", opts={"orientation": "horizontal"})
y += 8
# --- row 3 ----------------------------------------------------------------------------------------
row("Model quality (live, last 30 days)")
panel("timeseries", "Skill vs climatology", [("smogready_live_skill", "{{horizon}}")], 8, 8, 0,
      thresholds=[(None, "red"), (0.10, "green")], desc="Above 0 = better than the usual fog rate. Below +0.10 triggers retraining.",
      defaults={"custom": {"thresholdsStyle": {"mode": "line"}}})
panel("timeseries", "Brier score (dashed: test winter)", [("smogready_live_brier", "live {{horizon}}"),
                                                          ("smogready_live_baseline_brier", "test winter {{horizon}}")],
      8, 8, 8, desc="Lower is better. Naturally higher in foggy months.")
panel("stat", "Hold advice CSI", [("smogready_live_csi", "{{horizon}}")], 4, 8, 16, unit="percentunit",
      thresholds=[(None, "red"), (0.3, "orange"), (0.45, "green")])
panel("stat", "Scored airport-nights", [("smogready_live_scored_nights", "{{horizon}}")], 4, 8, 20, unit="short")
y += 8
# --- row 4 ----------------------------------------------------------------------------------------
row("Business value (last 30 days)")
panel("stat", "PKR saved vs always sending", [('smogready_scorecard_pkr{kind="saved"}', "")], 8, 5, 0,
      unit="currencyPKR", thresholds=[(None, "red"), (0, "green")], defaults={"decimals": 0})
panel("bargauge", "Cost of fog: Clear Rasta vs always sending", [('smogready_scorecard_pkr{kind="cost_smogready"}', "With Clear Rasta"),
                                                               ('smogready_scorecard_pkr{kind="cost_always_send"}', "Always send")],
      8, 5, 8, unit="currencyPKR", opts={"orientation": "horizontal"}, defaults={"decimals": 0})
panel("stat", "Motorway-nights", [("smogready_scorecard_count", "{{kind}}")], 8, 5, 16, unit="short",
      opts={"colorMode": "none"})
y += 5
# --- row 5 ----------------------------------------------------------------------------------------
row("Data and MLOps")
panel("bargauge", "Hours since newest airport report", [("smogready_data_age_hours", "{{station}}")], 8, 7, 0,
      unit="h", thresholds=[(None, "green"), (2, "orange"), (3, "red")], opts={"orientation": "horizontal"},
      defaults={"decimals": 1})
panel("bargauge", "Input drift (PSI vs same months of training)", [("smogready_drift_psi", "{{feature}}")], 8, 7, 8,
      thresholds=[(None, "green"), (0.1, "orange"), (0.25, "red")], opts={"orientation": "horizontal"},
      desc="Above 0.25 = real shift. A warning for people; retraining follows skill or the schedule.", defaults={"decimals": 2})
panel("stat", "Model age (days)", [("smogready_model_age_days", "")], 4, 7, 16,
      thresholds=[(None, "green"), (45, "orange"), (60, "red")], desc="Retrained when over 60 days in the fog season.")
panel("stat", "Retraining decisions", [("smogready_model_decisions_total", "{{action}}"),
                                       ("smogready_retrain_recommended", "retrain recommended")], 4, 7, 20,
      opts={"colorMode": "none"})
y += 7

dash = {"uid": "smogready", "title": "Clear Rasta", "tags": ["smogready"], "timezone": "Asia/Karachi",
        "schemaVersion": 41, "version": 1, "refresh": "30s", "time": {"from": "now-24h", "to": "now"},
        "panels": panels, "templating": {"list": []}, "annotations": {"list": []}, "editable": True}
out = Path(__file__).parent / "dashboards" / "smogready.json"
out.write_text(json.dumps(dash, indent=2), encoding="utf-8")
print(f"wrote {out} ({len(panels)} panels)")
