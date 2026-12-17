"""Ticket builder: Conservative / Balanced / Higher-risk.

Principles
* Only qualified candidates (see value_detection.engine) can be used.
* Never two legs from the same event: those outcomes are correlated (e.g. home
  win & over 2.5) and multiplying their probabilities would be wrong. Legs from
  different events are treated as independent; that assumption is printed on
  every ticket. If a correlation matrix is supplied, the joint probability is
  computed by Monte Carlo (Gaussian copula) instead of a product.
* Each leg carries a model-uncertainty band; tickets must have a non-negative
  *pessimistic* EV within their risk tolerance. Legs are never added just to
  raise the total odds: a combination is only chosen if it beats the smaller
  combinations on uncertainty-adjusted expected log growth.
"""
from __future__ import annotations

import itertools
import math
from dataclasses import asdict, dataclass, field

import numpy as np

from ..probability_engine.monte_carlo import ticket_win_probability
from ..value_detection.engine import BetCandidate

NO_BET_MESSAGE = "NO QUALIFIED BETS TODAY."


@dataclass
class TicketProfile:
    name: str
    max_legs: int
    min_leg_prob: float
    min_ticket_prob: float
    max_total_odds: float
    min_pessimistic_ev: float
    min_confidence: float
    min_data_quality: float
    kelly_share: float          # fraction of the Kelly stake (before global fractional Kelly)


PROFILES = {
    "conservative": TicketProfile("conservative", 2, 0.55, 0.40, 3.5, 0.0, 65, 70, 1.0),
    "balanced": TicketProfile("balanced", 3, 0.42, 0.18, 8.0, -0.02, 58, 62, 0.6),
    "higher_risk": TicketProfile("higher_risk", 4, 0.30, 0.06, 25.0, -0.06, 55, 60, 0.35),
}


@dataclass
class Ticket:
    category: str
    legs: list[dict]
    total_odds: float
    est_prob: float
    prob_method: str
    est_ev: float
    pessimistic_ev: float
    growth: float
    suggested_stake_fraction: float
    risks: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def leg_sd(c: BetCandidate) -> float:
    """Uncertainty of the adjusted probability (absolute). Wider when confidence/data quality are low."""
    return 0.02 + 0.05 * (1 - c.confidence / 100) + 0.03 * (1 - c.data_quality / 100)


def _leg_dict(c: BetCandidate) -> dict:
    return {"event_id": c.event_id, "event": c.event_label, "sport": c.sport, "league": c.league,
            "start_time": c.start_time, "market": c.market, "selection": c.selection, "line": c.line,
            "selection_label": c.selection_label, "odds": c.odds, "model_prob": round(c.model_prob, 4),
            "adjusted_prob": round(c.adjusted_prob, 4), "implied_prob": round(c.implied_prob, 4),
            "fair_market_prob": None if c.fair_market_prob is None else round(c.fair_market_prob, 4),
            "ev": round(c.ev, 4), "confidence": c.confidence, "data_quality": c.data_quality,
            "rationale": c.rationale, "risks": [n for n in c.notes if not n.startswith("Model weight source")]}


def evaluate_combo(legs: list[BetCandidate], corr: np.ndarray | None = None) -> dict:
    odds = math.prod(c.odds for c in legs)
    jp = ticket_win_probability([c.adjusted_prob for c in legs], corr)
    p = jp["p_all"]
    p_pess = math.prod(max(c.adjusted_prob - leg_sd(c), 0.01) for c in legs)
    ev = p * odds - 1
    ev_pess = p_pess * odds - 1
    # Kelly fraction for a single binary bet with these odds/probability
    b = odds - 1
    f = max(0.0, (p * b - (1 - p)) / b)
    growth = p * math.log1p(f * b) + (1 - p) * math.log1p(-f) if 0 < f < 1 else 0.0
    return {"odds": odds, "p": p, "method": jp["method"], "ev": ev, "ev_pess": ev_pess, "kelly": f,
            "growth": growth}


def _eligible(c: BetCandidate, prof: TicketProfile) -> bool:
    return (c.qualified and c.adjusted_prob >= prof.min_leg_prob and c.confidence >= prof.min_confidence
            and c.data_quality >= prof.min_data_quality)


def build_tickets(candidates: list[BetCandidate], settings: dict | None = None, top_n: int = 10,
                  max_tickets_per_profile: int = 3) -> dict:
    """candidates: qualified, best-per-event. Returns {"message", "tickets": {profile: [Ticket]}}"""
    settings = settings or {}
    pool = [c for c in candidates if c.qualified]
    # distinct events only
    seen, uniq = set(), []
    for c in sorted(pool, key=lambda c: c.rank_score, reverse=True):
        if c.event_id not in seen:
            uniq.append(c)
            seen.add(c.event_id)
    pool = uniq[:top_n]
    result: dict = {"message": None, "tickets": {k: [] for k in PROFILES}, "pool_size": len(pool)}
    if not pool:
        result["message"] = NO_BET_MESSAGE
        return result
    for name, prof in PROFILES.items():
        max_legs = int(settings.get(f"tickets.{name}_max_legs", prof.max_legs))
        elig = [c for c in pool if _eligible(c, prof)]
        options = []
        for k in range(1, min(max_legs, len(elig)) + 1):
            for combo in itertools.combinations(elig, k):
                if len({c.event_id for c in combo}) < k:
                    continue
                e = evaluate_combo(list(combo))
                if (e["p"] < prof.min_ticket_prob or e["odds"] > prof.max_total_odds
                        or e["ev_pess"] < prof.min_pessimistic_ev or e["ev"] <= 0):
                    continue
                options.append((combo, e))
        # Only keep a k-leg ticket if it beats every one of its (k-1)-leg sub-tickets on growth:
        # no legs added purely to inflate the odds.
        index = {frozenset(c.event_id for c in combo): e for combo, e in options}
        filtered = []
        for combo, e in options:
            ids = frozenset(c.event_id for c in combo)
            if len(combo) > 1:
                subs = [index.get(ids - {i}) for i in ids]
                if any(s is None or s["growth"] >= e["growth"] for s in subs):
                    continue
            filtered.append((combo, e))
        filtered.sort(key=lambda x: (x[1]["growth"], x[1]["ev_pess"]), reverse=True)
        used_events: set[int] = set()
        for combo, e in filtered:
            ids = {c.event_id for c in combo}
            if name != "conservative" and ids & used_events:
                continue   # diversify: don't reuse an event across tickets of the same profile
            if name == "conservative" and len(combo) > 1 and ids & used_events:
                continue
            risks = []
            if len(combo) > 1:
                risks.append(f"All {len(combo)} legs must win; one miss loses the ticket.")
            if any(c.data_quality < 80 for c in combo):
                risks.append("At least one leg has incomplete data (e.g. no line-up/injury information).")
            if e["ev_pess"] < 0:
                risks.append(f"Pessimistic EV is negative ({e['ev_pess']:+.1%}): value depends on the model being right.")
            leagues = [c.league for c in combo]
            if len(set(leagues)) < len(leagues):
                risks.append("Several legs from the same league/day: common factors (weather, refereeing trends) may correlate them.")
            t = Ticket(category=name, legs=[_leg_dict(c) for c in combo], total_odds=round(e["odds"], 2),
                       est_prob=round(e["p"], 4), prob_method=e["method"], est_ev=round(e["ev"], 4),
                       pessimistic_ev=round(e["ev_pess"], 4), growth=round(e["growth"], 5),
                       suggested_stake_fraction=round(e["kelly"] * prof.kelly_share
                                                      * float(settings.get("risk.kelly_fraction", 0.25)), 4),
                       risks=risks,
                       assumptions=["Legs come from different events and are treated as independent.",
                                    "Probabilities are model estimates, not certainties."])
            result["tickets"][name].append(t)
            used_events |= ids
            if len(result["tickets"][name]) >= max_tickets_per_profile:
                break
    if not any(result["tickets"].values()):
        result["message"] = ("Qualified bets exist individually, but none fit any ticket profile's risk limits. "
                             "Singles may be reviewed in Value Bets.")
    return result
