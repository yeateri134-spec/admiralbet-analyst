"""Shared domain types used across modules."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

# Canonical market keys. Adding a market = adding a key here + a mapping in the
# AdmiralBet market parser + a derivation in the sport's model.
MARKETS: dict[str, dict] = {
    "1X2": {"label": "Final result (1X2)", "selections": ["1", "X", "2"], "has_line": False},
    "DC": {"label": "Double chance", "selections": ["1X", "X2", "12"], "has_line": False},
    "OU": {"label": "Total goals over/under", "selections": ["O", "U"], "has_line": True},
    "BTTS": {"label": "Both teams to score", "selections": ["Y", "N"], "has_line": False},
    "ML": {"label": "Match winner (no draw)", "selections": ["1", "2"], "has_line": False},
    "TOTAL": {"label": "Total points over/under", "selections": ["O", "U"], "has_line": True},
    "SPREAD": {"label": "Handicap (home line)", "selections": ["1", "2"], "has_line": True},
}

# Markets whose selections are mutually exclusive and exhaustive -> can be de-vigged together.
COMPLETE_MARKETS = {"1X2", "OU", "BTTS", "ML", "TOTAL", "SPREAD"}


def selection_label(market: str, selection: str, line: float | None) -> str:
    names = {
        ("1X2", "1"): "Home win", ("1X2", "X"): "Draw", ("1X2", "2"): "Away win",
        ("DC", "1X"): "Home or draw", ("DC", "X2"): "Draw or away", ("DC", "12"): "Home or away",
        ("BTTS", "Y"): "Both teams score - Yes", ("BTTS", "N"): "Both teams score - No",
        ("ML", "1"): "Home / player 1", ("ML", "2"): "Away / player 2",
    }
    if market in ("OU", "TOTAL"):
        return f"{'Over' if selection == 'O' else 'Under'} {line}"
    if market == "SPREAD":
        return f"{'Home' if selection == '1' else 'Away'} {line:+g}" if line is not None else selection
    return names.get((market, selection), f"{market}:{selection}")


@dataclass(frozen=True)
class OutcomeKey:
    market: str
    selection: str
    line: float | None = None

    def as_tuple(self) -> tuple:
        return (self.market, self.selection, self.line)


@dataclass
class OfferedOdd:
    market: str
    selection: str
    line: float | None
    odds: float
    status: str | None = None          # data_collection.odds_quality; None = not assessed (engine unit tests, studies)
    seen_at: str | None = None         # last time the price was seen on offer
    origin: str | None = None
    reason: str | None = None          # why the status is not VERIFIED or MANUAL
    snapshot_id: int | None = None


@dataclass
class EventOffer:
    """One event as offered by a bookmaker, with its odds."""
    source: str
    source_event_id: str
    sport: str                 # football | tennis | basketball
    league: str | None
    start_time: datetime
    home: str
    away: str
    odds: list[OfferedOdd] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ModelPrediction:
    """What a sport model returns for one event.

    probs maps (market, selection, line) -> probability. A model returns None
    instead of a prediction when it does not have enough data.
    """
    sport: str
    model_version: str
    probs: dict[tuple, float]
    confidence: float            # 0-100, model's trust in its own estimate
    data_quality: float          # 0-100, completeness/recency of input data
    details: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
