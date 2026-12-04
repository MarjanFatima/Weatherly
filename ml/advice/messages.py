"""The sentences dispatchers read. One template set per language; English only for now.

To add a language (e.g. Urdu), add a dict with the same keys to TEMPLATES and have a native
speaker review it. Everything else (numbers, decisions) stays the same.
"""
from __future__ import annotations

TEMPLATES = {
    "en": {
        "tonight": "tonight",
        "tomorrow": "tomorrow night",
        "hold_title": "🔴 {name}, {when}: HOLD or reroute via {alternative}",
        "hold_saving": "Holding saves about PKR {saving:,} per truck on average.",
        "hold_risk": ("{level} fog risk: {nights} like this one get dense fog, and if the motorway closes, a stuck truck "
                      "costs about PKR {stuck:,}. Holding costs about PKR {hold:,}."),
        "send_title": "🟢 {name}, {when}: SEND",
        "send_risk": "{level} fog risk: {nights} like this one {verb} dense fog. Holding would cost more than the risk is worth.",
        "why": "Why: {reasons}.",
        "low_confidence": ("This stretch is far from the nearest airport, so the forecast is less certain. "
                           "Check motorway police updates (130) before departure."),
        "tomorrow_note": "We'll update this forecast at 3pm tomorrow.",
        "missing_title": "⚪ {name}, {when}: NO FORECAST",
        "missing_body": ("Today's weather data hasn't arrived yet. Use your usual judgement and check motorway "
                         "police updates (130)."),
        "levels": {"high": "High", "moderate": "Moderate", "some": "Some", "low": "Low"},
        "nights_one": "about 1 night in 10",
        "nights_many": "about {k} nights in 10",
        "nights_few": "fewer than 1 night in 10",
        "verb_one": "gets",
        "verb_many": "get",
    },
}
LANGUAGES = tuple(TEMPLATES)


def templates(language: str) -> dict:
    if language not in TEMPLATES:
        raise ValueError(f"language {language!r} not available yet; choose from {', '.join(LANGUAGES)}")
    return TEMPLATES[language]


def risk_level(p: float, break_even: float) -> str:
    if p >= 0.5:
        return "high"
    if p > break_even:
        return "moderate"
    return "some" if p >= 0.15 else "low"


def nights_phrase(p: float, t: dict) -> tuple[str, str]:
    """'about 6 nights in 10' plus the matching verb."""
    k = int(round(p * 10))
    if k < 1:
        return t["nights_few"], t["verb_one"]
    if k == 1:
        return t["nights_one"], t["verb_one"]
    return t["nights_many"].format(k=k), t["verb_many"]
