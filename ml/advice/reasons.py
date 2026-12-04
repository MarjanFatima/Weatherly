"""Plain-language reasons for one forecast: which inputs pushed tonight's fog chance up (or down) the most.

Logistic regression: each feature's contribution = its weight x its scaled value (exact for this model).
LightGBM: the model's own per-row feature contributions. Either way the top 3 become short phrases.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# feature -> (phrase when the value is high, phrase when it is low)
PHRASES = {
    "last_night_min_vis_m": ("good visibility last night", "poor visibility last night"),
    "last_night_fog": ("fog last night", "no fog last night"),
    "fog_nights_prev3": ("several foggy nights this week", "no fog in recent nights"),
    "min_vis_prev7_m": ("no low visibility this week", "very low visibility earlier this week"),
    "obs_temp_c": ("warm afternoon", "cold afternoon"),
    "obs_dewpoint_dep_c": ("dry afternoon air", "moist afternoon air"),
    "obs_rh": ("humid afternoon", "dry afternoon"),
    "obs_wind_kt": ("breezy afternoon", "calm afternoon"),
    "obs_vis_m": ("clear afternoon", "hazy afternoon"),
    "fc_temp_mean_c": ("mild night forecast", "cold night forecast"),
    "fc_rh_mean": ("humid night forecast", "dry night forecast"),
    "fc_rh_max": ("very humid night forecast", "no very humid hours forecast"),
    "fc_dewpoint_dep_mean_c": ("dry night air forecast", "moist night air forecast"),
    "fc_dewpoint_dep_min_c": ("air stays dry overnight", "air close to saturation overnight"),
    "fc_wind_mean_kmh": ("windy night forecast", "light wind"),
    "fc_cloud_mean_pct": ("cloudy night forecast", "clear skies forecast"),
    "fc_vis_min_m": ("good visibility forecast", "low visibility forecast"),
    "fc_pm25_mean": ("heavy smog forecast", "clean air forecast"),
    "doy_sin": ("early in the fog season", "late in the fog season"),
    "doy_cos": ("peak fog season", "outside peak fog season"),
}


def contributions(model, rows: pd.DataFrame) -> pd.DataFrame:
    """One column per feature: how much it pushed each row's fog chance up (+) or down (-), plus the scaled value."""
    est = model.estimator.model_
    X = rows[model.features]
    if hasattr(est, "named_steps"):                     # logistic regression pipeline
        pre, lr = est.named_steps["pre"], est.named_steps["lr"]
        Z = pre.transform(X)
        Z = Z.toarray() if hasattr(Z, "toarray") else Z
        names = [n.replace("num__", "") for n in pre.get_feature_names_out()]
        contrib = pd.DataFrame(Z * lr.coef_[0], columns=names, index=rows.index)
        scaled = pd.DataFrame(Z, columns=names, index=rows.index)
        keep = [f for f in model.features if f in contrib.columns]
        return pd.concat({"contrib": contrib[keep], "scaled": scaled[keep]}, axis=1)
    raw = est.predict(X, pred_contrib=True)[:, :-1]     # LightGBM; last column is the bias
    contrib = pd.DataFrame(raw, columns=model.features, index=rows.index)
    scaled = (X - X.mean()) / X.std(ddof=0).replace(0, 1)
    return pd.concat({"contrib": contrib, "scaled": scaled}, axis=1)


def top_reasons(model, rows: pd.DataFrame, raise_fog: pd.Series, n: int = 3) -> list[list[str]]:
    """For each row, up to n phrases: what raised the fog chance (hold advice) or lowered it (send advice)."""
    c = contributions(model, rows)
    out = []
    for i in rows.index:
        contrib, scaled = c.loc[i, "contrib"], c.loc[i, "scaled"]
        up = bool(raise_fog.loc[i])
        cand = contrib[contrib > 0] if up else contrib[contrib < 0]
        cand = cand.reindex(cand.abs().sort_values(ascending=False).index)
        phrases = []
        for feat in cand.index:
            if feat not in PHRASES or feat.startswith("doy_"):
                continue
            high, low = PHRASES[feat]
            p = high if scaled[feat] > 0 else low
            if p not in phrases:
                phrases.append(p)
            if len(phrases) == n:
                break
        out.append(phrases)
    return out
