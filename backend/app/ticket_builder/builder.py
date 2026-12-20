"""Ticket builder: Conservative / Balanced / Higher-risk.

Principles
* Only qualified candidates (see value_detection.engine) can be used.
* Never two legs from the same event: those outcomes are correlated (e.g. home win & over 2.5) and multiplying
  their probabilities would be wrong. Never two legs that involve the same team or player (two matches of one
  team in the same period share its form, injuries and rotation).
* Dependence between legs of DIFFERENT events (audit M2, research.correlation_study):
  - same league, same day: allowed only when a stored correlation study for that sport measured that pair of
    selection types; otherwise the combination is rejected ("no evidence");
  - same day, different leagues: the measured correlation is used when available; an unmeasured pair is treated
    as independent and the ticket says so;
  - different days: treated as independent (stated on the ticket).
  A measured correlation enters as the LOWER bound of its 95% interval, capped at 0, converted to a Gaussian-copula
  correlation at the legs' probabilities; the joint probability is then computed exactly (Genz integration). The
  dependence can therefore only lower a ticket's probability, never raise it. The study's own numbers are shown in
  Model Intelligence and in ELITE_AUDIT_REPORT.md (section 15); nothing here is hard-coded from them.
* Each leg carries a CONSERVATIVE probability: the blend of model and fair market price at the lower
  95% bound of the backtested model weight (value_detection.engine). Every ticket must have a positive
  EV at those conservative probabilities. Legs are never added just to raise the total odds: a
  combination is only chosen if it beats the smaller combinations on expected log growth.
* Stake suggestions use Kelly on the conservative probability, so an uncertain edge gets a smaller
  (often zero) stake. They are labelled EXPERIMENTAL until the paper strategy is validated.
* Exposure per event is capped across ALL tickets and profiles: one event can
  appear in at most `tickets.max_tickets_per_event` tickets and the summed stake
  suggestions on tickets containing it cannot exceed `risk.max_stake_pct`.
"""
from __future__ import annotations

import itertools
import math
from dataclasses import asdict, dataclass, field

import numpy as np

from ..data_collection.sports_data.names import normalize as _normalize_name
from ..probability_engine.monte_carlo import latent_correlation, ticket_win_probability
from ..research.correlation_study import selection_type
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


# min_pessimistic_ev is the minimum EV at the conservative probabilities: never negative.
PROFILES = {
    "conservative": TicketProfile("conservative", 2, 0.55, 0.40, 3.5, 0.0, 65, 70, 1.0),
    "balanced": TicketProfile("balanced", 3, 0.42, 0.18, 8.0, 0.0, 58, 62, 0.6),
    "higher_risk": TicketProfile("higher_risk", 4, 0.30, 0.06, 25.0, 0.0, 55, 60, 0.35),
}
EXPERIMENTAL_STAKE = "EXPERIMENTAL \u00b7 model not validated: stake suggestions are a simulation, not advice"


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
    stake_label: str = EXPERIMENTAL_STAKE

    def to_dict(self) -> dict:
        return asdict(self)


def conservative_prob(c: BetCandidate) -> float:
    """Probability at the lower 95% bound of the model weight. Without it, the fair market probability
    (zero model weight) is used: the most conservative estimate the data supports."""
    if getattr(c, "conservative_prob", None) is not None:
        return float(c.conservative_prob)
    return float(c.fair_market_prob) if c.fair_market_prob is not None else 0.0


def _leg_dict(c: BetCandidate) -> dict:
    return {"event_id": c.event_id, "event": c.event_label, "sport": c.sport, "league": c.league,
            "start_time": c.start_time, "market": c.market, "selection": c.selection, "line": c.line,
            "selection_label": c.selection_label, "odds": c.odds, "model_prob": round(c.model_prob, 4),
            "adjusted_prob": round(c.adjusted_prob, 4), "implied_prob": round(c.implied_prob, 4),
            "fair_market_prob": None if c.fair_market_prob is None else round(c.fair_market_prob, 4),
            "ev": round(c.ev, 4), "conservative_prob": round(conservative_prob(c), 4),
            "ev_conservative": round(conservative_prob(c) * c.odds - 1, 4),
            "fair_odds": None if getattr(c, "fair_odds", None) is None else round(c.fair_odds, 3),
            "devig_method": getattr(c, "devig_method", None),
            "confidence": c.confidence, "data_quality": c.data_quality,
            "rationale": c.rationale, "risks": [n for n in c.notes if not n.startswith("Model weight source")]}


def evaluate_combo(legs: list[BetCandidate], corr: np.ndarray | None = None) -> dict:
    odds = math.prod(c.odds for c in legs)
    jp = ticket_win_probability([c.adjusted_prob for c in legs], corr)
    p = jp["p_all"]
    p_pess = ticket_win_probability([conservative_prob(c) for c in legs], corr)["p_all"]
    ev = p * odds - 1
    ev_pess = p_pess * odds - 1
    b = odds - 1
    # Kelly fraction for a single binary bet: point estimate (reported) and conservative (used for stakes)
    f = max(0.0, (p * b - (1 - p)) / b) if b > 0 else 0.0
    f_pess = max(0.0, (p_pess * b - (1 - p_pess)) / b) if b > 0 else 0.0

    def g(prob, frac):
        return prob * math.log1p(frac * b) + (1 - prob) * math.log1p(-frac) if 0 < frac < 1 else 0.0

    return {"odds": odds, "p": p, "p_pess": p_pess, "method": jp["method"], "ev": ev, "ev_pess": ev_pess,
            "kelly": f, "kelly_pess": f_pess, "growth": g(p, f),
            # expected log growth when staking the robust (conservative) Kelly fraction
            "growth_robust": g(p, f_pess)}


# ------------------------------------------------------------------------------------------- dependence
def _teams(c: BetCandidate) -> set[str]:
    names = [getattr(c, "home", None), getattr(c, "away", None)]
    if not any(names) and " - " in (c.event_label or ""):
        names = c.event_label.split(" - ", 1)
    # dots removed first so that "Chelsea F.C." and "Chelsea" are the same team (as in the odds importer)
    norm = (_normalize_name(str(n).replace(".", "")) for n in names if n)
    return {n for n in norm if n}


def _day(c: BetCandidate) -> str:
    """Calendar day of the start in Europe/Belgrade (the study groups matches by their local match day)."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    try:
        return datetime.fromisoformat(c.start_time.replace("Z", "+00:00")).astimezone(
            ZoneInfo("Europe/Belgrade")).date().isoformat()
    except (ValueError, AttributeError):
        return str(c.start_time)[:10]


def pair_dependence(a: BetCandidate, b: BetCandidate, studies: dict | None) -> dict:
    """How two legs of different events may be combined: {"ok": bool, "phi": conservative outcome correlation,
    "rho": copula correlation, "relation", "note"}."""
    if a.event_id == b.event_id:
        return {"ok": False, "relation": "same_event", "note": "Two legs of the same event are never combined."}
    if _teams(a) & _teams(b):
        return {"ok": False, "relation": "shared_team",
                "note": "Two legs involve the same team/player: their outcomes share form, injuries and rotation."}
    if _day(a) != _day(b):
        return {"ok": True, "relation": "different_day", "phi": 0.0, "rho": 0.0,
                "note": "Legs on different days are treated as independent (not measured)."}
    same_league = a.league is not None and a.league == b.league and a.sport == b.sport
    rel = "same_league_same_day" if same_league else "cross_league_same_day"
    study = (studies or {}).get(a.sport) if a.sport == b.sport else None
    ta, tb = selection_type(a.market, a.selection, a.line), selection_type(b.market, b.selection, b.line)
    entry = None
    if study and ta and tb:
        entry = (study.get("relations", {}).get(rel) or {}).get(f"{ta}|{tb}")
    if not entry or not entry.get("sufficient") or entry.get("ci95") is None:
        if same_league:
            return {"ok": False, "relation": rel,
                    "note": "Same league and day, and no measured correlation for this pair of selections: rejected."}
        return {"ok": True, "relation": rel, "phi": 0.0, "rho": 0.0,
                "note": "Same day, different leagues; correlation not measured for this pair: independence assumed."}
    phi = min(float(entry["ci95"][0]), 0.0)
    rho = latent_correlation(phi, a.adjusted_prob, b.adjusted_prob) if phi < 0 else 0.0
    return {"ok": True, "relation": rel, "phi": phi, "rho": rho, "phi_measured": entry["phi"],
            "phi_ci95": entry["ci95"],
            "note": (f"{rel.replace('_', ' ')}: measured outcome correlation {entry['phi']:+.4f} "
                     f"(95% CI {entry['ci95'][0]:+.4f} to {entry['ci95'][1]:+.4f}); used {phi:+.4f}.")}


def _corr_matrix(combo, dep: dict) -> np.ndarray | None:
    k = len(combo)
    if k < 2:
        return None
    C = np.eye(k)
    for i, j in itertools.combinations(range(k), 2):
        C[i, j] = C[j, i] = dep[frozenset((combo[i].event_id, combo[j].event_id))]["rho"]
    return None if np.allclose(C, np.eye(k)) else C


def _eligible(c: BetCandidate, prof: TicketProfile) -> bool:
    return (c.qualified and c.adjusted_prob >= prof.min_leg_prob and c.confidence >= prof.min_confidence
            and c.data_quality >= prof.min_data_quality)


def build_tickets(candidates: list[BetCandidate], settings: dict | None = None, top_n: int = 10,
                  max_tickets_per_profile: int = 3, stake_label: str | None = EXPERIMENTAL_STAKE,
                  correlation: dict | None = None) -> dict:
    """candidates: qualified, best-per-event. Returns {"message", "tickets": {profile: [Ticket]}, "rejected_pairs"}.
    stake_label: EXPERIMENTAL unless the caller knows the paper strategy is validated.
    correlation: {sport: correlation study result} (research.studies.correlation_studies); None = no study."""
    settings = settings or {}
    max_per_event = int(settings.get("tickets.max_tickets_per_event", 2))
    event_cap = float(settings.get("risk.max_stake_pct", 2.0)) / 100.0
    event_count: dict = {}
    event_stake: dict = {}
    pool = [c for c in candidates if c.qualified]
    # distinct events only
    seen, uniq = set(), []
    for c in sorted(pool, key=lambda c: c.rank_score, reverse=True):
        if c.event_id not in seen:
            uniq.append(c)
            seen.add(c.event_id)
    pool = uniq[:top_n]
    result: dict = {"message": None, "tickets": {k: [] for k in PROFILES}, "pool_size": len(pool),
                    "rejected_pairs": []}
    if not pool:
        result["message"] = NO_BET_MESSAGE
        return result
    dep = {}
    for a, b in itertools.combinations(pool, 2):
        d = pair_dependence(a, b, correlation)
        dep[frozenset((a.event_id, b.event_id))] = d
        if not d["ok"]:
            result["rejected_pairs"].append({"legs": [a.event_label, b.event_label], "reason": d["note"]})
    evals: dict = {}      # a combination is evaluated once, whatever profile asks for it
    for name, prof in PROFILES.items():
        max_legs = int(settings.get(f"tickets.{name}_max_legs", prof.max_legs))
        elig = [c for c in pool if _eligible(c, prof)]
        options = []
        for k in range(1, min(max_legs, len(elig)) + 1):
            for combo in itertools.combinations(elig, k):
                if len({c.event_id for c in combo}) < k:
                    continue
                if any(not dep[frozenset((x.event_id, y.event_id))]["ok"] for x, y in itertools.combinations(combo, 2)):
                    continue
                key = tuple(c.event_id for c in combo)
                if key not in evals:
                    evals[key] = evaluate_combo(list(combo), _corr_matrix(combo, dep))
                e = evals[key]
                if (e["p"] < prof.min_ticket_prob or e["odds"] > prof.max_total_odds
                        or e["ev_pess"] <= prof.min_pessimistic_ev or e["ev"] <= 0):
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
        filtered.sort(key=lambda x: (x[1]["growth_robust"], x[1]["growth"], x[1]["ev_pess"]), reverse=True)
        used_events: set[int] = set()
        for combo, e in filtered:
            ids = {c.event_id for c in combo}
            if name != "conservative" and ids & used_events:
                continue   # diversify: don't reuse an event across tickets of the same profile
            if name == "conservative" and len(combo) > 1 and ids & used_events:
                continue
            if any(event_count.get(i, 0) >= max_per_event for i in ids):
                continue   # cross-profile concentration limit
            stake = e["kelly_pess"] * prof.kelly_share * float(settings.get("risk.kelly_fraction", 0.25))
            headroom = min(event_cap - event_stake.get(i, 0.0) for i in ids)
            stake_capped = max(0.0, min(stake, headroom))
            risks = []
            if len(combo) > 1:
                risks.append(f"All {len(combo)} legs must win; one miss loses the ticket.")
            if any(c.data_quality < 80 for c in combo):
                risks.append("At least one leg has incomplete data (e.g. no line-up/injury information).")
            if e["ev_pess"] < 0.01:
                risks.append(f"EV at the conservative probabilities is only {e['ev_pess']:+.1%}: the value is thin.")
            notes = [dep[frozenset((x.event_id, y.event_id))]["note"] for x, y in itertools.combinations(combo, 2)]
            if any(dep[frozenset((x.event_id, y.event_id))]["relation"] == "same_league_same_day"
                   for x, y in itertools.combinations(combo, 2)):
                risks.append("Legs from the same league and day: allowed only because the measured correlation is ~0; "
                             "the lower bound of its interval is used.")
            t = Ticket(category=name, legs=[_leg_dict(c) for c in combo], total_odds=round(e["odds"], 2),
                       est_prob=round(e["p"], 4), prob_method=e["method"], est_ev=round(e["ev"], 4),
                       pessimistic_ev=round(e["ev_pess"], 4), growth=round(e["growth"], 5),
                       suggested_stake_fraction=round(stake_capped, 4),
                       risks=risks,
                       assumptions=(sorted(set(notes)) if notes else []) + [
                                    "Stake suggestion = fractional Kelly on the conservative probability "
                                    "(lower 95% bound of the backtested model weight).",
                                    "Probabilities are model estimates, not certainties. Profit is never guaranteed."],
                       stake_label=stake_label or "")
            if stake_capped < stake:
                t.risks.append("Stake reduced: exposure limit per event across all tickets reached.")
            if e["kelly_pess"] == 0:
                t.risks.append("No stake justified under the conservative probability (suggested stake 0).")
            result["tickets"][name].append(t)
            used_events |= ids
            for i in ids:
                event_count[i] = event_count.get(i, 0) + 1
                event_stake[i] = event_stake.get(i, 0.0) + stake_capped
            if len(result["tickets"][name]) >= max_tickets_per_profile:
                break
    if not any(result["tickets"].values()):
        result["message"] = ("Qualified bets exist individually, but none fit any ticket profile's risk limits. "
                             "Singles may be reviewed in Value Bets.")
    return result
