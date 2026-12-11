"""The forecasting service behind the API: loads the champion models, finds the inputs for a day, makes advice.

Model source (env SMOGREADY_MODEL_SOURCE):
  mlflow  the versions holding the `champion` alias in the MLflow registry (default when MLflow is set up)
  local   models/fog_h1.joblib and fog_h2.joblib from `dvc repro` (fallback, and for tests)
Inputs for an issue day, in order: data/features/live_<date>.csv, the nightly datasets (past days, also used by
replay), or building them on the spot from the latest live forecast.
"""
from __future__ import annotations

import logging
import os
from datetime import date as Date
from pathlib import Path

import joblib
import pandas as pd
import yaml

from ml.advice.corridors import corridor_advice, load_corridors, station_forecasts
from ml.config import ROOT, TZ, paths
from ml.evaluation.business import HOLD, CostModel

log = logging.getLogger("smogready.api")
HORIZONS = (1, 2)


class ForecastService:
    def __init__(self, models_dir: Path | None = None, source: str | None = None):
        self.models_dir = models_dir or ROOT / "models"
        self.source_pref = source or os.environ.get("SMOGREADY_MODEL_SOURCE", "auto")
        cfg = yaml.safe_load((ROOT / "params.yaml").read_text(encoding="utf-8"))
        self.costs = CostModel.from_params(cfg["business"])
        self.corridors = load_corridors()
        self._nightly: dict[int, pd.DataFrame] = {}
        self.load_models()

    # --- models ---------------------------------------------------------------------
    def load_models(self) -> dict:
        """(Re)load the models. Called at start-up and by /admin/reload-model (promotion or rollback)."""
        want_mlflow = self.source_pref == "mlflow" or (
            self.source_pref == "auto" and (os.environ.get("MLFLOW_TRACKING_URI") or (ROOT / "mlflow.db").exists()))
        models, info = {}, {}
        if want_mlflow:
            try:
                import mlflow
                from mlflow import MlflowClient
                mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", f"sqlite:///{ROOT / 'mlflow.db'}"))
                client = MlflowClient()
                for h in HORIZONS:
                    name = f"smogready-fog-h{h}"
                    mv = client.get_model_version_by_alias(name, "champion")
                    py = mlflow.pyfunc.load_model(f"models:/{name}@champion")
                    models[h] = py.unwrap_python_model().model
                    info[h] = {"source": "mlflow", "registered_model": name, "version": mv.version,
                               "experiment": models[h].name}
            except Exception as e:                       # fall back to local files rather than fail
                if self.source_pref == "mlflow":
                    raise
                log.warning("MLflow champion not available (%s); using local model files", e)
                models, info = {}, {}
        if not models:
            for h in HORIZONS:
                f = self.models_dir / f"fog_h{h}.joblib"
                models[h] = joblib.load(f)
                info[h] = {"source": "local", "file": f.name, "experiment": models[h].name,
                           "data_version": models[h].info.get("data_version")}
        self.models, self.model_info = models, info
        return info

    # --- inputs -----------------------------------------------------------------------
    def _nightly_df(self, h: int) -> pd.DataFrame:
        if h not in self._nightly:
            f = paths().data / "features" / f"nightly_h{h}.csv"
            self._nightly[h] = pd.read_csv(f, parse_dates=["night"]) if f.exists() else pd.DataFrame()
        return self._nightly[h]

    def inputs_for(self, issue_date: Date) -> tuple[pd.DataFrame, str]:
        """Feature rows for tonight (h1) and tomorrow night (h2) as issued at 3pm on issue_date."""
        day = pd.Timestamp(issue_date)
        live = paths().data / "features" / f"live_{day:%Y-%m-%d}.csv"
        if live.exists():
            return pd.read_csv(live, parse_dates=["night"]), "live"
        parts = []
        for h in HORIZONS:
            d = self._nightly_df(h)
            if len(d):
                parts.append(d[d["night"] == day + pd.Timedelta(days=h - 1)])
        rows = pd.concat(parts) if parts else pd.DataFrame()
        if len(rows):
            return rows, "archive"
        try:
            from pipelines.build_features import build_live
            return build_live(f"{day:%Y-%m-%d}"), "live"
        except (SystemExit, Exception) as e:              # no live forecast downloaded for that day
            log.info("no inputs for %s: %s", day.date(), e)
            return pd.DataFrame(), "missing"

    # --- outputs ----------------------------------------------------------------------
    def stations(self, issue_date: Date) -> tuple[pd.DataFrame, str]:
        rows, src = self.inputs_for(issue_date)
        if not len(rows):
            return rows, src
        return station_forecasts(self.models, rows), src

    def corridors_advice(self, issue_date: Date, language: str = "en") -> tuple[list[dict], str]:
        st, src = self.stations(issue_date)
        if not len(st):   # no data: still answer, with a "no forecast" message per corridor and horizon
            day = pd.Timestamp(issue_date)
            st = pd.DataFrame([{"station": "none", "horizon": h, "night": day + pd.Timedelta(days=h - 1), "p_fog": None}
                               for h in HORIZONS])
        return corridor_advice(st, self.models, self.costs, self.corridors, language), src

    def scorecard(self, start: Date, end: Date) -> dict:
        """Replay of tonight's advice per motorway section over past nights, in PKR."""
        d = self._nightly_df(1)
        d = d[(d["night"] >= pd.Timestamp(start)) & (d["night"] <= pd.Timestamp(end))
              & (d["label_status"].isin(["fog", "no_fog"]) if "label_status" in d else d["dense_fog"].notna())].copy()
        if not len(d):
            return {"start": str(start), "end": str(end), "nights": 0, "corridors": []}
        d["p_fog"] = self.models[1].predict_proba(d)
        rows, totals = [], {"holds": 0, "needed_holds": 0, "unnecessary_holds": 0, "times_stuck": 0,
                            "cost_smogready_pkr": 0.0, "cost_always_send_pkr": 0.0}
        for c in self.corridors:
            g = d[d["station"].isin(c.airports)].groupby("night").agg(p=("p_fog", "max"), fog=("dense_fog", "max"))
            if not len(g):
                continue
            hold = self.costs.advise(g["p"])["advice"].eq(HOLD).to_numpy()
            r = self.costs.replay(g["fog"].to_numpy(), hold)
            always = self.costs.replay(g["fog"].to_numpy(), hold & False)
            rec = {"corridor": c.id, "name": c.name, "nights": len(g), "fog_nights": int(g["fog"].sum()),
                   **{k: r[k] for k in ("holds", "needed_holds", "unnecessary_holds", "times_stuck")},
                   "cost_smogready_pkr": r["cost_pkr"], "cost_always_send_pkr": always["cost_pkr"]}
            rec["saved_pkr"] = rec["cost_always_send_pkr"] - rec["cost_smogready_pkr"]
            rows.append(rec)
            for k in totals:
                totals[k] += rec[k]
        totals["saved_pkr"] = totals["cost_always_send_pkr"] - totals["cost_smogready_pkr"]
        totals["saved_share"] = (totals["saved_pkr"] / totals["cost_always_send_pkr"]) if totals["cost_always_send_pkr"] else None
        train_end = pd.Timestamp(d.loc[d["split"] == "train", "night"].max()) if (d["split"] == "train").any() else None
        note = ("Includes nights the model was trained on; use dates from Nov 2025 onwards for an honest score."
                if train_end is not None else "All nights are outside the training data.")
        return {"start": str(start), "end": str(end), "nights": int(d["night"].nunique()), "totals": totals,
                "corridors": rows, "note": note}


def today_karachi() -> Date:
    return pd.Timestamp.now(tz=TZ).date()
