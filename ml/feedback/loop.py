"""The MLOps feedback loop: forecast -> wait for reality -> score -> watch for drift -> decide.

Daily cycle (Pakistan time):
  15:05  record_forecast(day)   save every forecast, its inputs and the advice given (append-only logs)
  10:30  score(as_of)           last night is complete: join forecasts with what actually happened
         monitor(as_of)         rolling live performance, PKR scorecard, input drift, model age
                                -> decision: keep the model, or retrain (see ml/feedback/retrain.py)

Logs live in data/feedback/ (one CSV each): predictions, inputs, advice, scored, monitoring, promotions.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from ml.config import FOG_SEASON_MONTHS, ROOT, paths
from ml.evaluation import metrics
from ml.evaluation.business import HOLD
from ml.features.builder import FEATURES
from ml.features.labels import build_labels

LOGS = ("predictions", "inputs", "advice", "scored", "monitoring", "promotions")


_SUBDIR = "feedback"


def use_folder(name: str) -> None:
    """Switch where the logs go (replay uses data/feedback_replay so live logs stay clean)."""
    global _SUBDIR
    _SUBDIR = name


def feedback_dir() -> Path:
    d = paths().data / _SUBDIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def read_log(name: str) -> pd.DataFrame:
    f = feedback_dir() / f"{name}.csv"
    return pd.read_csv(f) if f.exists() and f.stat().st_size else pd.DataFrame()


def append_log(name: str, rows: pd.DataFrame, keys: list[str] | None = None) -> int:
    """Append rows; with keys, a re-run for the same day replaces its earlier rows instead of duplicating."""
    if rows is None or not len(rows):
        return 0
    old = read_log(name)
    if len(old) and keys:
        rows = rows.astype({k: str for k in keys})
        old = old.astype({k: str for k in keys})
        old = old.merge(rows[keys].drop_duplicates(), on=keys, how="left", indicator=True)
        old = old[old["_merge"] == "left_only"].drop(columns="_merge")
    out = pd.concat([old, rows], ignore_index=True) if len(old) else rows
    out.to_csv(feedback_dir() / f"{name}.csv", index=False)
    return len(rows)


def monitoring_params() -> dict:
    return yaml.safe_load((ROOT / "params.yaml").read_text(encoding="utf-8")).get("monitoring", {})


def _version(service, h) -> str:
    i = service.model_info.get(h, {})
    return str(i.get("version", i.get("file", "local")))


# --- 15:05: record the forecast ---------------------------------------------------------
def record_forecast(service, issue_date) -> dict:
    """Make today's forecasts with the loaded champion and save forecasts, inputs and advice."""
    day = pd.Timestamp(issue_date).date()
    st, src = service.stations(day)
    if not len(st):
        return {"issue_date": str(day), "data_source": src, "forecasts": 0}
    now = pd.Timestamp.now(tz="Asia/Karachi").isoformat(timespec="seconds")
    st = st.assign(issue_date=str(day), recorded_at=now, data_source=src,
                   model_version=[_version(service, int(h)) for h in st["horizon"]])
    st["night"] = pd.to_datetime(st["night"]).dt.strftime("%Y-%m-%d")
    keys = ["issue_date", "station", "horizon"]
    append_log("predictions", st[keys + ["night", "p_fog", "model", "model_version", "data_source", "recorded_at"]], keys)
    append_log("inputs", st[keys + ["night"] + FEATURES], keys)
    adv, _ = service.corridors_advice(day)
    a = pd.DataFrame([{"issue_date": str(day), "corridor": x["corridor"], "horizon": x["horizon"], "night": x["night"],
                       "p_fog": x["p_fog"], "advice": x["advice"], "driven_by": x["driven_by"],
                       "model_version": _version(service, x["horizon"])} for x in adv])
    append_log("advice", a, ["issue_date", "corridor", "horizon"])
    return {"issue_date": str(day), "data_source": src, "forecasts": int(len(st)),
            "holds": int((a["advice"] == HOLD).sum())}


# --- 10:30: score last night ---------------------------------------------------------------
def observed_labels() -> pd.DataFrame:
    """What actually happened each airport-night (Module 1's night coverage -> Module 2's labels)."""
    f = paths().validated / "night_coverage.csv"
    if f.exists():
        lab = build_labels(pd.read_csv(f))
    else:                                          # e.g. tests: fall back to the labels in the nightly dataset
        d = pd.read_csv(paths().data / "features" / "nightly_h1.csv", parse_dates=["night"])
        lab = d[["station", "night", "dense_fog", "label_status"]] if "label_status" in d else \
            d[["station", "night", "dense_fog"]].assign(label_status=np.where(d["dense_fog"] == 1, "fog", "no_fog"))
    lab = lab[lab["label_status"].isin(["fog", "no_fog"])]
    return lab.assign(night=pd.to_datetime(lab["night"]).dt.strftime("%Y-%m-%d"))[["station", "night", "dense_fog"]]


def score(as_of) -> dict:
    """Join forecasts with outcomes for nights that have ended (night N is known on the morning of N+1)."""
    preds = read_log("predictions")
    if not len(preds):
        return {"scored": 0}
    last_complete = (pd.Timestamp(as_of) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    preds = preds[preds["night"].astype(str) <= last_complete]
    done = read_log("scored")
    if len(done):
        key = ["issue_date", "station", "horizon"]
        preds = preds.astype({k: str for k in key}).merge(done[key].astype(str).drop_duplicates(), on=key,
                                                          how="left", indicator=True)
        preds = preds[preds["_merge"] == "left_only"].drop(columns="_merge")
    s = preds.merge(observed_labels(), on=["station", "night"], how="inner")
    n = append_log("scored", s.assign(scored_on=str(pd.Timestamp(as_of).date())), ["issue_date", "station", "horizon"])
    return {"scored": n, "up_to_night": last_complete}


# --- 10:30: monitor -------------------------------------------------------------------------
def psi(expected, actual, bins: int = 10) -> float:
    """Population stability index: 0 = same distribution; > 0.25 is usually treated as a real shift."""
    e = pd.Series(expected).dropna().to_numpy()
    a = pd.Series(actual).dropna().to_numpy()
    if len(e) < 20 or len(a) < 10:
        return float("nan")
    edges = np.unique(np.quantile(e, np.linspace(0, 1, bins + 1)))
    if len(edges) < 3:
        return float("nan")
    edges[0], edges[-1] = -np.inf, np.inf
    pe = np.histogram(e, edges)[0] / len(e) + 1e-4
    pa = np.histogram(a, edges)[0] / len(a) + 1e-4
    return float(np.sum((pa - pe) * np.log(pa / pe)))


def _climatology():
    """Usual fog rate per airport and month, from the training seasons: the reference for live skill."""
    from ml.models.experiments import Climatology
    f = paths().data / "features" / "nightly_h1.csv"
    if not f.exists():
        return None
    d = pd.read_csv(f, parse_dates=["night"])
    d = d[(d["split"] == "train") & d["use_for_training"]] if "split" in d else d
    return Climatology().fit(d, d["dense_fog"]) if len(d) else None


def baseline_brier() -> dict:
    """The champion's Brier score on the frozen test winter, from Module 3 (the bar live scores are held to)."""
    f = ROOT / "reports" / "model_metrics.json"
    if not f.exists():
        return {}
    m = json.loads(f.read_text(encoding="utf-8"))
    return {int(h[1:]): m[h][m[h]["selected"]]["test_brier"] for h in ("h1", "h2") if h in m}


def monitor(service, as_of, write: bool = True) -> dict:
    cfg = monitoring_params()
    window = int(cfg.get("window_days", 30))
    as_of = pd.Timestamp(as_of)
    start = (as_of - pd.Timedelta(days=window)).strftime("%Y-%m-%d")
    scored = read_log("scored")
    recent = scored[scored["night"].astype(str) >= start] if len(scored) else scored
    in_season = as_of.month in FOG_SEASON_MONTHS
    base = baseline_brier()
    clim = _climatology()
    min_skill = float(cfg.get("min_live_skill", 0.10))
    reasons, warnings, perf = [], [], {}

    for h in (1, 2):
        r = recent[recent["horizon"].astype(int) == h] if len(recent) else recent
        y, p = (r["dense_fog"].to_numpy(float), r["p_fog"].to_numpy(float)) if len(r) else (np.array([]), np.array([]))
        alert = p > service.costs.break_even
        s = metrics.alert_scores(y, alert) if len(r) else {}
        skill = None
        if len(r) and clim is not None:
            p_ref = clim.predict_proba(r.assign(night=pd.to_datetime(r["night"])))
            skill = metrics.bss(y, p, p_ref)
        perf[h] = {"scored": int(len(r)), "fog_nights": int(y.sum()) if len(r) else 0,
                   "brier": metrics.brier(y, p) if len(r) else None, "baseline_brier": base.get(h),
                   "skill_vs_climatology": skill, "csi": s.get("csi"), "hit_rate": s.get("pod"),
                   "false_alarms": s.get("far")}
        enough = len(r) >= int(cfg.get("min_scored", 60)) and perf[h]["fog_nights"] >= 3
        if enough and skill is not None and skill < min_skill:
            reasons.append(f"h{h} live skill vs climatology is {skill:+.2f} over the last {window} days "
                           f"(minimum {min_skill:+.2f})")

    # PKR scorecard on the motorway advice actually given (tonight's forecasts)
    adv = read_log("advice")
    scorecard = None
    if len(adv) and len(scored):
        a = adv[(adv["horizon"].astype(int) == 1) & adv["advice"].notna() & (adv["night"].astype(str) >= start)]
        outcome = observed_labels()
        rows = []
        for c in service.corridors:
            o = outcome[outcome["station"].isin(c.airports)].groupby("night")["dense_fog"].max()
            g = a[a["corridor"] == c.id].merge(o.rename("fog").reset_index(), on="night", how="inner")
            if len(g):
                rows.append(g)
        if rows:
            g = pd.concat(rows)
            ours = service.costs.replay(g["fog"], g["advice"].eq(HOLD))
            always = service.costs.replay(g["fog"], np.zeros(len(g), bool))
            scorecard = {"corridor_nights": int(len(g)), "fog_corridor_nights": int(g["fog"].sum()),
                         **{k: ours[k] for k in ("holds", "unnecessary_holds", "times_stuck")},
                         "cost_smogready_pkr": ours["cost_pkr"], "cost_always_send_pkr": always["cost_pkr"],
                         "saved_pkr": always["cost_pkr"] - ours["cost_pkr"]}

    # input drift: recent inputs vs the training data
    drift = {}
    inputs = read_log("inputs")
    if in_season and len(inputs):
        recent_in = inputs[(inputs["issue_date"].astype(str) >= start) & (inputs["horizon"].astype(int) == 1)]
        train = pd.read_csv(paths().data / "features" / "nightly_h1.csv", parse_dates=["night"])
        train = train[(train["split"] == "train")] if "split" in train else train
        months = pd.to_datetime(recent_in["night"]).dt.month.unique()
        train = train[train["night"].dt.month.isin(months)]          # like for like: same months, earlier years
        for f in cfg.get("psi_features", ["fc_rh_mean", "fc_dewpoint_dep_min_c", "fc_pm25_mean", "obs_rh"]):
            if f in recent_in and f in train:
                drift[f] = psi(train[f], recent_in[f])
        shifted = {f: v for f, v in drift.items() if pd.notna(v) and v > float(cfg.get("psi_alert", 0.25))}
        if len(shifted) >= int(cfg.get("psi_min_features", 2)):       # a warning for people, not a retrain trigger
            warnings.append("inputs differ from the same months in the training years: " +
                            ", ".join(f"{f} (PSI {v:.2f})" for f, v in shifted.items()) +
                            ". Check the data sources; retraining follows only if skill drops or on schedule.")

    # model age
    age = model_age_days(service, as_of)
    if age is not None and age > int(cfg.get("max_model_age_days", 60)) and in_season:
        reasons.append(f"scheduled: the model's training data ends {age} days ago (retrain every "
                       f"{cfg.get('max_model_age_days', 60)} days in the fog season)")

    out = {"as_of": str(as_of.date()), "window_days": window, "in_fog_season": in_season,
           "models": {str(h): _version(service, h) for h in (1, 2)}, "performance": perf, "scorecard": scorecard,
           "drift_psi": drift, "model_age_days": age, "retrain": bool(reasons), "reasons": reasons,
           "warnings": warnings}
    if write:
        flat = {"as_of": out["as_of"], "retrain": out["retrain"], "reasons": " | ".join(reasons),
                "warnings": " | ".join(warnings), "model_age_days": age,
                **{f"h{h}_{k}": v for h, d in perf.items() for k, v in d.items()},
                **{f"psi_{k}": v for k, v in drift.items()}, "model_h1": out["models"]["1"],
                "saved_pkr": (scorecard or {}).get("saved_pkr")}
        append_log("monitoring", pd.DataFrame([flat]), ["as_of"])
        write_report(out)
    return out


def model_age_days(service, as_of) -> int:
    """Days since the champion's training data ends (retrained models record train_end; the original: TRAIN_END)."""
    from ml.config import TRAIN_END
    end = service.models[1].info.get("train_end") or TRAIN_END
    return int((pd.Timestamp(as_of) - pd.Timestamp(end)).days)


def write_report(m: dict) -> None:
    v = lambda x: f"v{x}" if str(x).isdigit() else str(x)
    L = ["# Rasta Clear live monitoring", "", f"As of **{m['as_of']}** · last {m['window_days']} days · "
         f"models: tonight {v(m['models']['1'])}, tomorrow {v(m['models']['2'])}"
         + ("" if m["in_fog_season"] else " · outside the fog season (drift checks paused)"), "",
         f"**Decision: {'🔁 retrain' if m['retrain'] else '✅ keep the current model'}**", ""]
    L += [f"- {r}" for r in m["reasons"]] + ([""] if m["reasons"] else [])
    L += [f"- ⚠️ {w}" for w in m.get("warnings", [])] + ([""] if m.get("warnings") else [])
    L += ["## Live forecast quality", "", "| Horizon | Scored airport-nights | Fog nights | Brier (test winter) | Skill vs climatology | CSI | Hit rate | False alarms |",
          "|---|---|---|---|---|---|---|---|"]
    fmt = lambda v, f: "–" if v is None or (isinstance(v, float) and np.isnan(v)) else format(v, f)
    for h, p in m["performance"].items():
        L.append(f"| {'tonight' if int(h) == 1 else 'tomorrow'} | {p['scored']} | {p['fog_nights']} | "
                 f"{fmt(p['brier'], '.3f')} ({fmt(p['baseline_brier'], '.3f')}) | {fmt(p['skill_vs_climatology'], '+.2f')} | {fmt(p['csi'], '.2f')} | "
                 f"{fmt(p['hit_rate'], '.0%')} | {fmt(p['false_alarms'], '.0%')} |")
    if m["scorecard"]:
        s = m["scorecard"]
        L += ["", "## Scorecard (tonight's motorway advice)", "",
              f"{s['corridor_nights']} motorway-nights, {s['fog_corridor_nights']} with dense fog: "
              f"{s['holds']} holds ({s['unnecessary_holds']} unnecessary), {s['times_stuck']} times stuck. "
              f"Cost PKR {s['cost_smogready_pkr']:,.0f} vs PKR {s['cost_always_send_pkr']:,.0f} if always sent: "
              f"**PKR {s['saved_pkr']:,.0f} saved**."]
    if m["drift_psi"]:
        L += ["", "## Input drift (PSI vs the same months in the training years; above 0.25 = real shift)", "", "| Input | PSI |", "|---|---|"]
        L += [f"| {f} | {fmt(v, '.2f')} |" for f, v in m["drift_psi"].items()]
    (feedback_dir() / "live_monitoring.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    (feedback_dir() / "live_monitoring.json").write_text(json.dumps(_clean(m), indent=2, default=str), encoding="utf-8")


def _clean(x):
    """NaN/inf -> None so the report is valid JSON (the API serves it as-is)."""
    if isinstance(x, dict):
        return {k: _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    if isinstance(x, (float, np.floating)):
        return None if not np.isfinite(x) else float(x)
    if isinstance(x, np.integer):
        return int(x)
    if isinstance(x, np.bool_):
        return bool(x)
    return x
