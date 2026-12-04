"""Response formats of the API: the contract the dashboard (Module 6) and any alerts read."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class StationForecast(BaseModel):
    station: str
    horizon: int = Field(description="1 = tonight, 2 = tomorrow night")
    night: str
    p_fog: float = Field(description="calibrated chance of dense fog (visibility 200 m or less)")
    model: str


class StationsResponse(BaseModel):
    issue_date: str
    data_source: Literal["live", "archive", "missing"]
    stations: list[StationForecast]


class CorridorAdvice(BaseModel):
    corridor: str
    name: str
    motorway: str
    horizon: int
    night: str | None
    confidence: Literal["high", "medium", "low"]
    alternative: str
    airports: dict[str, float | None]
    advice: Literal["send", "hold_or_reroute"] | None = Field(description="null when there is no forecast")
    p_fog: float | None
    driven_by: str | None = Field(description="airport with the highest fog chance on this section")
    risk_level: Literal["high", "moderate", "some", "low"] | None = None
    expected_cost_send_pkr: float | None = None
    cost_hold_pkr: float | None = None
    saving_if_hold_pkr: int | None = Field(None, description="negative when sending is cheaper")
    reasons: list[str]
    message: list[str] = Field(description="ready-made lines for the dashboard and alerts")


class CorridorsResponse(BaseModel):
    issue_date: str
    data_source: Literal["live", "archive", "missing"]
    corridors: list[CorridorAdvice]


class Health(BaseModel):
    status: str
    models: dict
    hold_cost_pkr: float
    stuck_cost_pkr: float
    hold_when_fog_chance_above: float
    languages: list[str]


class Scorecard(BaseModel):
    start: str
    end: str
    nights: int
    totals: dict | None = None
    corridors: list[dict]
    note: str | None = None
