#!/usr/bin/env python3
"""
Fog and visibility feasibility check (logistics version of Clear Rasta)
=====================================================================

Question: can we forecast the low-visibility nights that close Punjab's motorways
one and two nights ahead, well enough to beat simple baselines?

Checks:
  1. Station coverage  - Do Punjab airports report visibility through the night?
  2. Fog nights        - Are there enough low-visibility nights to learn from?
  3. Closure check     - Do nights with reported motorway closures show low visibility?
  4. Back-test         - Does LightGBM beat "same as last night" and climatology?

Data (all free, no keys needed):
  - Airport weather reports (METAR), from the Iowa Environmental Mesonet archive
  - Open-Meteo historical weather forecasts (and archive as a fallback)
  - Open-Meteo CAMS PM2.5 (smog as an input)

Usage:
  python visibility_check.py
  python visibility_check.py --fog-m 1000 --refresh

Downloads are cached in ./visibility_out/cache; results go to ./visibility_out/report.md.
"""

from __future__ import annotations

import argparse
import time
from datetime import datetime
from io import StringIO
from pathlib import Path

import numpy as np
import pandas as pd
import requests

# ----------------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------------
STATIONS = {  # ICAO code: (city, motorway corridor it represents)
    "OPLA": ("Lahore", "M-2 / M-3 / M-11 (Lahore end)"),
    "OPIS": ("Islamabad", "M-2 (Islamabad end)"),
    "OPFA": ("Faisalabad", "M-3 / M-4"),
    "OPMT": ("Multan", "M-4 / M-5"),
    "OPST": ("Sialkot", "M-11 (Sialkot end)"),
}
TZ = "Asia/Karachi"
DEFAULT_START = "2022-10-01"
DEFAULT_END = "2026-11-20"
SEASONS = {  # fog seasons
    "2022-23": ("2022-11-01", "2023-02-28"),
    "2023-24": ("2023-11-01", "2024-02-29"),
    "2024-25": ("2024-11-01", "2025-02-28"),
    "2025-26": ("2025-11-01", "2026-02-28"),
    "2026-27 so far": ("2026-11-01", "2026-11-20"),
}
TEST_SEASON = "2025-26"
NIGHT_START_H, NIGHT_END_H = 20, 8          # a night runs 20:00 to 08:59 next day, local time
ISSUE_HOUR = 15                              # forecasts issued at 15:00 local
DEFAULT_FOG_M = 1000                         # fog
DENSE_FOG_M = 200                            # dense fog, the range where motorways close

# Motorway closures reported in the news (date of the report; we check that night and the one before)
REPORTED_CLOSURES = [
    ("2025-12-20", "Arab News: M-2 and M-11 sections closed Saturday night"),
    ("2025-12-31", "Daily Times: M-2, M-3, M-4 closed; M-11 closed to heavy vehicles"),
    ("2026-01-06", "Dawn: M-4 and M-11 closed around 8pm"),
]

# Pass criteria
MIN_STATIONS = 3
MIN_NIGHT_COVERAGE = 0.70
MIN_FOG_NIGHTS_TEST = 40          # station-nights below the fog threshold in the test season
MIN_CLOSURES_MATCHED = 2

IEM = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
OM_HIST_FC = "https://historical-forecast-api.open-meteo.com/v1/forecast"
OM_ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
OM_AIR = "https://air-quality-api.open-meteo.com/v1/air-quality"
WX_VARS = ["temperature_2m", "relative_humidity_2m", "dew_point_2m", "wind_speed_10m", "cloud_cover"]

SESSION = requests.Session()
SESSION.headers["User-Agent"] = "smogready-visibility-feasibility/1.0"


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------
def log(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def http_get(url, params=None, as_json=True, tries=5):
    last = None
    for attempt in range(1, tries + 1):
        try:
            r = SESSION.get(url, params=params, timeout=180)
        except requests.RequestException as e:
            last = e
            log(f"  network error ({e.__class__.__name__}), retrying in {5 * attempt}s")
            time.sleep(5 * attempt)
            continue
        if r.status_code == 429 or r.status_code >= 500:
            last = RuntimeError(f"HTTP {r.status_code}")
            log(f"  HTTP {r.status_code}, retrying in {15 * attempt}s")
            time.sleep(15 * attempt)
            continue
        if r.status_code == 400:
            raise ValueError(f"HTTP 400 from {url}: {r.text[:200]}")
        r.raise_for_status()
        return r.json() if as_json else r.text
    raise RuntimeError(f"Giving up on {url}: {last}")


def verdict(ok):
    return "SKIPPED" if ok is None else ("PASS" if ok else "FAIL")


# ----------------------------------------------------------------------------
# Fetchers (cached)
# ----------------------------------------------------------------------------
def fetch_metar(station, start, end, cache: Path) -> pd.DataFrame:
    f = cache / f"metar_{station}.csv"
    if f.exists():
        df = pd.read_csv(f)
        df["utc"] = pd.to_datetime(df["utc"], utc=True)
        return df
    parts = []
    s, e = pd.Timestamp(start), pd.Timestamp(end)
    for y in range(s.year, e.year + 1):
        a = max(s, pd.Timestamp(f"{y}-01-01"))
        b = min(e + pd.Timedelta(days=1), pd.Timestamp(f"{y + 1}-01-01"))
        params = [("station", station), ("tz", "Etc/UTC"), ("format", "onlycomma"), ("latlon", "yes"),
                  ("missing", "M"), ("trace", "T"), ("report_type", "3"), ("report_type", "4"),
                  ("sts", a.strftime("%Y-%m-%dT00:00Z")), ("ets", b.strftime("%Y-%m-%dT00:00Z"))]
        for v in ("vsby", "tmpf", "dwpf", "relh", "sknt", "wxcodes"):
            params.append(("data", v))
        txt = http_get(IEM, params=params, as_json=False)
        time.sleep(2)  # be polite to the archive
        if txt.strip():
            parts.append(pd.read_csv(StringIO(txt), comment="#", na_values=["M", "T"], low_memory=False))
    if not parts:
        return pd.DataFrame()
    df = pd.concat(parts, ignore_index=True)
    df = df.rename(columns={"valid": "utc"})
    df["utc"] = pd.to_datetime(df["utc"], utc=True, errors="coerce")
    df = df.dropna(subset=["utc"]).drop_duplicates("utc").sort_values("utc")
    df.to_csv(f, index=False)
    return df


def fetch_openmeteo(lat, lon, start, end, station, cache: Path):
    """Hourly weather forecasts for the station (historical-forecast API, archive as fallback)."""
    f = cache / f"wx_{station}.csv"
    if f.exists():
        df = pd.read_csv(f, parse_dates=["time"])
        return df.set_index("time"), df.attrs.get("source", "cached")
    base = {"latitude": lat, "longitude": lon, "start_date": start, "end_date": end, "timezone": TZ}
    source = "historical forecasts"
    try:
        js = http_get(OM_HIST_FC, params={**base, "hourly": ",".join(WX_VARS + ["visibility"])})
    except Exception:
        try:
            js = http_get(OM_HIST_FC, params={**base, "hourly": ",".join(WX_VARS)})
        except Exception as ex:
            log(f"  historical forecasts unavailable ({ex}); using actual weather (optimistic)")
            source = "actual weather (optimistic)"
            js = http_get(OM_ARCHIVE, params={**base, "hourly": ",".join(WX_VARS)})
    df = pd.DataFrame(js["hourly"])
    df["time"] = pd.to_datetime(df["time"])
    try:
        aq = http_get(OM_AIR, params={**base, "hourly": "pm2_5"})
        a = pd.DataFrame(aq["hourly"])
        a["time"] = pd.to_datetime(a["time"])
        df = df.merge(a, on="time", how="left")
    except Exception as ex:
        log(f"  CAMS PM2.5 unavailable for {station}: {ex}")
    df.to_csv(f, index=False)
    (cache / f"wx_{station}.source").write_text(source, encoding="utf-8")
    return df.set_index("time"), source


# ----------------------------------------------------------------------------
# Analysis (pure functions, testable offline)
# ----------------------------------------------------------------------------
def hourly_obs(metar: pd.DataFrame) -> pd.DataFrame:
    """Hourly local-time observations: minimum visibility (m) and weather at that hour."""
    m = metar.copy()
    m["vis_m"] = pd.to_numeric(m["vsby"], errors="coerce") * 1609.34
    m["t_c"] = (pd.to_numeric(m["tmpf"], errors="coerce") - 32) / 1.8
    m["td_c"] = (pd.to_numeric(m["dwpf"], errors="coerce") - 32) / 1.8
    m["rh"] = pd.to_numeric(m.get("relh"), errors="coerce")
    m["wind_kt"] = pd.to_numeric(m.get("sknt"), errors="coerce")
    m["local"] = m["utc"].dt.tz_convert(TZ).dt.tz_localize(None).dt.floor("h")
    g = m.groupby("local")
    out = pd.DataFrame({"vis_m": g["vis_m"].min(), "t_c": g["t_c"].mean(), "td_c": g["td_c"].mean(),
                        "rh": g["rh"].mean(), "wind_kt": g["wind_kt"].mean()})
    return out


def night_of(index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """Night label = the date the night starts (20:00); hours 00-08 belong to the previous date."""
    d = index.normalize()
    return d.where(index.hour >= NIGHT_START_H, d - pd.Timedelta(days=1))


def nightly(hourly: pd.DataFrame) -> pd.DataFrame:
    h = hourly[(hourly.index.hour >= NIGHT_START_H) | (hourly.index.hour <= NIGHT_END_H)]
    h = h[h["vis_m"].notna()]
    g = h.groupby(night_of(h.index))
    out = pd.DataFrame({"min_vis_m": g["vis_m"].min(), "night_hours": g["vis_m"].size()})
    out.loc[out["night_hours"] < 6, "min_vis_m"] = np.nan
    out.index.name = "night"
    return out


def night_coverage(nights: pd.DataFrame) -> dict:
    hours_per_night = (24 - NIGHT_START_H) + NIGHT_END_H + 1
    out = {}
    for name, (s, e) in SEASONS.items():
        idx = pd.date_range(s, e, freq="D")
        got = nights["night_hours"].reindex(idx).fillna(0)
        out[name] = float(np.minimum(got, hours_per_night).sum() / (len(idx) * hours_per_night))
    return out


def count_fog(nights_by_station: dict, fog_m: float) -> pd.DataFrame:
    rows = []
    for st, n in nights_by_station.items():
        for name, (s, e) in SEASONS.items():
            seg = n.loc[(n.index >= pd.Timestamp(s)) & (n.index <= pd.Timestamp(e)), "min_vis_m"]
            rows.append({"station": st, "city": STATIONS[st][0], "season": name,
                         "nights_with_data": int(seg.notna().sum()),
                         f"fog nights (<{int(fog_m)} m)": int((seg < fog_m).sum()),
                         f"dense fog nights (<{DENSE_FOG_M} m)": int((seg < DENSE_FOG_M).sum())})
    return pd.DataFrame(rows)


def closure_check(nights_by_station: dict, fog_m: float) -> pd.DataFrame:
    rows = []
    for date, note in REPORTED_CLOSURES:
        d = pd.Timestamp(date)
        row = {"reported": date, "report": note}
        lows = []
        for st, n in nights_by_station.items():
            v = n["min_vis_m"].reindex([d - pd.Timedelta(days=1), d]).min()
            row[STATIONS[st][0]] = "no data" if pd.isna(v) else f"{v:.0f} m"
            if pd.notna(v):
                lows.append(v)
        row["fog seen"] = "yes" if lows and min(lows) < fog_m else "no"
        rows.append(row)
    return pd.DataFrame(rows)


def build_dataset(hourly: pd.DataFrame, nights: pd.DataFrame, wx: pd.DataFrame | None, h: int, fog_m: float):
    """One row per night N for forecast horizon h (1 = issued 15:00 on day N, 2 = on day N-1)."""
    idx = pd.date_range(nights.index.min(), nights.index.max(), freq="D")
    d = pd.DataFrame(index=idx)
    vis = nights["min_vis_m"].reindex(idx)
    d["y"] = (vis < fog_m).astype(float).where(vis.notna())
    # last observed nights before issue time: for h=1 that is night N-1, for h=2 night N-2
    d["last_night_vis"] = vis.shift(h)
    d["last_night_fog"] = (vis.shift(h) < fog_m).astype(float).where(vis.shift(h).notna())
    d["fog_nights_prev3"] = (vis.shift(h) < fog_m).astype(float).rolling(3, min_periods=1).sum()
    d["min_vis_prev7"] = vis.shift(h).rolling(7, min_periods=3).min()
    # observations at issue time (15:00 on day N-h+1)
    at_issue = hourly[hourly.index.hour == ISSUE_HOUR].copy()
    at_issue.index = at_issue.index.normalize() + pd.Timedelta(days=h - 1)
    at_issue = at_issue[~at_issue.index.duplicated()]
    d["obs_t"] = at_issue["t_c"].reindex(idx)
    d["obs_dep"] = (at_issue["t_c"] - at_issue["td_c"]).reindex(idx)   # dew-point depression
    d["obs_rh"] = at_issue["rh"].reindex(idx)
    d["obs_wind"] = at_issue["wind_kt"].reindex(idx)
    d["obs_vis"] = at_issue["vis_m"].reindex(idx)
    # weather forecast for the night itself
    wx_cols = []
    if wx is not None and len(wx):
        w = wx[(wx.index.hour >= NIGHT_START_H) | (wx.index.hour <= NIGHT_END_H)].copy()
        if "temperature_2m" in w and "dew_point_2m" in w:
            w["dep"] = w["temperature_2m"] - w["dew_point_2m"]
        g = w.groupby(night_of(w.index))
        agg = {}
        for c in ("temperature_2m", "relative_humidity_2m", "wind_speed_10m", "cloud_cover", "dep", "pm2_5"):
            if c in w:
                agg[f"fc_{c}_mean"] = g[c].mean()
        if "dep" in w:
            agg["fc_dep_min"] = g["dep"].min()
        if "relative_humidity_2m" in w:
            agg["fc_rh_max"] = g["relative_humidity_2m"].max()
        if "visibility" in w and w["visibility"].notna().any():
            agg["fc_vis_min"] = g["visibility"].min()
        for k, v in agg.items():
            d[k] = v.reindex(idx)
            wx_cols.append(k)
    d["doy_sin"] = np.sin(2 * np.pi * d.index.day_of_year / 365.25)
    d["doy_cos"] = np.cos(2 * np.pi * d.index.day_of_year / 365.25)
    d["week"] = d.index.isocalendar().week.astype(int).values
    return d, wx_cols


def _scores(y, p, thr):
    y = np.asarray(y, float)
    p = np.clip(np.asarray(p, float), 0, 1)
    yes = p >= thr
    hits = int(((yes) & (y == 1)).sum())
    misses = int(((~yes) & (y == 1)).sum())
    fa = int(((yes) & (y == 0)).sum())
    return {
        "Brier": float(np.mean((p - y) ** 2)),
        "hit_rate": hits / (hits + misses) if hits + misses else np.nan,
        "false_alarm_ratio": fa / (hits + fa) if hits + fa else np.nan,
        "CSI": hits / (hits + misses + fa) if hits + misses + fa else np.nan,
        "n_nights": int(len(y)), "n_fog_nights": int(y.sum()),
    }


def _best_threshold(y, p):
    best, best_csi = 0.5, -1
    for t in np.arange(0.1, 0.91, 0.05):
        s = _scores(y, p, t)["CSI"]
        if np.isfinite(s) and s > best_csi:
            best, best_csi = t, s
    return best


def backtest(datasets: dict, wx_cols_by_station: dict, horizons=(1, 2)) -> pd.DataFrame:
    """Pooled over stations: train before the test season, test on it."""
    import lightgbm as lgb
    ts, te = (pd.Timestamp(x) for x in SEASONS[TEST_SEASON])
    rows = []
    for h in horizons:
        frames = []
        for st, (d_by_h, _) in datasets.items():
            d = d_by_h[h].copy()
            d["station_code"] = list(STATIONS).index(st)
            d["station"] = st
            frames.append(d)
        allx = pd.concat(frames)
        allx = allx[allx["y"].notna()]
        allx = allx[allx.index.month.isin([10, 11, 12, 1, 2, 3])]       # fog season months only
        train = allx[allx.index < ts]
        test = allx[(allx.index >= ts) & (allx.index <= te)]
        test = test[test["last_night_fog"].notna()]
        if len(train) < 200 or len(test) < 50 or train["y"].sum() < 20:
            log(f"  h={h}: not enough data (train {len(train)}, test {len(test)}), skipping")
            continue
        common_wx = sorted(set.intersection(*[set(v) for v in wx_cols_by_station.values()])) if wx_cols_by_station else []
        base_cols = ["last_night_vis", "last_night_fog", "fog_nights_prev3", "min_vis_prev7",
                     "obs_t", "obs_dep", "obs_rh", "obs_wind", "obs_vis", "doy_sin", "doy_cos", "station_code"]
        preds = {}
        # Baseline 1: persistence
        preds["Persistence (same as last night)"] = test["last_night_fog"].values
        # Baseline 2: climatology - share of fog nights in that week and station, from training
        clim = train.groupby(["station", "week"])["y"].mean()
        clim_st = train.groupby("station")["y"].mean()
        preds["Climatology (usual for the week)"] = np.array([
            clim.get((s, w), clim_st.get(s, train["y"].mean())) for s, w in zip(test["station"], test["week"])])
        # Baseline 3: weather model visibility, where available
        if "fc_vis_min" in common_wx and test["fc_vis_min"].notna().mean() > 0.8:
            preds["Weather model visibility"] = (test["fc_vis_min"] < FOG_M_RUNTIME).astype(float).values
        # ML models
        variants = {"LightGBM (observations only)": base_cols}
        if common_wx:
            variants["LightGBM + weather forecast"] = base_cols + common_wx
        cut = train.index.sort_values()[int(len(train) * 0.8)]
        for name, cols in variants.items():
            params = dict(objective="binary", n_estimators=400, learning_rate=0.03, num_leaves=15,
                          min_child_samples=20, subsample=0.9, subsample_freq=1, colsample_bytree=0.9,
                          verbose=-1)
            fit_a, val = train[train.index < cut], train[train.index >= cut]
            m_val = lgb.LGBMClassifier(**params).fit(fit_a[cols], fit_a["y"])
            thr = _best_threshold(val["y"], m_val.predict_proba(val[cols])[:, 1]) if val["y"].sum() >= 5 else 0.5
            model = lgb.LGBMClassifier(**params).fit(train[cols], train["y"])
            preds[name] = (model.predict_proba(test[cols])[:, 1], thr)
        for name, p in preds.items():
            if isinstance(p, tuple):
                p, thr = p
            else:
                thr = 0.5 if name != "Climatology (usual for the week)" else _best_threshold(train["y"], np.array([
                    clim.get((s, w), 0) for s, w in zip(train["station"], train["week"])]))
            rows.append({"horizon_nights": h, "model": name, "alert_threshold": round(float(thr), 2),
                         **_scores(test["y"].values, p, thr)})
    return pd.DataFrame(rows)


def judge_backtest(bt: pd.DataFrame):
    if bt.empty:
        return None, "no back-test results"
    notes, ok_all = [], True
    for h in sorted(bt["horizon_nights"].unique()):
        sub = bt[bt["horizon_nights"] == h]
        ml = sub[sub["model"].str.startswith("LightGBM")]
        bl = sub[~sub["model"].str.startswith("LightGBM")]
        best_ml_b, best_bl_b = ml["Brier"].min(), bl["Brier"].min()
        best_ml_c, best_bl_c = ml["CSI"].max(), bl["CSI"].max()
        ok = best_ml_b < best_bl_b and best_ml_c > best_bl_c
        ok_all &= bool(ok)
        notes.append(f"h={h}: Brier {best_ml_b:.3f} vs best baseline {best_bl_b:.3f}; "
                     f"CSI {best_ml_c:.2f} vs {best_bl_c:.2f}")
    return ok_all, "; ".join(notes)


FOG_M_RUNTIME = DEFAULT_FOG_M


# ----------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------
def main():
    global FOG_M_RUNTIME
    ap = argparse.ArgumentParser(description="Fog and visibility feasibility check")
    ap.add_argument("--start", default=DEFAULT_START)
    ap.add_argument("--end", default=DEFAULT_END)
    ap.add_argument("--fog-m", type=float, default=DEFAULT_FOG_M,
                    help="visibility (metres) below which a night counts as foggy (default 1000)")
    ap.add_argument("--out", default="visibility_out")
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()
    FOG_M_RUNTIME = fog_m = args.fog_m

    out = Path(args.out)
    cache = out / "cache"
    if args.refresh and cache.exists():
        for p in cache.glob("*"):
            p.unlink()
    cache.mkdir(parents=True, exist_ok=True)
    summary = []
    report = ["# Fog and visibility feasibility report",
              f"Generated {datetime.now():%Y-%m-%d %H:%M}. Period {args.start} to {args.end}. "
              f"Fog night = minimum visibility below {fog_m:.0f} m between 20:00 and 09:00 local time.", ""]

    # ---- Download -----------------------------------------------------------------
    hourly_by, nights_by, cov_rows, coords = {}, {}, [], {}
    for st, (city, corridor) in STATIONS.items():
        log(f"Airport reports: {st} ({city})")
        try:
            m = fetch_metar(st, args.start, args.end, cache)
        except Exception as ex:
            log(f"  failed: {ex}")
            m = pd.DataFrame()
        if m.empty or "vsby" not in m:
            log(f"  no data for {st}")
            cov_rows.append({"station": st, "city": city, "corridor": corridor, "reports": 0})
            continue
        h = hourly_obs(m)
        n = nightly(h)
        hourly_by[st], nights_by[st] = h, n
        coords[st] = (float(m["lat"].dropna().iloc[0]), float(m["lon"].dropna().iloc[0])) if "lat" in m else None
        cov = night_coverage(n)
        cov_rows.append({"station": st, "city": city, "corridor": corridor, "reports": len(m),
                         **{f"night coverage {k}": round(v, 2) for k, v in cov.items()}})
    cov_df = pd.DataFrame(cov_rows)
    cov_df.to_csv(out / "stations.csv", index=False)

    # ---- Check 1: coverage -------------------------------------------------------------
    col = f"night coverage {TEST_SEASON}"
    good = cov_df[cov_df.get(col, pd.Series(dtype=float)).fillna(0) >= MIN_NIGHT_COVERAGE] if col in cov_df else cov_df.iloc[0:0]
    ok1 = len(good) >= MIN_STATIONS
    summary.append(("1. Station coverage", ok1,
                    f"{len(good)} of {len(STATIONS)} airports report >= {MIN_NIGHT_COVERAGE:.0%} of night hours in "
                    f"{TEST_SEASON} (need {MIN_STATIONS}): {', '.join(good['city']) if len(good) else 'none'}"))
    report += ["## 1. Station coverage (share of night hours with a visibility report)",
               cov_df.to_markdown(index=False), ""]

    if not nights_by:
        summary.append(("2-4", False, "no airport data downloaded; check the station codes and your connection"))
    else:
        # ---- Check 2: fog nights ------------------------------------------------------
        fog = count_fog(nights_by, fog_m)
        fog.to_csv(out / "fog_nights.csv", index=False)
        fog_col = f"fog nights (<{int(fog_m)} m)"
        n_test = int(fog[fog["season"] == TEST_SEASON][fog_col].sum())
        ok2 = n_test >= MIN_FOG_NIGHTS_TEST
        dense = int(fog[fog["season"] == TEST_SEASON][f"dense fog nights (<{DENSE_FOG_M} m)"].sum())
        summary.append(("2. Fog nights", ok2,
                        f"{n_test} station-nights below {fog_m:.0f} m in {TEST_SEASON} (need {MIN_FOG_NIGHTS_TEST}); "
                        f"{dense} below {DENSE_FOG_M} m"))
        report += ["## 2. Fog nights per station and season", fog.to_markdown(index=False), ""]

        # ---- Check 3: reported closures ------------------------------------------------
        cc = closure_check(nights_by, fog_m)
        matched = int((cc["fog seen"] == "yes").sum())
        ok3 = matched >= MIN_CLOSURES_MATCHED
        summary.append(("3. Matches reported closures", ok3,
                        f"{matched} of {len(cc)} reported motorway closures show fog at a nearby airport"))
        report += ["## 3. Reported motorway closures vs. airport visibility (that night or the night before)",
                   cc.to_markdown(index=False), ""]

        # ---- Check 4: back-test ----------------------------------------------------------
        datasets, wx_cols_by, sources = {}, {}, set()
        for st in nights_by:
            wx, src = (None, "none")
            if coords.get(st):
                log(f"Open-Meteo: weather forecasts for {st}")
                try:
                    wx, src = fetch_openmeteo(*coords[st], args.start, args.end, st, cache)
                    sf = cache / f"wx_{st}.source"
                    src = sf.read_text(encoding="utf-8") if sf.exists() else src
                except Exception as ex:
                    log(f"  weather unavailable for {st}: {ex}")
            sources.add(src)
            by_h = {}
            for h in (1, 2):
                d, wx_cols = build_dataset(hourly_by[st], nights_by[st], wx, h, fog_m)
                by_h[h] = d
            wx_cols_by[st] = wx_cols
            datasets[st] = (by_h, wx_cols)
        log("Running back-test")
        bt = backtest(datasets, wx_cols_by)
        bt.round(3).to_csv(out / "backtest.csv", index=False)
        ok4, note4 = judge_backtest(bt)
        summary.append(("4. ML beats baselines", ok4, note4))
        report += [f"## 4. Back-test on {TEST_SEASON} (all stations pooled)",
                   f"Weather inputs: {', '.join(sorted(sources))}. Horizon 1 = tonight, issued 15:00 the same day; "
                   "horizon 2 = tomorrow night. CSI = hits / (hits + misses + false alarms), the standard "
                   "score for fog forecasts.", "",
                   bt.round(3).to_markdown(index=False) if not bt.empty else "No results.", ""]

    lines = ["## Summary", "| Check | Result | Detail |", "|---|---|---|"]
    lines += [f"| {n} | {verdict(o)} | {d} |" for n, o, d in summary]
    report = report[:3] + lines + [""] + report[3:]
    (out / "report.md").write_text("\n".join(report), encoding="utf-8")
    print("\n" + "=" * 78 + "\nSUMMARY\n" + "=" * 78)
    for n, o, d in summary:
        print(f"{verdict(o):8} {n}\n         {d}")
    print(f"\nFull report: {out / 'report.md'}")


if __name__ == "__main__":
    main()
