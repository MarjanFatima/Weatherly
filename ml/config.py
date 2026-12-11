"""Settings for Clear Rasta Module 1 (ingestion and validation).

Paths default to the repository's data/ folder. Set RASTACLEAR_DATA to use another
folder (tests do this). Thresholds come from the data-quality profile of snapshot v1.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
TZ = "Asia/Karachi"

# --- Sources -----------------------------------------------------------------
IEM_URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
OM_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
OM_HIST_FORECAST_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
OM_AIR_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"

METAR_VARS = ["vsby", "tmpf", "dwpf", "relh", "sknt", "wxcodes"]
FORECAST_VARS = ["temperature_2m", "relative_humidity_2m", "dew_point_2m",
                 "wind_speed_10m", "cloud_cover", "visibility"]
CAMS_VARS = ["pm2_5"]

IEM_PAUSE_S = 3.0            # pause between archive requests (the archive rate-limits by IP)
INCREMENTAL_OVERLAP_H = 48   # re-fetch the last 48 h so late or corrected reports are picked up
LIVE_FORECAST_DAYS = 3

# --- Validation thresholds -----------------------------------------------------
RANGES = {  # physically plausible ranges; values outside are set to missing and flagged
    "visibility_m": (0, 20_000),
    "temp_c": (-15, 55),
    "dewpoint_c": (-40, 40),
    "rh": (0, 100),
    "wind_kt": (0, 100),
    "fc_temp_c": (-15, 55),
    "fc_rh": (0, 100),
    "fc_dewpoint_c": (-40, 40),
    "fc_wind_kmh": (0, 200),
    "fc_cloud_pct": (0, 100),
    "fc_visibility_m": (0, 100_000),
    "pm25": (0, 1_500),
}
DEWPOINT_TOLERANCE_C = 1.0    # dew point above temperature by more than this is impossible
JUMP_M = 5_000                # visibility change larger than this within an hour is flagged
STUCK_RUN = 24                # identical low-visibility reports in a row before flagging
STUCK_BELOW_M = 1_000
FOG_CODES = ("FG", "BR")      # a stuck run with these weather codes is accepted as persistent fog
NIGHT_START_H, NIGHT_END_H = 20, 8
MIN_NIGHT_HOURS = 6           # nights with fewer reported hours get no fog label
PEAK_FOG_HOURS = (2, 3, 4, 5, 6)  # local hours when dense fog usually peaks
COVERAGE_WARN = 0.90          # share of expected hours in the checked window
COVERAGE_FAIL = 0.50
COVERAGE_WINDOW_DAYS = 7
STALE_AFTER_H = {"metar": 3, "forecast": 30, "cams": 30}
HOURLY_RULE = "min"           # "min": lowest visibility of all reports in the hour; "first": first report only


# --- Module 2: night dataset and features ---------------------------------------
FOG_THRESHOLD_M = 200          # dense fog: lowest night visibility of 200 m or less
ISSUE_HOUR = 15                # forecasts are issued at 15:00 local
OBS_HOUR = ISSUE_HOUR - 1      # latest complete hour before issue (14:00-14:59)
HORIZONS = (1, 2)              # 1 = tonight, 2 = tomorrow night
UNCERTAIN_PEAK_MIN = 4         # a "no fog" night with fewer peak-hour reports (of 5) is uncertain
UNCERTAIN_POLICY = "drop"      # drop | weight | keep  (agreed default: drop uncertain no-fog nights)
UNCERTAIN_WEIGHT = 0.5         # used when UNCERTAIN_POLICY == "weight"
FOG_SEASON_MONTHS = (10, 11, 12, 1, 2, 3)
TEST_START, TEST_END = "2025-11-01", "2026-02-28"   # frozen test season (train = fog-season nights before TEST_START)
LIVE_START = "2026-10-01"                            # nights from here on are "live" (monitoring, retraining)
LEAKAGE_SAMPLE = 60            # rows re-built from truncated data in each dataset build


@dataclass(frozen=True)
class Paths:
    data: Path

    @property
    def raw(self) -> Path: return self.data / "raw"
    @property
    def validated(self) -> Path: return self.data / "validated"
    @property
    def state_file(self) -> Path: return self.data / "state" / "ingest_state.json"
    @property
    def registry(self) -> Path: return self.data / "registry" / "stations.csv"
    @property
    def features(self) -> Path: return self.data / "features"
    @property
    def reports(self) -> Path: return self.data.parent / "reports" if self.data == ROOT / "data" else self.data / "reports"


def env(name: str, default=None):
    """Read setting RASTACLEAR_<name>. The old SMOGREADY_<name> (from before the rename) still works as a fallback."""
    return os.environ.get(f"RASTACLEAR_{name}") or os.environ.get(f"SMOGREADY_{name}") or default


def paths() -> Paths:
    return Paths(Path(env("DATA", ROOT / "data")))


def load_stations(active_only: bool = True) -> pd.DataFrame:
    p = paths().registry
    if not p.exists():  # fall back to the repository's registry
        p = ROOT / "data" / "registry" / "stations.csv"
    st = pd.read_csv(p)
    st["active"] = st["active"].astype(str).str.lower().eq("true")
    return st[st["active"]].reset_index(drop=True) if active_only else st

# --- Module 2: labels and features ---------------------------------------------
FOG_THRESHOLD_M = 200          # dense fog = visibility of 200 m or less (closure range)
ISSUE_HOUR = 15                # forecasts are issued at 15:00 local time
OBS_HOURS = (14, 13, 12)       # observation hour used at issue time, first available (14:00-14:59 is the
                               # latest complete hour; the 15:00 row would include reports after 15:00)
HORIZONS = (1, 2)              # 1 = tonight, 2 = tomorrow night
UNCERTAIN_MIN_PEAK_HOURS = 4   # a "no fog" night with fewer reports in the peak fog hours is uncertain
UNCERTAIN_RULE = "drop"        # drop | keep | weight  (how uncertain "no fog" nights are used in training)
UNCERTAIN_WEIGHT = 0.5         # sample weight when UNCERTAIN_RULE = "weight"
FOG_SEASON_MONTHS = (10, 11, 12, 1, 2, 3)
TRAIN_END = "2025-10-31"       # training = fog-season nights before the test season
TEST_START, TEST_END = "2025-11-01", "2026-02-28"   # frozen test season (as in the feasibility test)
