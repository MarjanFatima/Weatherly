"""Module 3 entry point: run E1-E5 for each horizon, log everything to MLflow, save the selected models.

  python -m pipelines.train                    # both horizons, all experiments, logged to MLflow
  python -m pipelines.train --horizons 1       # tonight only
  python -m pipelines.train --no-mlflow        # quick run without MLflow (used by tests)
  mlflow ui --backend-store-uri sqlite:///mlflow.db     # then open http://127.0.0.1:5000

Rules that keep the test season honest:
  - calibration, alert thresholds and the choice of model use training-season cross-validation only
  - the selected model per horizon = lowest cross-validated Brier score
  - the frozen test season (Nov 2025 - Feb 2026) is scored once, for reporting

Outputs:
  models/fog_h1.joblib, models/fog_h2.joblib   selected model per horizon (calibration + threshold included)
  reports/model_metrics.json                   scores of every experiment (tracked by Git and `dvc metrics`)
  reports/model_report.md                      the comparison tables, for people
MLflow: experiment "smogready-fog-h<h>", one run per experiment; the selected model is registered as
"smogready-fog-h<h>" with alias "challenger" (and "champion" if no champion exists yet).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import joblib
import pandas as pd
import yaml

from ml.config import ROOT, paths
from ml.evaluation import metrics
from ml.models.experiments import EXPERIMENTS
from ml.models.trainer import train_experiment, tune

KEY = ["brier", "bss", "csi", "pod", "far", "threshold", "hits", "misses", "false_alarms", "n", "fog_nights"]


def load_params() -> dict:
    f = ROOT / "params.yaml"
    return (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("train", {}) if f.exists() else {}


def _git(*args) -> str | None:
    try:
        return subprocess.run(["git", *args], capture_output=True, text=True, check=True, cwd=ROOT).stdout.strip() or None
    except Exception:
        return None


def lineage(manifest: dict) -> dict:
    return {"git_commit": _git("rev-parse", "--short", "HEAD") or "unknown",
            "data_version": _git("describe", "--tags", "--abbrev=0", "--match", "data-v*") or "untagged",
            "validated_fingerprint": manifest.get("validated_fingerprint", "unknown"),
            "uncertain_rule": manifest.get("uncertain_rule", "unknown")}


def run_horizon(h: int, cfg: dict, tags: dict, use_mlflow: bool, out_models: Path) -> dict:
    df = pd.read_csv(paths().data / "features" / f"nightly_h{h}.csv", parse_dates=["night"])
    train = df[(df["split"] == "train") & df["use_for_training"]].reset_index(drop=True)
    test = df[(df["split"] == "test") & df["use_for_training"]].reset_index(drop=True)
    names = list(cfg.get("experiments", EXPERIMENTS))
    # climatology runs first: it is the reference for every other experiment's skill score
    names = ["E2_climatology", *[n for n in names if n != "E2_climatology"]]
    results, models, clim_test = {}, {}, None
    for name in names:
        exp_cfg, tuning = tune(name, train, cfg, h)
        model, oof, per_season = train_experiment(name, train, exp_cfg, h)
        p_test = model.predict_proba(test)
        if name == "E2_climatology":
            clim_test = p_test
        test_s = metrics.summarize(test["dense_fog"], p_test, model.threshold, p_ref=clim_test)
        cv_s = {"brier": metrics.brier(oof["y"], oof["p"]), "csi": float(per_season["csi"].mean()),
                "csi_worst_season": float(per_season["csi"].min())}
        by_station = pd.DataFrame([{"station": st, **{k: v for k, v in metrics.summarize(
            g["dense_fog"], p_test[g.index], model.threshold).items() if k in ("n", "fog_nights", "brier", "csi", "pod", "far")}}
            for st, g in test.groupby("station")])
        results[name] = {"cv": cv_s, "test": {k: test_s[k] for k in KEY if k in test_s},
                         "by_station": by_station.to_dict("records"), "per_season": per_season.to_dict("records"),
                         "params": model.info["params"], "tuning": tuning.to_dict("records")}
        models[name] = model
        if use_mlflow:
            results[name]["run_id"] = _log_run(h, name, model, results[name], test, p_test, tags, tuning)

    results = {n: results[n] for n in EXPERIMENTS if n in results}     # report in E1..E5 order
    selected = min(results, key=lambda n: results[n]["cv"]["brier"])
    out_models.mkdir(parents=True, exist_ok=True)
    models[selected].info.update({"selected_by": "lowest cross-validated Brier score",
                                  "trained_at": pd.Timestamp.now(tz="Asia/Karachi").isoformat(timespec="seconds"), **tags})
    joblib.dump(models[selected], out_models / f"fog_h{h}.joblib")
    if use_mlflow:
        _register(h, results[selected]["run_id"], selected)
    return {"selected": selected, "train_rows": len(train), "test_rows": len(test), "experiments": results}


def _log_run(h, name, model, res, test, p_test, tags, tuning) -> str:
    import mlflow
    mlflow.set_experiment(f"smogready-fog-h{h}")
    with mlflow.start_run(run_name=name) as run:
        for i, row in tuning.iterrows():          # one nested run per setting tried (CV scores only)
            with mlflow.start_run(run_name=f"{name} setting {i + 1}", nested=True):
                mlflow.set_tags({**tags, "horizon": h, "experiment": name, "stage": "tuning"})
                mlflow.log_params({k: v for k, v in row.items() if not k.startswith("cv_")})
                mlflow.log_metrics({k: float(v) for k, v in row.items() if k.startswith("cv_")})
        mlflow.set_tags({**tags, "horizon": h, "experiment": name})
        mlflow.log_params({"experiment": name, "horizon": h, "calibration": model.calibrator is not None,
                           "threshold": model.threshold, "train_rows": model.info["train_rows"],
                           **{f"model_{k}": v for k, v in model.info["params"].items()}})
        mlflow.log_metrics({**{f"cv_{k}": v for k, v in res["cv"].items()},
                            **{f"test_{k}": v for k, v in res["test"].items() if pd.notna(v)}})
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            pd.DataFrame(res["by_station"]).to_csv(t / "test_by_station.csv", index=False)
            pd.DataFrame(res["per_season"]).to_csv(t / "cv_by_season.csv", index=False)
            if len(tuning):
                tuning.to_csv(t / "tuning.csv", index=False)
            metrics.reliability(test["dense_fog"], p_test).to_csv(t / "test_reliability.csv", index=False)
            test[["station", "night", "dense_fog"]].assign(p_fog=p_test, alert=p_test >= model.threshold) \
                .to_csv(t / "test_predictions.csv", index=False)
            mlflow.log_artifacts(tmp, artifact_path="evaluation")
            joblib.dump(model, t / "fog_model.joblib")
            from ml.models.serving import FogPyfunc
            mlflow.pyfunc.log_model(name="model", python_model=FogPyfunc(),
                                    artifacts={"fog_model": str(t / "fog_model.joblib")},
                                    code_paths=[str(ROOT / "ml")])
        return run.info.run_id


def _register(h: int, run_id: str, name: str) -> None:
    import mlflow
    from mlflow import MlflowClient
    reg_name = f"smogready-fog-h{h}"
    client = MlflowClient()
    model_uri = next(m.model_uri for m in mlflow.search_logged_models(
        experiment_ids=[mlflow.get_run(run_id).info.experiment_id], output_format="list")
        if m.source_run_id == run_id)
    version = mlflow.register_model(model_uri, reg_name, tags={"experiment": name}).version
    client.set_registered_model_alias(reg_name, "challenger", version)
    try:
        client.get_model_version_by_alias(reg_name, "champion")
    except Exception:
        client.set_registered_model_alias(reg_name, "champion", version)   # first model becomes champion


def write_reports(summary: dict, tags: dict, reports: Path) -> None:
    reports.mkdir(exist_ok=True)
    flat = {"lineage": tags}
    for h, s in summary.items():
        flat[h] = {"selected": s["selected"], **{n: {"cv_brier": round(r["cv"]["brier"], 4), "cv_csi": round(r["cv"]["csi"], 3),
                    **{f"test_{k}": (round(v, 4) if isinstance(v, float) else v) for k, v in r["test"].items()}}
                    for n, r in s["experiments"].items()}}
    (reports / "model_metrics.json").write_text(json.dumps(flat, indent=2), encoding="utf-8")

    lines = ["# Fog model results", "",
             f"Data `{tags['data_version']}` (fingerprint `{tags['validated_fingerprint']}`), code `{tags['git_commit']}`, "
             f"uncertain nights: `{tags['uncertain_rule']}`.", "",
             "Model choice, calibration and alert thresholds use training-season cross-validation only. "
             "The test season (Nov 2025 – Feb 2026) is scored once.", ""]
    for h, s in summary.items():
        label = "Tonight (issued 3pm the same day)" if h == "h1" else "Tomorrow night (issued 3pm the day before)"
        lines += [f"## {label}", "", f"Training rows: {s['train_rows']} · test rows: {s['test_rows']} · "
                  f"**selected: {s['selected']}** (lowest cross-validated Brier score)", "",
                  "| Experiment | CV Brier | CV CSI | Test Brier | Skill vs climatology | Test CSI | Hit rate | False alarms | Threshold |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for n, r in s["experiments"].items():
            t = r["test"]
            mark = " ✅" if n == s["selected"] else ""
            lines.append(f"| {n}{mark} | {r['cv']['brier']:.4f} | {r['cv']['csi']:.2f} | {t['brier']:.4f} | "
                         f"{t.get('bss', float('nan')):+.2f} | {t['csi']:.2f} | {t['pod']:.0%} | {t['far']:.0%} | {t['threshold']:.2f} |")
        sel = s["experiments"][s["selected"]]
        lines += ["", f"Selected model by airport (test season):", "", "| Airport | Nights | Fog nights | Brier | CSI | Hit rate | False alarms |",
                  "|---|---|---|---|---|---|---|"]
        for r in sel["by_station"]:
            lines.append(f"| {r['station']} | {r['n']} | {r['fog_nights']} | {r['brier']:.3f} | {r['csi']:.2f} | "
                         f"{r['pod']:.0%} | {r['far']:.0%} |")
        lines.append("")
    (reports / "model_report.md").write_text("\n".join(lines), encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--horizons", type=int, nargs="+", default=[1, 2])
    ap.add_argument("--no-mlflow", action="store_true", help="skip MLflow logging and registration")
    ap.add_argument("--out", type=Path, default=ROOT, help="folder for models/ and reports/ (default: repo root)")
    a = ap.parse_args(argv)
    manifest_f = paths().data / "features" / "manifest.json"
    if not manifest_f.exists():
        raise SystemExit("no feature datasets; run `dvc repro` or `python -m pipelines.build_features` first")
    tags = lineage(json.loads(manifest_f.read_text(encoding="utf-8")))
    use_mlflow = not a.no_mlflow
    if use_mlflow:
        import mlflow
        mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", f"sqlite:///{ROOT / 'mlflow.db'}"))
    cfg = load_params()
    summary = {}
    for h in a.horizons:
        summary[f"h{h}"] = run_horizon(h, cfg, tags, use_mlflow, a.out / "models")
        s = summary[f"h{h}"]
        print(f"horizon {h}: selected {s['selected']}")
        for n, r in s["experiments"].items():
            print(f"  {n:18s} CV Brier {r['cv']['brier']:.4f}  test Brier {r['test']['brier']:.4f}  "
                  f"test CSI {r['test']['csi']:.2f}  (hit {r['test']['pod']:.0%}, false alarms {r['test']['far']:.0%})")
    write_reports(summary, tags, a.out / "reports")
    print("saved: models/fog_h*.joblib, reports/model_metrics.json, reports/model_report.md")
    if use_mlflow:
        print("MLflow: mlflow ui --backend-store-uri sqlite:///mlflow.db  ->  http://127.0.0.1:5000")
    return 0


if __name__ == "__main__":
    sys.exit(main())
