"""The cost model: turns fog forecasts into PKR for one truck on one night.

Every airport-night ends one of four ways:

                        fog came                      no fog
  advised hold/reroute  hold cost (avoided stuck)     hold cost (unnecessary hold)
  advised send          STUCK COST                    nothing

The advice itself is a simple money comparison, made every day at 3pm:
  expected cost of sending   = chance of fog x stuck cost
  cost of holding/rerouting  = hold cost
  -> hold/reroute when sending is expected to cost more, i.e. when chance of fog > hold cost / stuck cost

The same functions serve the back-test (evaluation report), the API (daily advice) and the live scorecard.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

SEND, HOLD = "send", "hold_or_reroute"


@dataclass(frozen=True)
class CostModel:
    hold_pkr: float
    stuck_pkr: float
    hold_breakdown: dict
    stuck_breakdown: dict

    @classmethod
    def from_params(cls, b: dict) -> "CostModel":
        """Build the two totals from the itemised figures in params.yaml (`business`)."""
        rate, diesel = b["truck_time_pkr_per_hour"], b["diesel_pkr_per_litre"]
        h, s = b["hold"], b["stuck"]
        hold = {"truck time": h["delay_hours"] * rate, "driver allowance": h["driver_allowance_pkr"]}
        stuck = {"truck time": s["delay_hours"] * rate,
                 "idling diesel": s["delay_hours"] * s["idling_litres_per_hour"] * diesel,
                 "driver allowance": s["driver_allowance_pkr"], "late delivery": s["late_delivery_pkr"],
                 "accident risk": s["accident_risk_pkr"]}
        return cls(float(sum(hold.values())), float(sum(stuck.values())), hold, stuck)

    @classmethod
    def from_ratio(cls, hold_pkr: float, ratio: float) -> "CostModel":
        return cls(hold_pkr, hold_pkr * ratio, {"total": hold_pkr}, {"total": hold_pkr * ratio})

    @property
    def break_even(self) -> float:
        """Chance of fog above which holding is cheaper than sending."""
        return self.hold_pkr / self.stuck_pkr

    def advise(self, p_fog) -> pd.DataFrame:
        """Daily advice for each forecast, with both expected costs shown in PKR."""
        p = np.asarray(p_fog, float)
        send_cost = p * self.stuck_pkr
        return pd.DataFrame({"p_fog": p, "expected_cost_send_pkr": send_cost.round(),
                             "cost_hold_pkr": self.hold_pkr,
                             "advice": np.where(send_cost > self.hold_pkr, HOLD, SEND)})

    def replay(self, fog, hold) -> dict:
        """What a run of decisions would have cost, given what actually happened."""
        fog, hold = np.asarray(fog).astype(bool), np.asarray(hold).astype(bool)
        holds, stuck = int(hold.sum()), int((~hold & fog).sum())
        return {"holds": holds, "needed_holds": int((hold & fog).sum()), "unnecessary_holds": int((hold & ~fog).sum()),
                "times_stuck": stuck, "cost_pkr": holds * self.hold_pkr + stuck * self.stuck_pkr}


def compare(costs: CostModel, fog, strategies: dict) -> pd.DataFrame:
    """Total cost of each strategy, plus the two reference points: always send and a perfect forecast."""
    fog = np.asarray(fog).astype(bool)
    rows = {"Always send (no forecast)": costs.replay(fog, np.zeros_like(fog)),
            **{name: costs.replay(fog, hold) for name, hold in strategies.items()},
            "Perfect forecast": costs.replay(fog, fog)}
    df = pd.DataFrame(rows).T
    worst, best = df.loc["Always send (no forecast)", "cost_pkr"], df.loc["Perfect forecast", "cost_pkr"]
    df["saved_vs_always_send"] = 1 - df["cost_pkr"] / worst
    df["share_of_possible_savings"] = (worst - df["cost_pkr"]) / (worst - best) if worst > best else np.nan
    return df
