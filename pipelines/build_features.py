"""Module 2 entry point: validated data -> nightly feature datasets.

  python -m pipelines.build_features                      # training datasets for both horizons
  python -m pipelines.build_features --rule keep          # keep uncertain "no fog" nights (default: drop)
  python -m pipelines.build_features --live 2026-12-18    # model inputs for one issue day (tonight + tomorrow)

Batch outputs (data/features/):
  nightly_h1.csv   tonight: one row per airport-night, issued 15:00 the same day
  nightly_h2.csv   tomorrow night: issued 15:00 the day before
  manifest.json    inputs' fingerprint, settings, row counts, feature list (log it with every MLflow run)

Live output: data/features/live_<date>.csv, built from the latest live forecast issued by 15:00 that day.
Both modes call the same builder, so live inputs are built exactly like training inputs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pandas as pd

from ml.config import HORIZONS, ISSUE_HOUR, UNCERTAIN_RULE, load_stations, paths
from ml.features import builder
from ml.features.labels import build_labels
from ml.features.schema import nightly_schema
from ml.ingestion import storage
from ml.validation import rules


def _read_validated():
    v = paths().validated
    missing = [f for f in ("metar_hourly.csv", "forecast_hourly.csv", "night_coverage.csv") if not (v / f).exists()]
    if missing:
        raise SystemExit(f"missing {missing} in {v}; run `python -m pipelines.validate` first")
    return (pd.read_csv(v / "metar_hourly.csv"), pd.read_csv(v / "forecast_hourly.csv"),
            pd.read_csv(v / "night_coverage.csv"))


def _fingerprint(files) -> str:
    h = hashlib.sha256()
    for f in files:
        h.update(Path(f).read_bytes())
    return h.hexdigest()[:12]


def _git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip() or None
    except Exception:
        return None


def build_training(rule: str = UNCERTAIN_RULE) -> dict:
    hourly, forecast, nights = _read_validated()
    labels = build_labels(nights, rule)
    out_dir = paths().data / "features"
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = {"created_at": pd.Timestamp.now(tz="UTC").isoformat(), "git_commit": _git_commit(),
                "validated_fingerprint": _fingerprint(sorted(paths().validated.glob("*.csv"))),
                "uncertain_rule": rule, "forecast_source": "archived (latest run per hour)",
                "features": builder.FEATURES, "datasets": {}}
    for h in HORIZONS:
        df = builder.build(hourly, forecast, labels, h)
        builder.check_no_leakage(df)
        nightly_schema().validate(df, lazy=True)
        f = out_dir / f"nightly_h{h}.csv"
        df.to_csv(f, index=False)
        trainable = df[df["use_for_training"]]
        manifest["datasets"][f.name] = {
            "rows": len(df),
            "train_rows": int((trainable["split"] == "train").sum()),
            "train_fog_nights": int(trainable.loc[trainable["split"] == "train", "dense_fog"].sum()),
            "test_rows": int((trainable["split"] == "test").sum()),
            "test_fog_nights": int(trainable.loc[trainable["split"] == "test", "dense_fog"].sum()),
            "dropped_uncertain_train": int(((df["split"] == "train") & (df["label_status"] == "uncertain_no_fog")
                                            & ~df["use_for_training"]).sum()),
            "by_station_train": trainable[trainable["split"] == "train"].groupby("station").size().to_dict(),
        }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
    return manifest


def build_live(issue_date: str) -> pd.DataFrame:
    """Model inputs for tonight (h=1) and tomorrow night (h=2) as of 15:00 on issue_date."""
    hourly, _, nights = _read_validated()
    labels = build_labels(nights)
    day = pd.Timestamp(issue_date)
    issue_time = day + pd.Timedelta(hours=ISSUE_HOUR)
    frames = []
    for st in load_stations()["station"]:
        issues = sorted((paths().raw / "forecast_live" / st).glob("issued_*.csv"))
        issues = [f for f in issues if pd.Timestamp(f.stem.split("_")[1]) <= issue_time]
        if not issues:
            print(f"  {st}: no live forecast issued by {issue_time:%Y-%m-%d %H:%M}; skipped")
            continue
        fc, _ = rules.clean_forecast(pd.read_csv(issues[-1]), storage.read_raw("cams", st), st)
        for h in HORIZONS:
            night = day + pd.Timedelta(days=h - 1)
            frames.append(builder.build(hourly[hourly["station"] == st], fc, labels[labels["station"] == st], h,
                                        targets=pd.DataFrame({"station": [st], "night": [night]})))
    if not frames:
        raise SystemExit("no live forecasts found; run `python -m pipelines.ingest incremental` first")
    df = pd.concat(frames, ignore_index=True)
    builder.check_no_leakage(df)
    out = paths().data / "features" / f"live_{day:%Y-%m-%d}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)
    return df


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rule", choices=["drop", "keep", "weight"], default=UNCERTAIN_RULE)
    ap.add_argument("--live", metavar="YYYY-MM-DD", help="build model inputs for one issue day instead")
    a = ap.parse_args(argv)
    if a.live:
        df = build_live(a.live)
        print(f"live inputs for {a.live}: {len(df)} rows -> data/features/live_{a.live}.csv")
        return 0
    m = build_training(a.rule)
    print(f"feature datasets built (rule: {a.rule}, data {m['validated_fingerprint']})")
    for name, s in m["datasets"].items():
        print(f"  {name}: train {s['train_rows']} rows ({s['train_fog_nights']} fog), "
              f"test {s['test_rows']} rows ({s['test_fog_nights']} fog), "
              f"{s['dropped_uncertain_train']} uncertain training nights dropped")
    print("  manifest: data/features/manifest.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
