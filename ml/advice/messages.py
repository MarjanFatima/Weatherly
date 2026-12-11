"""The sentences dispatchers read. One template set per language; English only for now.

To add a language (e.g. Urdu), add a dict with the same keys to TEMPLATES and have a native
speaker review it. Everything else (numbers, decisions) stays the same.
"""
from __future__ import annotations

TEMPLATES = {
    "en": {
        "tonight": "tonight",
        "tomorrow": "tomorrow night",
        # Two short lines per section: line 1 = the decision, line 2 = the alternative route or what to check.
        "hold_title": "🔴 {name}, {when}: HOLD ({pct}% fog chance)",
        "hold_alternative": "Alternative route: {alternative}",
        "send_title": "🟢 {name}, {when}: SEND ({pct}% fog chance)",
        "send_note": "Low risk: holding would cost more than it saves.",
        "low_confidence": "Far from an airport: check motorway police (130) first.",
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
