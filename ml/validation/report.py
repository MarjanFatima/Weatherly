"""Validation report: JSON for machines (CI, monitoring), Markdown for people."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from ml.validation.rules import RuleResult


def overall_status(results: list[RuleResult]) -> str:
    if any(r.status == "fail" for r in results):
        return "fail"
    if any(r.status == "warn" for r in results):
        return "warn"
    return "pass"


def write(results: list[RuleResult], out_dir: Path, meta: dict) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    status = overall_status(results)
    run_at = pd.Timestamp.now(tz="UTC")
    payload = {"run_at": run_at.isoformat(), "status": status, **meta,
               "counts": {s: sum(r.status == s for r in results) for s in ("pass", "warn", "fail")},
               "results": [r.as_dict() for r in results]}
    stem = f"validation_{run_at:%Y%m%dT%H%M%S}"
    (out_dir / f"{stem}.json").write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    df = pd.DataFrame([r.as_dict() for r in results])
    lines = [f"# Validation report — {status.upper()}", "",
             f"Run at {run_at:%Y-%m-%d %H:%M} UTC · data fingerprint `{meta.get('data_fingerprint')}` · "
             f"stations {', '.join(meta.get('stations', []))}", ""]
    for k, v in meta.get("outputs", {}).items():
        lines.append(f"- {k}: {v}")
    lines += ["", f"Checks: {payload['counts']['pass']} pass, {payload['counts']['warn']} warn, "
                  f"{payload['counts']['fail']} fail", ""]
    for label, sub in (("Failures", df[df.status == "fail"]), ("Warnings", df[df.status == "warn"])):
        lines += [f"## {label}", ""]
        lines += [sub[["scope", "rule", "count", "detail"]].to_markdown(index=False) if len(sub) else "None.", ""]
    lines += ["## All checks", "", df[["scope", "rule", "severity", "status", "count", "detail"]].to_markdown(index=False)]
    md = "\n".join(lines)
    (out_dir / f"{stem}.md").write_text(md, encoding="utf-8")
    (out_dir / "validation_latest.md").write_text(md, encoding="utf-8")
    (out_dir / "validation_latest.json").write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return payload
