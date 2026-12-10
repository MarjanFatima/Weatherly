"""Retraining, the promotion gate for retrained models, promotion and rollback.

Retraining uses an expanding window: every labelled fog-season night up to the cutoff, except the most recent
`holdout_days`, which are kept aside to compare the new model (challenger) with the current one (champion).

The challenger is promoted only if, on those held-out recent nights, it
  - has a Brier score no worse than the champion's (plus a small tolerance),
  - is well calibrated, and
  - beats climatology by at least `acceptance.min_skill_vs_climatology`.
Otherwise it is rejected and the champion stays. Every decision is written to data/feedback/promotions.csv.

Where the models live:
  MLflow (default when set up): challenger = new registered version; promotion moves the `champion` alias
  local files (fallback, tests): models/fog_h<h>.joblib, previous versions kept in models/history/
After a promotion or rollback the API is told to reload (POST /admin/reload-model) if SMOGREADY_API_URL is set.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import joblib
import pandas as pd
import yaml

from ml.config import FOG_SEASON_MONTHS, ROOT, paths
from ml.evaluation import metrics
from ml.feedback.loop import append_log, monitoring_params, read_log
from ml.models.trainer import train_experiment, tune


def _calibration_error(y, p) -> float:
    r = metrics.reliability(y, p)
    return float((r["n"] * (r["mean_forecast"] - r["observed_rate"]).abs()).sum() / max(r["n"].sum(), 1))


def retrain(service, cutoff, horizons=(1, 2), use_mlflow: bool | None = None) -> list[dict]:
    """Train challengers on data up to `cutoff`, compare with the champions, promote the ones that pass."""
    cfg_all = yaml.safe_load((ROOT / "params.yaml").read_text())
    cfg, mon, acc = cfg_all.get("train", {}), monitoring_params(), cfg_all.get("acceptance", {})
    holdout_days = int(mon.get("holdout_days", 30))
    cutoff = pd.Timestamp(cutoff)
    results = []
    for h in horizons:
        d = pd.read_csv(paths().data / "features" / f"nightly_h{h}.csv", parse_dates=["night"])
        d = d[d["use_for_training"] & d["night"].dt.month.isin(FOG_SEASON_MONTHS) & (d["night"] < cutoff)
              & d["dense_fog"].notna()].reset_index(drop=True)
        split = cutoff - pd.Timedelta(days=holdout_days)
        train, hold = d[d["night"] < split].reset_index(drop=True), d[d["night"] >= split].reset_index(drop=True)
        champion = service.models[h]
        rec = {"horizon": h, "cutoff": str(cutoff.date()), "train_rows": len(train), "holdout_rows": len(hold),
               "holdout_fog_nights": int(hold["dense_fog"].sum()), "champion": _label(service, h)}
        if len(hold) < 20 or hold["dense_fog"].sum() < 3:
            results.append({**rec, "action": "skip", "reason": "too few recent labelled nights to compare"})
            append_log("promotions", pd.DataFrame([_row(rec, "skip", results[-1]["reason"])]))
            continue

        # challenger: same model family as the champion, re-tuned by cross-validation on the new window
        exp_cfg, _ = tune(champion.name, train, cfg, h)
        challenger, _, _ = train_experiment(champion.name, train, exp_cfg, h)
        challenger.info.update({"trained_at": pd.Timestamp.now(tz="Asia/Karachi").isoformat(timespec="seconds"),
                                "train_end": str(split.date()), "retrained": True})
        clim, _, _ = train_experiment("E2_climatology", train, cfg, h)

        y = hold["dense_fog"].to_numpy(float)
        p_new, p_old, p_clim = challenger.predict_proba(hold), champion.predict_proba(hold), clim.predict_proba(hold)
        b_new, b_old = metrics.brier(y, p_new), metrics.brier(y, p_old)
        checks = {
            "not worse than champion": b_new <= b_old * (1 + float(mon.get("promotion_tolerance", 0.02))),
            "calibrated": _calibration_error(y, p_new) <= float(acc.get("max_calibration_error", 0.05)) * 2,
            "beats climatology": metrics.bss(y, p_new, p_clim) >= float(acc.get("min_skill_vs_climatology", 0.10)),
        }
        rec.update({"brier_challenger": round(b_new, 4), "brier_champion": round(b_old, 4),
                    "skill_vs_climatology": round(metrics.bss(y, p_new, p_clim), 3), "checks": checks})
        if all(checks.values()):
            new_version = promote(challenger, h, use_mlflow, models_dir=service.models_dir, reason=f"retrained to {split.date()}; holdout Brier "
                                  f"{b_new:.4f} vs champion {b_old:.4f}")
            rec.update({"action": "promote", "new_version": new_version})
        else:
            failed = [k for k, ok in checks.items() if not ok]
            rec.update({"action": "reject", "reason": "failed: " + ", ".join(failed)})
            append_log("promotions", pd.DataFrame([_row(rec, "reject", rec["reason"])]))
        results.append(rec)
    if any(r["action"] == "promote" for r in results):
        service.load_models()
        notify_api()
    return results


def _label(service, h) -> str:
    i = service.model_info.get(h, {})
    return f"{i.get('source')}:{i.get('version', i.get('file'))}"


def _row(rec, action, reason, to_version=None) -> dict:
    return {"at": pd.Timestamp.now(tz="Asia/Karachi").isoformat(timespec="seconds"), "horizon": rec["horizon"],
            "action": action, "from_version": rec.get("champion"), "to_version": to_version, "reason": reason,
            "brier_challenger": rec.get("brier_challenger"), "brier_champion": rec.get("brier_champion")}


def _mlflow_on(use_mlflow) -> bool:
    if use_mlflow is not None:
        return use_mlflow
    return bool(os.environ.get("MLFLOW_TRACKING_URI")) or (ROOT / "mlflow.db").exists()


def promote(model, h: int, use_mlflow=None, reason: str = "", models_dir: Path | None = None) -> str:
    """Make `model` the champion for horizon h. Returns the new version label."""
    if _mlflow_on(use_mlflow):
        import mlflow
        from mlflow import MlflowClient

        from ml.models.serving import FogPyfunc
        mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", f"sqlite:///{ROOT / 'mlflow.db'}"))
        client, name = MlflowClient(), f"smogready-fog-h{h}"
        old = _alias_version(client, name, "champion")
        mlflow.set_experiment(f"smogready-fog-h{h}")
        from ml.feedback.loop import feedback_dir
        tmp = feedback_dir() / f"challenger_h{h}.joblib"
        joblib.dump(model, tmp)
        with mlflow.start_run(run_name=f"retrain {model.name}") as run:
            mlflow.set_tags({"stage": "retrain", "horizon": h, "experiment": model.name, "reason": reason})
            mlflow.log_params({"train_end": model.info.get("train_end"), "threshold": model.threshold})
            info = mlflow.pyfunc.log_model(name="model", python_model=FogPyfunc(), artifacts={"fog_model": str(tmp)},
                                           code_paths=[str(ROOT / "ml")])
        version = mlflow.register_model(info.model_uri, name, tags={"experiment": model.name, "retrained": "true"}).version
        client.set_registered_model_alias(name, "challenger", version)
        client.set_registered_model_alias(name, "champion", version)
        tmp.unlink(missing_ok=True)
        label = f"mlflow:{version}"
        append_log("promotions", pd.DataFrame([{"at": pd.Timestamp.now(tz="Asia/Karachi").isoformat(timespec="seconds"),
                                                "horizon": h, "action": "promote", "from_version": f"mlflow:{old}",
                                                "to_version": label, "reason": reason}]))
        return label
    models_dir = models_dir or ROOT / "models"
    hist = models_dir / "history"
    hist.mkdir(parents=True, exist_ok=True)
    cur = models_dir / f"fog_h{h}.joblib"
    stamp = pd.Timestamp.now().strftime("%Y%m%dT%H%M%S%f")
    old = None
    if cur.exists():
        old = hist / f"fog_h{h}_{stamp}.joblib"
        shutil.copy(cur, old)
    joblib.dump(model, cur)
    label = f"local:{stamp}"
    append_log("promotions", pd.DataFrame([{"at": pd.Timestamp.now(tz="Asia/Karachi").isoformat(timespec="seconds"),
                                            "horizon": h, "action": "promote", "from_version": old.name if old else None,
                                            "to_version": label, "reason": reason}]))
    return label


def _alias_version(client, name, alias):
    try:
        return client.get_model_version_by_alias(name, alias).version
    except Exception:
        return None


def rollback(h: int, use_mlflow=None, to_version: str | None = None, models_dir: Path | None = None) -> str:
    """Put the previous champion back (or a given version) and tell the API to reload."""
    if _mlflow_on(use_mlflow):
        import mlflow
        from mlflow import MlflowClient
        mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", f"sqlite:///{ROOT / 'mlflow.db'}"))
        client, name = MlflowClient(), f"smogready-fog-h{h}"
        cur = _alias_version(client, name, "champion")
        if to_version is None:
            versions = sorted(int(v.version) for v in client.search_model_versions(f"name='{name}'") if int(v.version) < int(cur))
            if not versions:
                raise SystemExit(f"no earlier version of {name} to roll back to")
            to_version = str(versions[-1])
        client.set_registered_model_alias(name, "champion", to_version)
        label, old = f"mlflow:{to_version}", f"mlflow:{cur}"
    else:
        models_dir = models_dir or ROOT / "models"
        hist = sorted((models_dir / "history").glob(f"fog_h{h}_*.joblib"))
        if not hist:
            raise SystemExit(f"no earlier local model for horizon {h}")
        src = hist[-1] if to_version is None else models_dir / "history" / to_version
        shutil.copy(src, models_dir / f"fog_h{h}.joblib")
        src.unlink()
        label, old = f"local:{src.name}", "local:current"
    append_log("promotions", pd.DataFrame([{"at": pd.Timestamp.now(tz="Asia/Karachi").isoformat(timespec="seconds"),
                                            "horizon": h, "action": "rollback", "from_version": old, "to_version": label,
                                            "reason": "manual rollback"}]))
    notify_api()
    return label


def notify_api() -> str:
    """Ask the running API to reload its champion (no-op unless SMOGREADY_API_URL is set)."""
    url = os.environ.get("SMOGREADY_API_URL")
    if not url:
        return "SMOGREADY_API_URL not set; restart the API or call POST /admin/reload-model"
    try:
        import requests
        r = requests.post(url.rstrip("/") + "/admin/reload-model", timeout=30)
        return f"API reloaded ({r.status_code})"
    except Exception as e:
        return f"could not reach the API: {e}"
