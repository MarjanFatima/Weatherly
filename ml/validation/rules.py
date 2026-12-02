"""Data-quality rules. Each function returns cleaned data plus a list of RuleResult.

Severity:
  critical - the run fails (exit code 1) and downstream steps should stop
  warning  - the run passes with warnings; affected rows are flagged
  info     - recorded for the report only
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from ml.config import (COVERAGE_FAIL, COVERAGE_WARN, COVERAGE_WINDOW_DAYS, DEWPOINT_TOLERANCE_C, FOG_CODES,
                       HOURLY_RULE, JUMP_M, MIN_NIGHT_HOURS, NIGHT_END_H, NIGHT_START_H, PEAK_FOG_HOURS, RANGES, STUCK_BELOW_M,
                       STUCK_RUN, TZ)

MILES_TO_M = 1609.34
HOURLY_COLUMNS = ["station", "timestamp_local", "visibility_m", "temp_c", "dewpoint_c", "rh", "wind_kt",
                  "n_reports", "wx_codes", "quality_flag"]
FORECAST_COLUMNS = ["station", "timestamp_local", "fc_temp_c", "fc_rh", "fc_dewpoint_c", "fc_wind_kmh",
                    "fc_cloud_pct", "fc_visibility_m", "pm25"]


@dataclass
class RuleResult:
    rule: str
    scope: str
    severity: str
    status: str      # pass | warn | fail
    count: int
    detail: str

    def as_dict(self):
        return asdict(self)


def _status(bad: int, severity: str) -> str:
    if bad == 0:
        return "pass"
    return "fail" if severity == "critical" else "warn"


def _iso_local(ts: pd.Series) -> pd.Series:
    """Naive local hours -> '2025-12-18T05:00:00+05:00' (Pakistan has no daylight saving)."""
    return ts.dt.strftime("%Y-%m-%dT%H:00:00") + "+05:00"


# ----------------------------------------------------------------------------- METAR
def clean_metar(raw: pd.DataFrame, station: str, hourly_rule: str = HOURLY_RULE):
    res: list[RuleResult] = []
    df = raw.copy()
    n0 = len(df)
    df = df.drop_duplicates("utc", keep="last")
    dups = n0 - len(df)
    res.append(RuleResult("duplicate_reports", station, "warning", _status(dups, "warning"), dups,
                          "repeated timestamps removed"))

    df["utc_ts"] = pd.to_datetime(df["utc"], utc=True, errors="coerce")
    bad_ts = int(df["utc_ts"].isna().sum())
    res.append(RuleResult("unparseable_timestamps", station, "warning", _status(bad_ts, "warning"), bad_ts,
                          "rows dropped"))
    df = df.dropna(subset=["utc_ts"]).sort_values("utc_ts").reset_index(drop=True)

    df["visibility_m"] = pd.to_numeric(df["vsby"], errors="coerce") * MILES_TO_M
    df["temp_c"] = (pd.to_numeric(df["tmpf"], errors="coerce") - 32) / 1.8
    df["dewpoint_c"] = (pd.to_numeric(df["dwpf"], errors="coerce") - 32) / 1.8
    df["rh"] = pd.to_numeric(df["relh"], errors="coerce")
    df["wind_kt"] = pd.to_numeric(df["sknt"], errors="coerce")
    flags = pd.Series([[] for _ in range(len(df))], index=df.index)

    def add_flag(mask, name):
        for i in df.index[mask]:
            flags.at[i] = flags.at[i] + [name]

    for col in ["visibility_m", "temp_c", "dewpoint_c", "rh", "wind_kt"]:
        lo, hi = RANGES[col]
        out = df[col].notna() & ~df[col].between(lo, hi)
        n = int(out.sum())
        add_flag(out, f"{col}_out_of_range")
        df.loc[out, col] = np.nan
        res.append(RuleResult(f"range_{col}", station, "warning", _status(n, "warning"), n,
                              f"outside {lo}-{hi}; set to missing"))

    dew = (df["dewpoint_c"] - df["temp_c"]) > DEWPOINT_TOLERANCE_C
    n = int(dew.sum())
    add_flag(dew, "dewpoint_above_temp")
    df.loc[dew, ["dewpoint_c", "rh"]] = np.nan
    res.append(RuleResult("dewpoint_above_temperature", station, "warning", _status(n, "warning"), n,
                          "physically impossible; dew point and humidity set to missing"))

    miss = df["visibility_m"].isna().mean() if len(df) else 0
    res.append(RuleResult("missing_visibility", station, "warning", "warn" if miss > 0.01 else "pass",
                          int(df["visibility_m"].isna().sum()), f"{miss:.2%} of reports"))

    gap_min = df["utc_ts"].diff().dt.total_seconds() / 60
    jump = (gap_min <= 60) & (df["visibility_m"].diff().abs() > JUMP_M)
    n = int(jump.sum())
    add_flag(jump, "visibility_jump")
    res.append(RuleResult("visibility_jump", station, "info", "pass", n,
                          f"change > {JUMP_M} m within an hour; flagged, kept"))

    v = df["vsby"]
    run_id = (v != v.shift()).cumsum()
    run_len = df.groupby(run_id)["vsby"].transform("size")
    has_fog = df["wxcodes"].astype(str).str.contains("|".join(FOG_CODES), regex=True, na=False)
    run_has_fog = has_fog.groupby(run_id).transform("any")
    long_low = v.notna() & (run_len >= STUCK_RUN) & (df["visibility_m"] < STUCK_BELOW_M)
    accepted = long_low & run_has_fog
    stuck = long_low & ~run_has_fog
    add_flag(stuck, "stuck_suspect")
    res.append(RuleResult("stuck_low_visibility", station, "warning", _status(int(stuck.sum()), "warning"),
                          int(stuck.sum()), f"{STUCK_RUN}+ identical reports below {STUCK_BELOW_M} m with no fog "
                          f"code; {int(accepted.sum())} more accepted as persistent fog (FG/BR reported)"))

    df["flag"] = flags.apply(lambda f: ";".join(sorted(set(f))))
    df["hour"] = df["utc_ts"].dt.tz_convert(TZ).dt.tz_localize(None).dt.floor("h")

    if hourly_rule == "first":
        g = df.groupby("hour", sort=True).head(1).set_index("hour")
        hourly = g[["visibility_m", "temp_c", "dewpoint_c", "rh", "wind_kt"]].copy()
        hourly["n_reports"] = df.groupby("hour").size()
        hourly["wx_codes"] = g["wxcodes"]
        hourly["quality_flag"] = g["flag"]
    else:
        g = df.groupby("hour", sort=True)
        hourly = pd.DataFrame({
            "visibility_m": g["visibility_m"].min(),
            "temp_c": g["temp_c"].mean(), "dewpoint_c": g["dewpoint_c"].mean(),
            "rh": g["rh"].mean(), "wind_kt": g["wind_kt"].mean(),
            "n_reports": g.size(),
            "wx_codes": g["wxcodes"].agg(lambda s: " ".join(sorted({c for x in s.dropna().astype(str)
                                                                     for c in x.split()})) or None),
            "quality_flag": g["flag"].agg(lambda s: ";".join(sorted({f for x in s for f in x.split(";") if f}))),
        })
    hourly["quality_flag"] = hourly["quality_flag"].fillna("")
    mv = hourly["visibility_m"].isna()
    hourly.loc[mv, "quality_flag"] = (hourly.loc[mv, "quality_flag"] + ";missing_visibility").str.strip(";")
    hourly["quality_flag"] = hourly["quality_flag"].replace("", "ok")
    hourly = hourly.reset_index().rename(columns={"hour": "time_naive"})
    hourly.insert(0, "station", station)
    hourly["timestamp_local"] = _iso_local(hourly["time_naive"])
    hourly["n_reports"] = hourly["n_reports"].astype(int)
    hourly = hourly.round({"visibility_m": 0, "temp_c": 2, "dewpoint_c": 2, "rh": 1, "wind_kt": 1})
    hourly["wx_codes"] = hourly["wx_codes"].astype(object).where(hourly["wx_codes"].notna(), None)
    return hourly, res, df


def reporting_interval(df: pd.DataFrame, station: str, seasons: dict) -> list[RuleResult]:
    """Median minutes between reports per season; warn if it changes between seasons."""
    meds = {}
    for name, (a, b) in seasons.items():
        seg = df[(df["utc_ts"] >= pd.Timestamp(a, tz="UTC")) & (df["utc_ts"] <= pd.Timestamp(b, tz="UTC"))]
        if len(seg) > 100:
            meds[name] = float(seg["utc_ts"].diff().dt.total_seconds().median() / 60)
    changed = len({round(m) for m in meds.values()}) > 1
    detail = ", ".join(f"{k}: {v:.0f} min" for k, v in meds.items())
    return [RuleResult("reporting_interval_change", station, "warning", "warn" if changed else "pass",
                       int(changed), (detail + ("; frequency changed, so fog counts are not fully comparable "
                                                 "across seasons" if changed else "")) or "no seasons with data")]


def night_coverage(hourly: pd.DataFrame, station: str) -> tuple[pd.DataFrame, list[RuleResult]]:
    t = hourly["time_naive"]
    h = hourly[((t.dt.hour >= NIGHT_START_H) | (t.dt.hour <= NIGHT_END_H)) & hourly["visibility_m"].notna()]
    day = h["time_naive"].dt.normalize()
    night = day.where(h["time_naive"].dt.hour >= NIGHT_START_H, day - pd.Timedelta(days=1))
    peak = h["time_naive"].dt.hour.isin(PEAK_FOG_HOURS)
    cov = h.assign(peak=peak).groupby(night).agg(hours_reported=("visibility_m", "size"),
                                                 peak_hours_reported=("peak", "sum"),
                                                 min_visibility_m=("visibility_m", "min"))
    full = pd.date_range(cov.index.min(), cov.index.max(), freq="D") if len(cov) else pd.DatetimeIndex([])
    cov = cov.reindex(full).fillna({"hours_reported": 0, "peak_hours_reported": 0})
    cov["hours_reported"] = cov["hours_reported"].astype(int)
    cov["peak_hours_reported"] = cov["peak_hours_reported"].astype(int)
    cov["labelable"] = cov["hours_reported"] >= MIN_NIGHT_HOURS
    cov.index.name = "night"
    cov = cov.reset_index()
    cov.insert(0, "station", station)
    season = cov[cov["night"].dt.month.isin([10, 11, 12, 1, 2, 3])]
    thin = int((~season["labelable"]).sum())
    share = thin / max(len(season), 1)
    res = [RuleResult("thin_nights", station, "warning", "warn" if share > 0.02 else "pass", thin,
                      f"{share:.1%} of fog-season nights have fewer than {MIN_NIGHT_HOURS} reported hours "
                      f"(no fog label for those nights)")]
    lab = season[season["labelable"]]
    gappy = int((lab["peak_hours_reported"] < len(PEAK_FOG_HOURS) - 1).sum())
    gshare = gappy / max(len(lab), 1)
    res.append(RuleResult("peak_fog_hours_missing", station, "warning", "warn" if gshare > 0.10 else "pass", gappy,
                          f"{gshare:.1%} of labelled fog-season nights miss 2+ of the peak fog hours "
                          f"({PEAK_FOG_HOURS[0]:02d}:00-{PEAK_FOG_HOURS[-1]:02d}:59); fog may be under-counted there"))
    return cov, res


def recent_coverage(hourly: pd.DataFrame, station: str, as_of: pd.Timestamp) -> list[RuleResult]:
    """Share of the last N days' hours with a visibility report (as_of is naive local time)."""
    start = as_of - pd.Timedelta(days=COVERAGE_WINDOW_DAYS)
    seg = hourly[(hourly["time_naive"] > start) & (hourly["time_naive"] <= as_of) & hourly["visibility_m"].notna()]
    share = seg["time_naive"].nunique() / (COVERAGE_WINDOW_DAYS * 24)
    status = "fail" if share < COVERAGE_FAIL else ("warn" if share < COVERAGE_WARN else "pass")
    return [RuleResult("recent_coverage", station, "critical" if share < COVERAGE_FAIL else "warning", status,
                       int(round(share * 100)), f"{share:.0%} of hours reported in the {COVERAGE_WINDOW_DAYS} days "
                       f"to {as_of:%Y-%m-%d %H:%M}")]


# ----------------------------------------------------------------------------- Forecasts
def clean_forecast(history: pd.DataFrame, cams: pd.DataFrame, station: str):
    res: list[RuleResult] = []
    if history.empty:
        return pd.DataFrame(columns=FORECAST_COLUMNS), [RuleResult("forecast_history_present", station, "warning",
                                                                   "warn", 1, "no archived forecasts stored")]
    fc = history.rename(columns={"temperature_2m": "fc_temp_c", "relative_humidity_2m": "fc_rh",
                                 "dew_point_2m": "fc_dewpoint_c", "wind_speed_10m": "fc_wind_kmh",
                                 "cloud_cover": "fc_cloud_pct", "visibility": "fc_visibility_m"})
    if not cams.empty:
        fc = fc.merge(cams[["time_local", "pm2_5"]].rename(columns={"pm2_5": "pm25"}), on="time_local", how="left")
    for c in FORECAST_COLUMNS[2:]:
        if c not in fc:
            fc[c] = np.nan
        fc[c] = pd.to_numeric(fc[c], errors="coerce").astype(float)
    t = pd.to_datetime(fc["time_local"], errors="coerce")
    fc = fc[t.notna()].copy()
    fc["time_naive"] = t[t.notna()].dt.floor("h")
    fc = fc.drop_duplicates("time_naive", keep="last").sort_values("time_naive")

    for c in FORECAST_COLUMNS[2:]:
        lo, hi = RANGES[c]
        out = fc[c].notna() & ~fc[c].between(lo, hi)
        fc.loc[out, c] = np.nan
        res.append(RuleResult(f"range_{c}", station, "warning", _status(int(out.sum()), "warning"), int(out.sum()),
                              f"outside {lo}-{hi}; set to missing"))
    dew = (fc["fc_dewpoint_c"] - fc["fc_temp_c"]) > DEWPOINT_TOLERANCE_C
    fc.loc[dew, ["fc_dewpoint_c", "fc_rh"]] = np.nan
    res.append(RuleResult("forecast_dewpoint_above_temperature", station, "warning",
                          _status(int(dew.sum()), "warning"), int(dew.sum()), "set to missing"))
    expected = pd.date_range(fc["time_naive"].min(), fc["time_naive"].max(), freq="h")
    gaps = len(expected) - len(fc)
    res.append(RuleResult("forecast_missing_hours", station, "warning", _status(gaps, "warning"), gaps,
                          f"hours missing between {expected.min():%Y-%m-%d} and {expected.max():%Y-%m-%d}"))
    for c in FORECAST_COLUMNS[2:]:
        share = fc[c].isna().mean()
        res.append(RuleResult(f"forecast_nulls_{c}", station, "warning", "warn" if share > 0.05 else "pass",
                              int(fc[c].isna().sum()), f"{share:.1%} missing"))
    fc = fc.round({c: 2 for c in FORECAST_COLUMNS[2:]})
    fc["station"] = station
    fc["timestamp_local"] = _iso_local(fc["time_naive"])
    return fc[FORECAST_COLUMNS].reset_index(drop=True), res


def check_live_issue(issue: pd.DataFrame, station: str, now_local: pd.Timestamp) -> list[RuleResult]:
    t = pd.to_datetime(issue["time_local"], errors="coerce")
    ahead = int((t > now_local).sum())
    return [RuleResult("live_forecast_horizon", station, "warning", "pass" if ahead >= 48 else "warn", ahead,
                       f"{ahead} future hours in the latest issue (need 48 for tonight and tomorrow night)")]
