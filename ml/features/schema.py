"""Pandera schema for the nightly feature datasets (the contract Module 3 reads)."""
from __future__ import annotations

import pandera.pandas as pa
from pandera.pandas import Check, Column

from ml.features.builder import CALENDAR, FORECAST, OBS, RECENT
from ml.features.labels import STATUSES


def nightly_schema() -> pa.DataFrameSchema:
    num = {c: Column(float, nullable=True) for c in RECENT + OBS + FORECAST + ["doy_sin", "doy_cos"]}
    return pa.DataFrameSchema(
        {
            "station": Column(str),
            "night": Column("datetime64[ns]"),
            "horizon": Column(int, Check.isin([1, 2])),
            "issue_time": Column("datetime64[ns]"),
            "inputs_known_by": Column("datetime64[ns]", nullable=True),
            "season": Column(str, Check.str_matches(r"^\d{4}-\d{2}$")),
            "split": Column(str, Check.isin(["train", "test", "live", "unused"])),
            "dense_fog": Column(float, Check.isin([0.0, 1.0]), nullable=True),
            "label_status": Column(str, Check.isin(list(STATUSES))),
            "use_for_training": Column(bool),
            "sample_weight": Column(float, Check.in_range(0, 1)),
            "night_min_vis_m": Column(float, nullable=True),
            "night_hours_reported": Column(float, nullable=True),
            "night_peak_hours_reported": Column(float, nullable=True),
            **num,
            "last_night_fog": Column(float, Check.isin([0.0, 1.0]), nullable=True),
            "fog_nights_prev3": Column(float, Check.in_range(0, 3), nullable=True),
            "obs_rh": Column(float, Check.in_range(0, 100), nullable=True),
            "station_code": Column(int, Check.ge(0)),
        },
        unique=["station", "night", "horizon"],
        strict=True,
        name="nightly_features",
    )
