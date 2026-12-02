"""Pandera schemas.

- RAW_METAR: structure of downloaded airport reports (critical: a station failing it is skipped)
- HOURLY_CONTRACT: the agreed hourly record that Module 2 reads (critical: must always pass)
- FORECAST_CONTRACT: hourly weather forecast + CAMS per airport (critical)
"""
from __future__ import annotations

import pandera.pandas as pa
from pandera.pandas import Check, Column

from ml.config import RANGES


def _rng(name: str) -> Check:
    lo, hi = RANGES[name]
    return Check.in_range(lo, hi)


def raw_metar(stations: list[str]) -> pa.DataFrameSchema:
    return pa.DataFrameSchema(
        {
            "station": Column(str, Check.isin(stations), nullable=False),
            "utc": Column(str, Check.str_matches(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}"), nullable=False),
            "vsby": Column(float, nullable=True, coerce=True),
            "tmpf": Column(float, nullable=True, coerce=True),
            "dwpf": Column(float, nullable=True, coerce=True),
            "relh": Column(float, nullable=True, coerce=True),
            "sknt": Column(float, nullable=True, coerce=True),
        },
        strict=False,
        name="raw_metar",
    )


def hourly_contract(stations: list[str]) -> pa.DataFrameSchema:
    return pa.DataFrameSchema(
        {
            "station": Column(str, Check.isin(stations)),
            "timestamp_local": Column(str, Check.str_matches(r"^\d{4}-\d{2}-\d{2}T\d{2}:00:00\+05:00$")),
            "visibility_m": Column(float, _rng("visibility_m"), nullable=True),
            "temp_c": Column(float, _rng("temp_c"), nullable=True),
            "dewpoint_c": Column(float, _rng("dewpoint_c"), nullable=True),
            "rh": Column(float, _rng("rh"), nullable=True),
            "wind_kt": Column(float, _rng("wind_kt"), nullable=True),
            "n_reports": Column(int, Check.ge(1)),
            "wx_codes": Column(str, nullable=True),
            "quality_flag": Column(str, nullable=False),
        },
        unique=["station", "timestamp_local"],
        strict=True,
        ordered=True,
        name="hourly_contract",
    )


def forecast_contract(stations: list[str]) -> pa.DataFrameSchema:
    return pa.DataFrameSchema(
        {
            "station": Column(str, Check.isin(stations)),
            "timestamp_local": Column(str, Check.str_matches(r"^\d{4}-\d{2}-\d{2}T\d{2}:00:00\+05:00$")),
            "fc_temp_c": Column(float, _rng("fc_temp_c"), nullable=True),
            "fc_rh": Column(float, _rng("fc_rh"), nullable=True),
            "fc_dewpoint_c": Column(float, _rng("fc_dewpoint_c"), nullable=True),
            "fc_wind_kmh": Column(float, _rng("fc_wind_kmh"), nullable=True),
            "fc_cloud_pct": Column(float, _rng("fc_cloud_pct"), nullable=True),
            "fc_visibility_m": Column(float, _rng("fc_visibility_m"), nullable=True),
            "pm25": Column(float, _rng("pm25"), nullable=True),
        },
        unique=["station", "timestamp_local"],
        strict=True,
        ordered=True,
        name="forecast_contract",
    )
