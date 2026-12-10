"""The five experiments (E1-E5). Every one outputs a probability of dense fog, so all are scored the same way.

E1 persistence    how often fog follows a fog / no-fog night, per airport          (rule baseline)
E2 climatology    usual fog rate for the airport and month                          (seasonal baseline)
E3 weather model  how often fog happened for each band of forecast visibility       (what forecasters see)
E4 logistic       logistic regression on all 21 features                            (simple ML)
E5 lightgbm       gradient-boosted trees on all 21 features                         (main ML model)

Baselines turn training frequencies into probabilities (with smoothing). E4 and E5 are calibrated
afterwards (see trainer.py).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from ml.features.builder import FEATURES

SMOOTH = 2.0   # pseudo-nights pulling small groups towards the overall rate


def _rate(y, w, prior, k=SMOOTH):
    return (np.sum(w * y) + k * prior) / (np.sum(w) + k)


class _Frequency:
    """Fog frequency per group, smoothed towards a parent rate."""
    needs_calibration = False

    def keys(self, df: pd.DataFrame) -> pd.Series:
        raise NotImplementedError

    def fit(self, df, y, w=None):
        w = np.ones(len(df)) if w is None else np.asarray(w)
        y = np.asarray(y, float)
        self.prior_ = _rate(y, w, y.mean(), 0)
        self.station_ = {s: _rate(y[m], w[m], self.prior_) for s in df["station"].unique()
                         for m in [(df["station"] == s).to_numpy()]}
        k = self.keys(df).to_numpy(dtype=object)
        self.table_ = {}
        for key in pd.unique(k):
            m = k == key
            self.table_[key] = _rate(y[m], w[m], self._parent(key))
        return self

    def _parent(self, key):
        return self.station_.get(key.split("|")[0], self.prior_) if "|" in key else self.prior_

    def predict_proba(self, df) -> np.ndarray:
        return np.array([self.table_.get(k, self._parent(k)) for k in self.keys(df)], float)


class Climatology(_Frequency):
    name = "E2_climatology"

    def keys(self, df):
        return df["station"] + "|" + pd.to_datetime(df["night"]).dt.month.astype(str)


class Persistence(_Frequency):
    name = "E1_persistence"

    def keys(self, df):
        last = df["last_night_fog"].fillna(-1).astype(int)     # -1 = last night unknown -> airport rate
        return df["station"] + "|" + last.astype(str)


class WeatherModel(_Frequency):
    name = "E3_weather_model"
    BANDS = [0, 200, 500, 1000, 2000, 5000, 10000, np.inf]

    def keys(self, df):
        band = pd.cut(df["fc_vis_min_m"], self.BANDS, right=False, labels=False)
        return "band" + band.fillna(-1).astype(int).astype(str)


class _Learner:
    needs_calibration = True

    def fit(self, df, y, w=None):
        self.model_.fit(df[FEATURES], np.asarray(y, int), **self._weights(w))
        return self

    def predict_proba(self, df):
        return self.model_.predict_proba(df[FEATURES])[:, 1]


class Logistic(_Learner):
    name = "E4_logistic"

    def __init__(self, C: float = 0.5):
        self.params = {"C": C}
        numeric = [f for f in FEATURES if f != "station_code"]
        pre = ColumnTransformer([
            ("num", Pipeline([("impute", SimpleImputer(strategy="median", add_indicator=True)),
                              ("scale", StandardScaler())]), numeric),
            ("station", OneHotEncoder(handle_unknown="ignore"), ["station_code"])])
        # scikit-learn 1.10 renamed C to alpha (= 1/C, same model); support both versions
        strength = {"alpha": 1.0 / C} if "alpha" in LogisticRegression().get_params() else {"C": C}
        self.model_ = Pipeline([("pre", pre), ("lr", LogisticRegression(max_iter=2000, **strength))])

    def _weights(self, w):
        return {} if w is None else {"lr__sample_weight": np.asarray(w)}


class LightGBM(_Learner):
    name = "E5_lightgbm"

    def __init__(self, **params):
        self.params = {"n_estimators": 400, "learning_rate": 0.03, "num_leaves": 15, "min_child_samples": 20,
                       "subsample": 0.9, "subsample_freq": 1, "colsample_bytree": 0.9, **params}
        self.model_ = LGBMClassifier(objective="binary", verbose=-1, random_state=42, **self.params)

    def _weights(self, w):
        return {} if w is None else {"sample_weight": np.asarray(w)}


def make(name: str, cfg: dict):
    """Build a fresh, unfitted experiment from its name and the params.yaml `train` section."""
    return {"E1_persistence": lambda: Persistence(),
            "E2_climatology": lambda: Climatology(),
            "E3_weather_model": lambda: WeatherModel(),
            "E4_logistic": lambda: Logistic(**cfg.get("logistic", {})),
            "E5_lightgbm": lambda: LightGBM(**cfg.get("lightgbm", {}))}[name]()


EXPERIMENTS = ["E1_persistence", "E2_climatology", "E3_weather_model", "E4_logistic", "E5_lightgbm"]
