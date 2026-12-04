"""The shared feature builder: the ONLY code that turns validated data into model inputs.

Training (thousands of past nights) and live forecasting (tonight) both call build(), so the
inputs a live model sees are built exactly like the ones it was trained on.

For a target night N and horizon h, the forecast is issued at 15:00 on day D = N - (h - 1):
  h = 1  tonight          issued 15:00 on N
  h = 2  tomorrow night   issued 15:00 on N - 1
Every input must be known by the issue time. Each row records `inputs_known_by`, the latest moment
any observation it uses was available, and check_no_leakage() fails if that is after the issue time.

Night N runs from 20:00 on N to 08:59 on N + 1 (local time).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ml.config import (FOG_SEASON_MONTHS, FOG_THRESHOLD_M, ISSUE_HOUR, NIGHT_END_H, NIGHT_START_H, OBS_HOURS,
                       TEST_END, TEST_START, TRAIN_END)

RECENT = ["last_night_min_vis_m", "last_night_fog", "fog_nights_prev3", "min_vis_prev7_m"]
OBS = ["obs_temp_c", "obs_dewpoint_dep_c", "obs_rh", "obs_wind_kt", "obs_vis_m"]
FORECAST = ["fc_temp_mean_c", "fc_rh_mean", "fc_rh_max", "fc_dewpoint_dep_mean_c", "fc_dewpoint_dep_min_c",
            "fc_wind_mean_kmh", "fc_cloud_mean_pct", "fc_vis_min_m", "fc_pm25_mean"]
CALENDAR = ["doy_sin", "doy_cos", "station_code"]
FEATURES = RECENT + OBS + FORECAST + CALENDAR
STATION_ORDER = ["OPLA", "OPIS", "OPFA", "OPMT", "OPST", "OPSR"]   # fixed codes; never reorder


def _local(ts: pd.Series) -> pd.Series:
    """'2025-12-18T05:00:00+05:00' -> naive local timestamp."""
    return pd.to_datetime(ts.astype(str).str[:19])


def _night_of(t: pd.Series) -> pd.Series:
    d = t.dt.normalize()
    return d.where(t.dt.hour >= NIGHT_START_H, d - pd.Timedelta(days=1))


def season_of(night: pd.Series) -> pd.Series:
    y = night.dt.year.where(night.dt.month >= 7, night.dt.year - 1)
    return y.astype(str) + "-" + (y + 1).astype(str).str[2:]


def night_forecast(forecast: pd.DataFrame) -> pd.DataFrame:
    """Aggregate hourly forecasts to one row per station-night (20:00-08:59)."""
    f = forecast.copy()
    f["t"] = _local(f["timestamp_local"])
    f = f[(f["t"].dt.hour >= NIGHT_START_H) | (f["t"].dt.hour <= NIGHT_END_H)]
    f["night"] = _night_of(f["t"])
    f["dep"] = f["fc_temp_c"] - f["fc_dewpoint_c"]
    g = f.groupby(["station", "night"])
    out = pd.DataFrame({
        "fc_temp_mean_c": g["fc_temp_c"].mean(), "fc_rh_mean": g["fc_rh"].mean(), "fc_rh_max": g["fc_rh"].max(),
        "fc_dewpoint_dep_mean_c": g["dep"].mean(), "fc_dewpoint_dep_min_c": g["dep"].min(),
        "fc_wind_mean_kmh": g["fc_wind_kmh"].mean(), "fc_cloud_mean_pct": g["fc_cloud_pct"].mean(),
        "fc_vis_min_m": g["fc_visibility_m"].min(), "fc_pm25_mean": g["pm25"].mean(),
    })
    return out.reset_index()


def build(hourly: pd.DataFrame, forecast: pd.DataFrame, labels: pd.DataFrame, horizon: int,
          targets: pd.DataFrame | None = None) -> pd.DataFrame:
    """Build one row per (station, target night) for a horizon.

    hourly    validated metar_hourly.csv (Module 1)
    forecast  forecasts for the nights: forecast_hourly.csv (archived) or a live issue (same columns)
    labels    output of build_labels()
    targets   optional DataFrame [station, night] to build only those rows (live use); default: every night
    """
    if horizon < 1:
        raise ValueError("horizon must be 1 or more")
    h = hourly.copy()
    h["t"] = _local(h["timestamp_local"])
    fc_n = night_forecast(forecast)
    rows = []
    for st, lab in labels.groupby("station"):
        lab = lab.set_index("night").sort_index()
        idx = pd.date_range(lab.index.min(), lab.index.max() + pd.Timedelta(days=horizon), freq="D")
        lab = lab.reindex(idx)
        d = pd.DataFrame(index=idx)
        d.index.name = "night"
        d["station"] = st
        d["horizon"] = horizon
        issue_day = d.index - pd.Timedelta(days=horizon - 1)
        d["issue_time"] = issue_day + pd.Timedelta(hours=ISSUE_HOUR)

        # recent nights: the latest complete night at issue time is N - h (it ended 09:00 on the issue day)
        usable = lab["label_status"].isin(["fog", "no_fog", "uncertain_no_fog"])
        vis = lab["night_min_vis_m"].where(usable)
        prev = vis.shift(horizon)
        d["last_night_min_vis_m"] = prev
        d["last_night_fog"] = (prev <= FOG_THRESHOLD_M).astype(float).where(prev.notna())
        d["fog_nights_prev3"] = (prev <= FOG_THRESHOLD_M).astype(float).where(prev.notna()).rolling(3, min_periods=1).sum()
        d["min_vis_prev7_m"] = prev.rolling(7, min_periods=3).min()
        last_night_end = (d.index - pd.Timedelta(days=horizon) + pd.Timedelta(days=1, hours=NIGHT_END_H + 1))
        last_night_end = pd.Series(last_night_end, index=d.index).where(prev.notna())

        # conditions at issue time: the latest complete observation hour before 15:00 on the issue day
        hs = h[h["station"] == st].set_index("t")
        obs = pd.DataFrame(index=d.index, columns=OBS + ["obs_end"], dtype=float)
        obs["obs_end"] = pd.NaT
        for hr in reversed(OBS_HOURS):   # later hours overwrite earlier ones, so the latest available wins
            when = pd.DatetimeIndex(issue_day) + pd.Timedelta(hours=hr)
            got = hs.reindex(when)
            ok = got["visibility_m"].notna().to_numpy() | got["temp_c"].notna().to_numpy()
            vals = pd.DataFrame({
                "obs_temp_c": got["temp_c"].to_numpy(), "obs_dewpoint_dep_c": (got["temp_c"] - got["dewpoint_c"]).to_numpy(),
                "obs_rh": got["rh"].to_numpy(), "obs_wind_kt": got["wind_kt"].to_numpy(), "obs_vis_m": got["visibility_m"].to_numpy(),
            }, index=d.index)
            obs.loc[ok, OBS] = vals.loc[ok, OBS]
            obs.loc[ok, "obs_end"] = (when + pd.Timedelta(hours=1))[ok]
        d[OBS] = obs[OBS].astype(float)
        d["inputs_known_by"] = pd.concat([last_night_end, pd.to_datetime(obs["obs_end"])], axis=1).max(axis=1)

        # labels for the target night itself (never used as inputs)
        for c in ["dense_fog", "label_status", "sample_weight", "use_for_training", "night_min_vis_m",
                  "night_hours_reported", "night_peak_hours_reported"]:
            d[c] = lab[c]
        rows.append(d.reset_index())

    out = pd.concat(rows, ignore_index=True)
    out = out.merge(fc_n, on=["station", "night"], how="left")
    doy = out["night"].dt.day_of_year
    out["doy_sin"] = np.sin(2 * np.pi * doy / 365.25)
    out["doy_cos"] = np.cos(2 * np.pi * doy / 365.25)
    out["station_code"] = out["station"].map({s: i for i, s in enumerate(STATION_ORDER)}).astype(int)
    out["season"] = season_of(out["night"])
    out["split"] = assign_split(out)
    out["label_status"] = out["label_status"].fillna("unlabelled")
    out["use_for_training"] = out["use_for_training"].fillna(False).astype(bool)
    out["sample_weight"] = out["sample_weight"].fillna(0.0)
    if targets is not None:
        t = targets.assign(night=pd.to_datetime(targets["night"]))
        out = out.merge(t[["station", "night"]], on=["station", "night"], how="inner")
    cols = (["station", "night", "horizon", "issue_time", "inputs_known_by", "season", "split", "dense_fog",
             "label_status", "use_for_training", "sample_weight", "night_min_vis_m", "night_hours_reported",
             "night_peak_hours_reported"] + FEATURES)
    return out[cols].sort_values(["station", "night"]).reset_index(drop=True)


def assign_split(df: pd.DataFrame) -> pd.Series:
    season_month = df["night"].dt.month.isin(FOG_SEASON_MONTHS)
    split = pd.Series("unused", index=df.index)
    split[season_month & (df["night"] <= pd.Timestamp(TRAIN_END))] = "train"
    split[(df["night"] >= pd.Timestamp(TEST_START)) & (df["night"] <= pd.Timestamp(TEST_END))] = "test"
    split[season_month & (df["night"] > pd.Timestamp(TEST_END))] = "live"
    return split


def check_no_leakage(df: pd.DataFrame) -> None:
    """Fail if any row uses an observation that was not available at its issue time."""
    known = pd.to_datetime(df["inputs_known_by"])
    bad = known.notna() & (known > pd.to_datetime(df["issue_time"]))
    if bad.any():
        ex = df.loc[bad, ["station", "night", "horizon", "issue_time", "inputs_known_by"]].head(3).to_dict("records")
        raise AssertionError(f"{int(bad.sum())} rows use data from after their issue time, e.g. {ex}")
