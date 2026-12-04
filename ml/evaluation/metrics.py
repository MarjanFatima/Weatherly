"""Forecast scores for a yes/no event with a probability forecast.

Brier score   mean (p - outcome)^2; lower is better; 0 = perfect. The main probability score.
BSS           Brier skill score vs a reference (climatology): 1 - Brier / Brier_ref; > 0 beats it.
CSI           hits / (hits + misses + false alarms) once an alert threshold is applied; the alert score.
POD           hit rate: share of fog nights that got an alert.
FAR           false alarm ratio: share of alerts with no fog.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def brier(y, p) -> float:
    y, p = np.asarray(y, float), np.asarray(p, float)
    return float(np.mean((p - y) ** 2))


def bss(y, p, p_ref) -> float:
    ref = brier(y, p_ref)
    return float(1 - brier(y, p) / ref) if ref > 0 else float("nan")


def contingency(y, alert) -> dict:
    y, a = np.asarray(y).astype(bool), np.asarray(alert).astype(bool)
    return {"hits": int((a & y).sum()), "misses": int((~a & y).sum()),
            "false_alarms": int((a & ~y).sum()), "correct_negatives": int((~a & ~y).sum())}


def alert_scores(y, alert) -> dict:
    c = contingency(y, alert)
    h, m, f = c["hits"], c["misses"], c["false_alarms"]
    return {"csi": h / (h + m + f) if h + m + f else float("nan"),
            "pod": h / (h + m) if h + m else float("nan"),
            "far": f / (h + f) if h + f else 0.0, **c}


def best_threshold(y, p, grid=None) -> float:
    """Threshold with the highest CSI; on ties the higher threshold (fewer alerts) wins."""
    grid = np.round(np.arange(0.05, 0.91, 0.01), 2) if grid is None else grid
    scores = [(alert_scores(y, np.asarray(p) >= t)["csi"], t) for t in grid]
    return float(max(scores, key=lambda s: (np.nan_to_num(s[0], nan=-1), s[1]))[1])


def summarize(y, p, threshold, p_ref=None) -> dict:
    out = {"n": int(len(y)), "fog_nights": int(np.sum(y)), "base_rate": float(np.mean(y)),
           "brier": brier(y, p), "threshold": float(threshold), **alert_scores(y, np.asarray(p) >= threshold)}
    if p_ref is not None:
        out["bss"] = bss(y, p, p_ref)
    return out


def reliability(y, p, bins: int = 10) -> pd.DataFrame:
    """Forecast probability vs how often fog actually happened, in equal-width bins."""
    df = pd.DataFrame({"y": np.asarray(y, float), "p": np.asarray(p, float)})
    df["bin"] = pd.cut(df["p"], np.linspace(0, 1, bins + 1), include_lowest=True)
    return (df.groupby("bin", observed=True)
              .agg(n=("y", "size"), mean_forecast=("p", "mean"), observed_rate=("y", "mean"))
              .reset_index().assign(bin=lambda d: d["bin"].astype(str)))
