"""Module 4: airport forecasts -> motorway advice.

  1. each airport gets a calibrated fog chance from the champion model (tonight and tomorrow night)
  2. each motorway section takes the HIGHEST chance among its airports (fog anywhere closes it)
  3. the PKR cost rule turns that chance into advice: send, or hold/reroute via the alternative road
  4. the advice comes with ready-made sentences (any supported language) and the top reasons
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from ml.advice import messages
from ml.advice.reasons import top_reasons
from ml.config import ROOT, paths
from ml.evaluation.business import HOLD, CostModel


@dataclass(frozen=True)
class Corridor:
    id: str
    name: str
    motorway: str
    airports: tuple
    length_km: float
    confidence: str
    alternative: str


def load_corridors(path: Path | None = None) -> list[Corridor]:
    p = path or paths().registry.parent / "corridors.yaml"
    if not p.exists():
        p = ROOT / "data" / "registry" / "corridors.yaml"
    return [Corridor(c["id"], c["name"], c["motorway"], tuple(c["airports"]), float(c["length_km"]),
                     c["confidence"], c["alternative"]) for c in yaml.safe_load(p.read_text())["corridors"]]


def station_forecasts(models: dict, rows: pd.DataFrame) -> pd.DataFrame:
    """rows: feature rows (any horizons). models: {horizon: FogModel}. Adds p_fog and reasons per airport-night."""
    parts = []
    for h, g in rows.groupby("horizon"):
        m = models[int(h)]
        g = g.copy()
        g["p_fog"] = m.predict_proba(g)
        g["model"] = m.name
        parts.append(g)
    return pd.concat(parts) if parts else rows.assign(p_fog=np.nan, model=None)


def corridor_advice(stations: pd.DataFrame, models: dict, costs: CostModel, corridors: list[Corridor],
                    language: str = "en") -> list[dict]:
    """One advice record per corridor and horizon present in `stations` (output of station_forecasts)."""
    t = messages.templates(language)
    out = []
    for h in sorted(stations["horizon"].unique()) if len(stations) else []:
        sh = stations[stations["horizon"] == h].set_index("station")
        night = pd.Timestamp(sh["night"].iloc[0]).date() if len(sh) else None
        when = t["tonight"] if h == 1 else t["tomorrow"]
        for c in corridors:
            have = [a for a in c.airports if a in sh.index and pd.notna(sh.loc[a, "p_fog"])]
            base = {"corridor": c.id, "name": c.name, "motorway": c.motorway, "horizon": int(h),
                    "night": str(night) if night else None, "confidence": c.confidence,
                    "alternative": c.alternative, "airports": {a: (round(float(sh.loc[a, "p_fog"]), 3) if a in have else None)
                                                               for a in c.airports}}
            if not have:
                out.append({**base, "advice": None, "p_fog": None, "driven_by": None, "reasons": [],
                            "message": [t["missing_title"].format(name=c.name, when=when), t["missing_body"]]})
                continue
            driver = max(have, key=lambda a: sh.loc[a, "p_fog"])
            p = float(sh.loc[driver, "p_fog"])
            adv = costs.advise([p]).iloc[0]
            hold = adv["advice"] == HOLD
            row = sh.loc[[driver]].reset_index()
            reasons = top_reasons(models[int(h)], row, pd.Series([hold], index=row.index))[0]
            nights, verb = messages.nights_phrase(p, t)
            level = t["levels"][messages.risk_level(p, costs.break_even)]
            saving = int(round((p * costs.stuck_pkr - costs.hold_pkr) / 100.0) * 100)
            if hold:
                lines = [t["hold_title"].format(name=c.name, when=when, alternative=c.alternative),
                         t["hold_saving"].format(saving=saving),
                         t["hold_risk"].format(level=level, nights=nights, stuck=int(costs.stuck_pkr), hold=int(costs.hold_pkr))]
                if reasons:
                    lines.append(t["why"].format(reasons=", ".join(reasons)))
            else:
                lines = [t["send_title"].format(name=c.name, when=when),
                         t["send_risk"].format(level=level, nights=nights, verb=verb)]
            if c.confidence == "low":
                lines.append(t["low_confidence"])
            if h == 2:
                lines.append(t["tomorrow_note"])
            out.append({**base, "advice": adv["advice"], "p_fog": round(p, 3), "driven_by": driver,
                        "risk_level": messages.risk_level(p, costs.break_even),
                        "expected_cost_send_pkr": float(adv["expected_cost_send_pkr"]), "cost_hold_pkr": costs.hold_pkr,
                        "saving_if_hold_pkr": saving, "reasons": reasons, "message": lines})
    return out
