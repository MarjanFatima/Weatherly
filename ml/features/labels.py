"""Labels: one row per airport-night from Module 1's night_coverage.csv.

label_status
  fog               lowest visibility <= 200 m, enough reports       -> dense_fog = 1
  no_fog            above 200 m, enough reports incl. peak fog hours -> dense_fog = 0
  uncertain_no_fog  above 200 m, but 2+ peak fog hours (02-06) missing: fog may have been missed
  unlabelled        fewer than 6 reported hours                      -> no label
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ml.config import FOG_THRESHOLD_M, UNCERTAIN_MIN_PEAK_HOURS, UNCERTAIN_RULE, UNCERTAIN_WEIGHT

STATUSES = ("fog", "no_fog", "uncertain_no_fog", "unlabelled")


def build_labels(nights: pd.DataFrame, rule: str = UNCERTAIN_RULE) -> pd.DataFrame:
    if rule not in ("drop", "keep", "weight"):
        raise ValueError(f"unknown rule {rule!r}; use drop, keep or weight")
    n = nights.copy()
    n["night"] = pd.to_datetime(n["night"])
    labelable = n["labelable"].astype(str).str.lower().eq("true")
    fog = labelable & (n["min_visibility_m"] <= FOG_THRESHOLD_M)
    uncertain = labelable & ~fog & (n["peak_hours_reported"] < UNCERTAIN_MIN_PEAK_HOURS)
    n["label_status"] = np.select([~labelable, fog, uncertain], ["unlabelled", "fog", "uncertain_no_fog"], "no_fog")
    n["dense_fog"] = np.where(labelable, fog.astype(float), np.nan)
    n["sample_weight"] = 1.0
    if rule == "drop":
        n.loc[uncertain, "sample_weight"] = 0.0
    elif rule == "weight":
        n.loc[uncertain, "sample_weight"] = UNCERTAIN_WEIGHT
    n.loc[~labelable, "sample_weight"] = 0.0
    n["use_for_training"] = n["sample_weight"] > 0
    return n.rename(columns={"min_visibility_m": "night_min_vis_m", "hours_reported": "night_hours_reported",
                             "peak_hours_reported": "night_peak_hours_reported"})[
        ["station", "night", "dense_fog", "label_status", "sample_weight", "use_for_training",
         "night_min_vis_m", "night_hours_reported", "night_peak_hours_reported"]]
