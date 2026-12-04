"""Training without peeking at the test season.

1. Season-wise cross-validation on the training seasons only: each season is predicted by a model
   trained on the other seasons ("out-of-fold" predictions, as if that winter were new).
2. Those out-of-fold predictions decide everything that is tuned:
   - calibration (E4, E5): isotonic regression, so "30%" means fog on about 30% of such nights
   - the alert threshold: the probability that gives the best CSI
   - which experiment is selected (lowest out-of-fold Brier score)
3. The final model is refitted on all training seasons and scored ONCE on the frozen test season.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression

from ml.evaluation import metrics
from ml.features.builder import FEATURES
from ml.models.experiments import make


@dataclass
class FogModel:
    """What gets saved and served: the fitted experiment, its calibration and its alert threshold."""
    name: str
    horizon: int
    estimator: object
    calibrator: IsotonicRegression | None
    threshold: float
    features: list
    info: dict = field(default_factory=dict)

    def predict_proba(self, df: pd.DataFrame) -> np.ndarray:
        p = self.estimator.predict_proba(df)
        return self.calibrator.predict(p) if self.calibrator is not None else p

    def predict(self, df: pd.DataFrame) -> pd.DataFrame:
        p = self.predict_proba(df)
        return pd.DataFrame({"p_fog": p, "alert": p >= self.threshold}, index=df.index)


def cv_groups(train: pd.DataFrame) -> pd.Series:
    """One fold per fog season; a season with no fog nights (e.g. October only) joins the season before."""
    g = train["season"].copy()
    seasons = sorted(g.unique())
    fog = train.groupby("season")["dense_fog"].sum()
    for i, s in enumerate(seasons):
        if fog.get(s, 0) == 0 and i > 0:
            g[g == s] = seasons[i - 1]
    return g


def _fit_calibrator(p, y):
    return IsotonicRegression(out_of_bounds="clip", y_min=0.001, y_max=0.999).fit(p, y)


def train_experiment(name: str, train: pd.DataFrame, cfg: dict, horizon: int):
    """Returns (FogModel fitted on all training rows, out-of-fold DataFrame, per-season CV scores)."""
    y = train["dense_fog"].to_numpy(float)
    w = train["sample_weight"].to_numpy(float)
    groups = cv_groups(train).to_numpy()
    raw = np.full(len(train), np.nan)
    for g in pd.unique(groups):
        test_m = groups == g
        est = make(name, cfg).fit(train[~test_m], y[~test_m], w[~test_m])
        raw[test_m] = est.predict_proba(train[test_m])

    final = make(name, cfg).fit(train, y, w)
    calibrator = None
    oof = raw
    if final.needs_calibration and cfg.get("calibration", "isotonic") == "isotonic":
        # calibrated out-of-fold predictions for the threshold, without fitting on the same fold
        oof = np.full(len(train), np.nan)
        for g in pd.unique(groups):
            m = groups == g
            oof[m] = _fit_calibrator(raw[~m], y[~m]).predict(raw[m])
        calibrator = _fit_calibrator(raw, y)
    threshold = metrics.best_threshold(y, oof)

    per_season = []
    for g in sorted(pd.unique(groups)):
        m = groups == g
        s = metrics.summarize(y[m], oof[m], threshold)
        per_season.append({"season": g, **{k: s[k] for k in ("n", "fog_nights", "brier", "csi", "pod", "far")}})
    info = {"params": getattr(final, "params", {}), "train_rows": int(len(train)),
            "train_fog_nights": int(y.sum()), "cv_seasons": [str(g) for g in sorted(pd.unique(groups))]}
    model = FogModel(name, horizon, final, calibrator, threshold, list(FEATURES), info)
    oof_df = train[["station", "night"]].assign(y=y, p=oof)
    return model, oof_df, pd.DataFrame(per_season)


TUNABLE = {"E4_logistic": "logistic", "E5_lightgbm": "lightgbm"}


def tune(name: str, train: pd.DataFrame, cfg: dict, horizon: int):
    """Try each setting in params.yaml `train.tune` with season-wise CV; keep the lowest out-of-fold Brier.

    Returns (cfg with the best setting filled in, table of every setting tried). The test season is not used.
    """
    import itertools
    key = TUNABLE.get(name)
    grid = (cfg.get("tune") or {}).get(key or "", {})
    if not grid:
        return cfg, pd.DataFrame()
    names, rows = list(grid), []
    for values in itertools.product(*grid.values()):
        setting = dict(zip(names, values))
        trial = {**cfg, key: {**cfg.get(key, {}), **setting}}
        _, oof, per_season = train_experiment(name, train, trial, horizon)
        rows.append({**setting, "cv_brier": metrics.brier(oof["y"], oof["p"]), "cv_csi": float(per_season["csi"].mean())})
    table = pd.DataFrame(rows).sort_values("cv_brier").reset_index(drop=True)
    best = {k: (v.item() if hasattr(v, "item") else v) for k, v in table.iloc[0][names].items()}
    if "n_estimators" in best:
        best["n_estimators"] = int(best["n_estimators"])
    if "num_leaves" in best:
        best["num_leaves"] = int(best["num_leaves"])
    return {**cfg, key: {**cfg.get(key, {}), **best}}, table
