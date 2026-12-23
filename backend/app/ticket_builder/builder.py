"""Ticket builder: Conservative / Balanced, and separately the experimental Research mode.

Principles
* Only qualified candidates (see value_detection.engine) can be used.
* Never two legs from the same event: those outcomes are correlated (e.g. home win & over 2.5) and multiplying
  their probabilities would be wrong. Never two legs that involve the same team or player (two matches of one
  team in the same period share its form, injuries and rotation).
* Dependence between legs of DIFFERENT events (audit M2 and V5, research.correlation_study): independence is never assumed.
  Two legs may be combined only when a stored study measured that pair of selection types for that relation: same league or
  different leagues, on the same day or 1 to 7 days apart. Without a measurement, or for matches further apart, the
  combination is rejected in every mode and the report shows the limits its probability cannot leave under ANY dependence.
  A measured correlation enters as the LOWER bound of its 95% interval, capped at 0, converted to a Gaussian-copula
  correlation at the legs' probabilities; the joint probability is then computed exactly (Genz integration). The
  dependence can therefore only lower a ticket's probability, never raise it. The study's own numbers are shown in
  Model Research; nothing here is hard-coded from them.
* Each leg carries a CONSERVATIVE probability: the lower end of its uncertainty interval (lower 95% bound of the
  backtested model weight, lowest fair price across the production de-vig methods; value_detection.engine). Every
  ticket must have a positive EV at those conservative probabilities.
* Ranking is conservative (audit phase 4): combinations are ranked by the expected log growth at full Kelly
  computed on the conservative joint probability, and a k-leg ticket is kept only if it beats every one of its
  (k-1)-leg sub-tickets on that measure. Legs are never added just to raise the total odds; a five-leg ticket is
  not better than a single by construction.
* Stake suggestions use Kelly on the conservative probability, so an uncertain edge gets a smaller
  (often zero) stake. They are labelled EXPERIMENTAL until the paper strategy is validated. A stake is suggested
  only when every input is supported by evidence, the dependence between the legs included.
* Exposure is capped across ALL tickets and profiles of a run, and the open proposals of earlier runs count too: one
  event can appear in at most
  `tickets.max_tickets_per_event` tickets; the summed stake suggestions on tickets containing an event, a league,
  or starting on one match day cannot exceed `risk.max_stake_pct`, `risk.max_league_exposure_pct` and
  `risk.max_daily_exposure_pct`, and all open tickets together `risk.max_open_exposure_pct` (each cap is raised to
  the narrower one if set below it); one ticket holds at
  most `tickets.max_legs_per_league` legs of one league.
* Research mode (0.5.0, replaces the former Higher-risk profile): experimental combinations of selections without proven value
  (research_pool). They exist to be measured, get no stake, are stored with the status `research`, never count as exposure and
  are never a recommendation for real money. The thresholds of the other two modes are unchanged.
* Every rejected combination is counted by reason (`report`), with examples, so the user can see why a ticket was
  not built.
"""
from __future__ import annotations

import itertools
import json
import math
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np

from ..data_collection.odds_quality import look_alike
from ..data_collection.sports_data.names import normalize as _normalize_name
from ..probability_engine.monte_carlo import latent_correlation, ticket_win_probability
from ..research.correlation_study import NEAR_DAYS, selection_type
from ..value_detection.engine import BetCandidate, kelly_growth
from . import quality

RELATION_TEXT = {"same_league_same_day": "Same league, same day", "cross_league_same_day": "Different leagues, same day",
                 "same_league_near_days": "Same league, 1 to 7 days apart", "cross_league_near_days": "Different leagues, 1 to 7 days apart"}
OPEN_UNTIL_H = 4          # a ticket counts as open exposure until this long after its last kick-off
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
    measure: str = "growth_cons"    # what a longer ticket must improve, and the ranking


# min_pessimistic_ev is the minimum EV at the conservative probabilities: never negative.
PROFILES = {
    "conservative": TicketProfile("conservative", 2, 0.55, 0.40, 3.5, 0.0, 65, 70, 1.0),
    "balanced": TicketProfile("balanced", 3, 0.42, 0.18, 8.0, 0.0, 58, 62, 0.6),
}
# No conservative EV is demanded here: without a validated model weight the conservative probability is the market's own, so its
# EV is always minus the margin. That is shown on the ticket and is the reason why this mode is no recommendation.
RESEARCH = {"research": TicketProfile("research", 3, 0.42, 0.18, 8.0, -1.0, 58, 62, 0.0, "growth")}
EVIDENCE_GATES = ("model_validation", "uncertainty")
RESEARCH_LABEL = "RESEARCH \u00b7 experimental combination of selections without proven value. Not a recommendation for real money."
NO_TICKET_MESSAGE = "NO QUALIFIED TICKET."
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
    pessimistic_prob: float = 0.0
    growth_conservative: float = 0.0          # expected log growth at full Kelly on the conservative probability
    why: list[str] = field(default_factory=list)
    exposure: dict = field(default_factory=dict)
    stake_basis: str = ""
    dependence: list[dict] = field(default_factory=list)
    analysis: dict = field(default_factory=dict)      # quality.analyse: market view, weakest leg, simulation, quality score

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
            "ev_interval": None if getattr(c, "ev_interval", None) is None else [round(x, 4) for x in c.ev_interval],
            "prob_interval": None if getattr(c, "prob_interval", None) is None else [round(x, 4) for x in c.prob_interval],
            "price": quality.price_facts(c), "reference": quality.reference_facts(c),
            "evidence_grade": getattr(c, "evidence_grade", None),
            "fair_odds": None if getattr(c, "fair_odds", None) is None else round(c.fair_odds, 3),
            "devig_method": getattr(c, "devig_method", None),
            "confidence": c.confidence, "data_quality": c.data_quality,
            "validation_status": getattr(c, "validation_status", None), "odds_movement_pct": c.odds_movement_pct,
            "for": quality.reasons_for(c), "against": quality.reasons_against(c),
            "basis": (getattr(c, "details", None) or {}).get("research_basis"), "rationale": c.rationale, "risks": [n for n in c.notes if not n.startswith("Model weight source")]}


def market_prob(c: BetCandidate) -> tuple[float, str]:
    """The market's probability of a leg: consensus of the other bookmakers; without it AdmiralBet's own price without margin."""
    ref = ((getattr(c, "details", None) or {}).get("market") or {}).get("reference_prob")
    if ref is not None:
        return float(ref), "other bookmakers"
    return float(c.fair_market_prob if c.fair_market_prob is not None else c.implied_prob), "AdmiralBet price without margin"


def evaluate_combo(legs: list[BetCandidate], corr: np.ndarray | None = None) -> dict:
    odds = math.prod(c.odds for c in legs)
    jp = ticket_win_probability([c.adjusted_prob for c in legs], corr)
    p = jp["p_all"]
    p_pess = ticket_win_probability([conservative_prob(c) for c in legs], corr)["p_all"]
    mk = [market_prob(c) for c in legs]
    p_mkt = ticket_win_probability([p for p, _ in mk], corr)["p_all"]
    ev = p * odds - 1
    ev_pess = p_pess * odds - 1
    b = odds - 1
    # Kelly fraction for a single binary bet: point estimate (reported) and conservative (used for stakes)
    f = max(0.0, (p * b - (1 - p)) / b) if b > 0 else 0.0
    f_pess = max(0.0, (p_pess * b - (1 - p_pess)) / b) if b > 0 else 0.0

    def g(prob, frac):
        return prob * math.log1p(frac * b) + (1 - prob) * math.log1p(-frac) if 0 < frac < 1 else 0.0

    return {"odds": odds, "p": p, "p_pess": p_pess, "p_market": p_mkt, "market_basis": " and ".join(sorted({b for _, b in mk})), "method": jp["method"], "ev": ev, "ev_pess": ev_pess,
            "kelly": f, "kelly_pess": f_pess, "growth": g(p, f),
            # expected log growth when staking the robust (conservative) Kelly fraction
            "growth_robust": g(p, f_pess),
            # expected log growth if the conservative probability is the truth: the ranking measure
            "growth_cons": g(p_pess, f_pess)}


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


def _days_apart(a: str, b: str) -> int | None:
    try:
        return abs((datetime.fromisoformat(a) - datetime.fromisoformat(b)).days)
    except ValueError:
        return None


def pair_dependence(a: BetCandidate, b: BetCandidate, studies: dict | None) -> dict:
    """How two legs of different events may be combined: {"ok": bool, "phi": conservative outcome correlation,
    "rho": copula correlation, "relation", "note"}. ok only with a measurement: independence is never assumed."""
    if a.event_id == b.event_id:
        return {"ok": False, "relation": "same_event", "basis": "rule",
                "note": "Two legs of the same event are never combined."}
    if _teams(a) & _teams(b):
        return {"ok": False, "relation": "shared_team", "basis": "rule",
                "note": "Two legs involve the same team/player: their outcomes share form, injuries and rotation."}
    if a.home and a.away and b.home and b.away and look_alike(
            {"home": a.home, "away": a.away, "start_time": a.start_time}, {"home": b.home, "away": b.away, "start_time": b.start_time}):
        return {"ok": False, "relation": "possible_same_event", "basis": "rule",
                "note": "The two matches start together and have similar names: they may be one match stored twice."}
    study = (studies or {}).get(a.sport) if a.sport == b.sport else None
    ta, tb = selection_type(a.market, a.selection, a.line), selection_type(b.market, b.selection, b.line)

    gap = _days_apart(_day(a), _day(b))
    same_league = a.league is not None and a.league == b.league and a.sport == b.sport
    rel = ("same_league_" if same_league else "cross_league_") + ("same_day" if gap == 0 else "near_days")
    if gap is None or gap > NEAR_DAYS:
        return {"ok": False, "relation": "far_apart", "basis": "unmeasured",
                "note": f"More than {NEAR_DAYS} days between the matches: the dependence is not measured for such pairs, so they are not combined."}
    entry = ((study or {}).get("relations", {}).get(rel) or {}).get(f"{ta}|{tb}") if ta and tb else None
    if not entry or not entry.get("sufficient") or entry.get("ci95") is None:
        why = ("this kind of selection is not in the study" if study and not (ta and tb) else
               "no study of the dependence between matches is stored" if not study else "the study has no sufficient measurement of this pair")
        return {"ok": False, "relation": rel, "basis": "unmeasured",
                "note": f"{RELATION_TEXT[rel]}: {why}. Independence is not assumed, so they are not combined."}
    phi = min(float(entry["ci95"][0]), 0.0)
    rho = latent_correlation(phi, a.adjusted_prob, b.adjusted_prob) if phi < 0 else 0.0
    return {"ok": True, "relation": rel, "phi": phi, "rho": rho, "phi_measured": entry["phi"],
            "phi_ci95": entry["ci95"], "n_pairs": entry.get("n_pairs"), "basis": "measured",
            "note": (f"{RELATION_TEXT[rel]}: measured outcome correlation {entry['phi']:+.4f} "
                     f"(95% CI {entry['ci95'][0]:+.4f} to {entry['ci95'][1]:+.4f}); used {phi:+.4f}.")}


def probability_bounds(probs: list[float]) -> tuple[float, float]:
    """The limits of P(all win) that hold whatever the dependence is (Frechet)."""
    return max(0.0, sum(probs) - (len(probs) - 1)), min(probs)


def _corr_matrix(combo, dep: dict) -> np.ndarray | None:
    k = len(combo)
    if k < 2:
        return None
    C = np.eye(k)
    for i, j in itertools.combinations(range(k), 2):
        C[i, j] = C[j, i] = dep[frozenset((combo[i].event_id, combo[j].event_id))]["rho"]
    return None if np.allclose(C, np.eye(k)) else C


def _ineligible_reason(c: BetCandidate, prof: TicketProfile) -> str | None:
    if not c.qualified:
        return "not qualified"
    if c.adjusted_prob < prof.min_leg_prob:
        return f"leg probability {c.adjusted_prob:.0%} < profile minimum {prof.min_leg_prob:.0%}"
    if c.confidence < prof.min_confidence:
        return f"model confidence {c.confidence:.0f} < profile minimum {prof.min_confidence:.0f}"
    if c.data_quality < prof.min_data_quality:
        return f"data quality {c.data_quality:.0f} < profile minimum {prof.min_data_quality:.0f}"
    return None


def _eligible(c: BetCandidate, prof: TicketProfile) -> bool:
    return _ineligible_reason(c, prof) is None


REJECT_REASONS = {
    "dependence": "two legs may not be combined (same event, shared team, or a dependence that was not measured)",
    "league_concentration": "more legs from one league than tickets.max_legs_per_league",
    "probability_below_profile": "joint win probability below the profile minimum",
    "odds_above_profile": "total odds above the profile maximum",
    "ev_not_positive": "EV at the estimated probability is not positive",
    "conservative_ev_not_positive": "EV at the conservative probability is not positive",
    "not_better_than_smaller": "not better than every smaller ticket inside it on conservative growth (a leg added "
                               "only raises the odds)",
    "event_used_in_profile": "an event is already used by a better ticket of this profile",
    "event_ticket_limit": "an event already appears in tickets.max_tickets_per_event tickets",
    "profile_full": "the profile already has its maximum number of tickets",
}
MAX_EXAMPLES = 3


def open_exposure(db, now: datetime | None = None) -> dict:
    """Stake suggestions of open tickets from earlier runs, summed per event, league, match day and in total. A ticket
    is open until its last match should have finished. A ticket stored without its stake fraction (older versions)
    counts with the per-event cap: the most it can have been."""
    now = now or datetime.now(timezone.utc)
    cap = float(db.get_settings()["risk.max_stake_pct"]) / 100.0
    out: dict = {"event": {}, "league": {}, "day": {}, "open": {}, "tickets": 0}
    for t in db.query("SELECT legs_json, risks_json, suggested_stake FROM tickets WHERE result IS NULL AND status IN "
                      "('proposed','accepted_by_user')"):
        try:
            legs, extra = json.loads(t["legs_json"]), json.loads(t["risks_json"] or "{}")
            starts = [datetime.fromisoformat(str(x["start_time"]).replace("Z", "+00:00")) for x in legs]
        except (TypeError, ValueError, KeyError):
            continue
        starts = [x if x.tzinfo else x.replace(tzinfo=timezone.utc) for x in starts]
        if not starts or max(starts) < now - timedelta(hours=OPEN_UNTIL_H):
            continue
        extra = extra if isinstance(extra, dict) else {}
        f = extra.get("stake_fraction")
        f = float(f) if f is not None else 0.0 if t["suggested_stake"] == 0 else cap
        if f <= 0:
            continue
        out["tickets"] += 1
        keys = ([("event", str(x["event_id"])) for x in legs] + [("league", lg) for lg in {x.get("league") or "?" for x in legs}]
                + [("day", min(_day(SimpleNamespace(start_time=x["start_time"])) for x in legs)), ("open", "all")])
        for k, v in keys:
            out[k][v] = out[k].get(v, 0.0) + f
    return out


def _label(combo) -> str:
    return " + ".join(f"{c.event_label} ({c.selection_label} @ {c.odds:g})" for c in combo)


MAX_ALTERNATIVES = 12


def _numbers(e: dict) -> dict:
    return {"total_odds": round(e["odds"], 2), "model_prob": round(e["p"], 4), "market_prob": round(e["p_market"], 4),
            "conservative_prob": round(e["p_pess"], 4), "ev": round(e["ev"], 4), "ev_conservative": round(e["ev_pess"], 4)}


def build_tickets(candidates: list[BetCandidate], settings: dict | None = None, top_n: int = 10,
                  max_tickets_per_profile: int = 3, stake_label: str | None = EXPERIMENTAL_STAKE,
                  correlation: dict | None = None, open_exposure: dict | None = None, profiles: dict | None = None,
                  paper_validated: bool = False) -> dict:
    """profiles: PROFILES (default) or RESEARCH.
    open_exposure: stake suggestions of open tickets from earlier runs (`open_exposure`), as fractions of the bankroll.
    candidates: qualified, best-per-event. Returns {"message", "tickets": {profile: [Ticket]}, "rejected_pairs",
    "report"}. stake_label: EXPERIMENTAL unless the caller knows the paper strategy is validated.
    correlation: {sport: correlation study result} (research.studies.correlation_studies); None = no study."""
    settings = settings or {}
    profiles = profiles or PROFILES
    max_per_event = int(settings.get("tickets.max_tickets_per_event", 2))
    max_per_league = int(settings.get("tickets.max_legs_per_league", 2))
    kelly_frac = float(settings.get("risk.kelly_fraction", 0.25))
    event_cap = float(settings.get("risk.max_stake_pct", 2.0)) / 100.0
    league_cap = max(event_cap, float(settings.get("risk.max_league_exposure_pct", 4.0)) / 100.0)
    day_cap = max(league_cap, float(settings.get("risk.max_daily_exposure_pct", 6.0)) / 100.0)
    open_cap = max(day_cap, float(settings.get("risk.max_open_exposure_pct", 10.0)) / 100.0)
    event_count: dict = {}
    before = open_exposure or {}
    stake_by: dict = {k: dict(before.get(k) or {}) for k in ("event", "league", "day", "open")}
    pool = [c for c in candidates if c.qualified]
    # distinct events only, best first by the conservative ranking
    seen, uniq = set(), []
    for c in sorted(pool, key=lambda c: (c.rank_score, getattr(c, "ev_conservative", None) or -1.0), reverse=True):
        if c.event_id not in seen:
            uniq.append(c)
            seen.add(c.event_id)
    pool = uniq[:top_n]
    report: dict = {"pool": [f"{c.event_label}: {c.selection_label} @ {c.odds:g}" for c in pool],
                    "caps": {"max_stake_pct_per_event": round(event_cap * 100, 2),
                             "max_league_exposure_pct": round(league_cap * 100, 2),
                             "max_daily_exposure_pct": round(day_cap * 100, 2),
                             "max_open_exposure_pct": round(open_cap * 100, 2),
                             "max_tickets_per_event": max_per_event, "max_legs_per_league": max_per_league},
                    "reason_text": REJECT_REASONS, "profiles": {}, "exposure": {},
                    "open_before": {"tickets": before.get("tickets", 0),
                                    "stake_pct": round(100 * (before.get("open") or {}).get("all", 0.0), 3)}}
    result: dict = {"message": None, "tickets": {k: [] for k in profiles}, "pool_size": len(pool),
                    "rejected_pairs": [], "report": report}
    if not pool:
        result["message"] = NO_TICKET_MESSAGE + " No selection passed every check."
        return result
    dep = {}
    for a, b in itertools.combinations(pool, 2):
        d = pair_dependence(a, b, correlation)
        dep[frozenset((a.event_id, b.event_id))] = d
        if not d["ok"]:
            result["rejected_pairs"].append({"legs": [a.event_label, b.event_label], "reason": d["note"],
                                             "relation": d["relation"]})
    report["rejected_pairs"] = result["rejected_pairs"]

    def pairs(combo):
        return [dep[frozenset((x.event_id, y.event_id))] for x, y in itertools.combinations(combo, 2)]

    evals: dict = {}      # a combination is evaluated once, whatever profile asks for it
    for name, prof in profiles.items():
        rep = {"eligible_legs": 0, "ineligible_legs": [], "considered": 0, "passed_limits": 0, "accepted": 0,
               "rejected": {}, "examples": {}, "alternatives": []}
        report["profiles"][name] = rep

        def reject(reason, combo, detail=None):
            rep["rejected"][reason] = rep["rejected"].get(reason, 0) + 1
            ex = rep["examples"].setdefault(reason, [])
            if len(ex) < MAX_EXAMPLES:
                ex.append(_label(combo) + (f": {detail}" if detail else ""))
            e = evals.get(tuple(c.event_id for c in combo))
            rep["alternatives"].append({"ticket": _label(combo), "legs": len(combo), "reason": reason, "detail": detail,
                                        **(_numbers(e) if e else {})})

        max_legs = int(settings.get(f"tickets.{name}_max_legs", prof.max_legs))
        elig = []
        for c in pool:
            why = _ineligible_reason(c, prof)
            if why:
                rep["ineligible_legs"].append(f"{c.event_label} ({c.selection_label}): {why}")
            else:
                elig.append(c)
        rep["eligible_legs"] = len(elig)
        options = []
        for k in range(1, min(max_legs, len(elig)) + 1):
            for combo in itertools.combinations(elig, k):
                rep["considered"] += 1
                bad = [d for d in pairs(combo) if not d["ok"]]
                if bad:
                    lo, hi = probability_bounds([c.adjusted_prob for c in combo])
                    reject("dependence", combo, bad[0]["note"] + ("" if any(d["basis"] == "rule" for d in bad) else
                           f" Whatever the dependence is, the probability lies between {lo:.1%} and {hi:.1%}."))
                    continue
                leagues = [c.league for c in combo if c.league]
                if leagues and max(leagues.count(lg) for lg in set(leagues)) > max_per_league:
                    reject("league_concentration", combo)
                    continue
                key = tuple(c.event_id for c in combo)
                if key not in evals:
                    evals[key] = evaluate_combo(list(combo), _corr_matrix(combo, dep))
                e = evals[key]
                if e["p"] < prof.min_ticket_prob:
                    reject("probability_below_profile", combo, f"{e['p']:.1%} < {prof.min_ticket_prob:.0%}")
                elif e["odds"] > prof.max_total_odds:
                    reject("odds_above_profile", combo, f"{e['odds']:.2f} > {prof.max_total_odds:g}")
                elif e["ev"] <= 0:
                    reject("ev_not_positive", combo, f"EV {e['ev']:+.1%}")
                elif e["ev_pess"] <= prof.min_pessimistic_ev:
                    reject("conservative_ev_not_positive", combo, f"conservative EV {e['ev_pess']:+.1%}")
                else:
                    options.append((combo, e))
        rep["passed_limits"] = len(options)
        # Only keep a k-leg ticket if it beats every one of its (k-1)-leg sub-tickets on CONSERVATIVE growth:
        # no legs added purely to inflate the odds.
        index = {frozenset(c.event_id for c in combo): e for combo, e in options}
        filtered = []
        for combo, e in options:
            ids = frozenset(c.event_id for c in combo)
            best_sub = None
            if len(combo) > 1:
                subs = [index.get(ids - {i}) for i in ids]
                if any(sb is None or sb[prof.measure] >= e[prof.measure] for sb in subs):
                    known = [sb[prof.measure] for sb in subs if sb is not None]
                    reject("not_better_than_smaller", combo,
                           f"{'conservative ' if prof.measure == 'growth_cons' else ''}growth {e[prof.measure] * 1e4:.1f} bp vs best smaller "
                           f"{max(known) * 1e4:.1f} bp" if known else "a smaller ticket inside it failed the limits")
                    continue
                best_sub = max(sb[prof.measure] for sb in subs)
            filtered.append((combo, e, best_sub))
        filtered.sort(key=lambda x: (x[1][prof.measure], x[1]["ev_pess"], x[1]["growth"]), reverse=True)
        used_events: set[int] = set()
        for rank, (combo, e, best_sub) in enumerate(filtered, 1):
            ids = {c.event_id for c in combo}
            if len(result["tickets"][name]) >= max_tickets_per_profile:
                reject("profile_full", combo)
                continue
            if ids & used_events and (name != "conservative" or len(combo) > 1):
                reject("event_used_in_profile", combo)    # diversify: an event is not reused within a profile
                continue
            if any(event_count.get(i, 0) >= max_per_event for i in ids):
                reject("event_ticket_limit", combo)       # cross-profile concentration limit
                continue
            t = _make_ticket(name, prof, combo, e, best_sub, rank, len(filtered), pairs(combo), kelly_frac,
                             stake_label, (event_cap, league_cap, day_cap, open_cap), stake_by)
            t.analysis = quality.analyse(list(combo), e, pairs(combo), _corr_matrix(combo, dep), t.suggested_stake_fraction,
                                         paper_validated)
            rep["accepted"] += 1
            result["tickets"][name].append(t)
            used_events |= ids
            for i in ids:
                event_count[i] = event_count.get(i, 0) + 1
        rep["alternatives"] = sorted(rep["alternatives"], key=lambda a: a.get("ev_conservative", -9.0), reverse=True)[:MAX_ALTERNATIVES]
    report["exposure"] = {kind: {k: round(v * 100, 3) for k, v in d.items()} for kind, d in stake_by.items()}
    report["exposure_unit"] = "% of the staking bankroll (summed stake suggestions of this run's tickets and open earlier ones)"
    if not any(result["tickets"].values()):
        result["message"] = (NO_TICKET_MESSAGE + " Qualified bets exist individually, but none fit any ticket profile's risk limits. "
                             "Singles may be reviewed in Value Research.")
    return result


def _make_ticket(name, prof, combo, e, best_sub, rank, n_ranked, deps, kelly_frac, stake_label, caps,
                 stake_by) -> Ticket:
    event_cap, league_cap, day_cap, open_cap = caps
    stake = e["kelly_pess"] * prof.kelly_share * kelly_frac
    risks: list[str] = []
    why = [f"Win probability {e['p']:.1%} (conservative {e['p_pess']:.1%}) at total odds {e['odds']:.2f}: "
           f"EV {e['ev']:+.1%}, conservative EV {e['ev_pess']:+.1%}.",
           f"Ranked #{rank} of {n_ranked} combinations that passed the {name.replace('_', ' ')} profile's limits, by "
           f"expected log growth on the {'conservative' if prof.measure == 'growth_cons' else 'estimated'} probability "
           f"({e[prof.measure] * 1e4:.1f} bp per bet at full Kelly)."]
    if best_sub is not None:
        why.append(f"Beats every smaller ticket inside it on that measure (best smaller "
                   f"{best_sub * 1e4:.1f} bp): the extra leg adds value, not only odds.")
    # stake only when every input is supported by evidence
    unsupported = [d for d in deps if d.get("basis") != "measured"]      # pair_dependence refuses these; a second lock
    if unsupported:
        stake_basis = ("No stake: the dependence between some legs is not measured ("
                       + "; ".join(sorted({d["note"] for d in unsupported})) + ")")
        stake = 0.0
    else:
        stake_basis = ("Fractional Kelly on the conservative probability; legs validated"
                       + ("; dependence measured" if deps else ""))
    # exposure headroom: event, league, match day and everything open, summed over this run and earlier open tickets
    leagues = sorted({c.league or "?" for c in combo})
    day = min(_day(c) for c in combo)
    keys = [("event", str(c.event_id)) for c in combo] + [("league", lg) for lg in leagues] + [("day", day), ("open", "all")]
    cap_of = {"event": event_cap, "league": league_cap, "day": day_cap, "open": open_cap}
    headroom = min(cap_of[k] - stake_by[k].get(v, 0.0) for k, v in keys)
    stake_capped = max(0.0, min(stake, headroom))
    if stake_capped < stake:
        limiting = [k for k, v in keys if cap_of[k] - stake_by[k].get(v, 0.0) <= stake_capped + 1e-12]
        risks.append("Stake reduced: exposure limit reached for "
                     + ", ".join(sorted({{"event": "one event", "open": "all open tickets"}.get(k, f"the {k}") for k in limiting}))
                     + " (this run and open earlier tickets).")
    for k, v in keys:
        stake_by[k][v] = stake_by[k].get(v, 0.0) + stake_capped
    exposure = {"events": {c.event_label: round(stake_by["event"][str(c.event_id)] * 100, 3) for c in combo},
                "leagues": {lg: round(stake_by["league"][lg] * 100, 3) for lg in leagues},
                "day": {day: round(stake_by["day"][day] * 100, 3)},
                "open": round(stake_by["open"]["all"] * 100, 3),
                "unit": "% of bankroll after this ticket (all tickets of the run and open earlier ones)"}
    if len(combo) > 1:
        risks.append(f"All {len(combo)} legs must win; one miss loses the ticket.")
    if any(c.data_quality < 80 for c in combo):
        risks.append("At least one leg has incomplete data (e.g. no line-up/injury information).")
    if e["ev_pess"] < 0.01:
        risks.append(f"EV at the conservative probabilities is {e['ev_pess']:+.1%}: "
                     + ("the value is thin." if e["ev_pess"] > 0 else "no value is left at the lower end of the uncertainty."))
    if deps:
        risks.append("Legs are combined only because the dependence between such matches was measured and is close to zero; the lower "
                     "end of its interval is used, so it can only lower the probability.")
    if unsupported:
        risks.append("No stake suggested: " + stake_basis[len("No stake: "):])
    elif e["kelly_pess"] == 0:
        risks.append("No stake justified under the conservative probability (suggested stake 0).")
    notes = sorted({d["note"] for d in deps})
    return Ticket(category=name, legs=[_leg_dict(c) for c in combo], total_odds=round(e["odds"], 2),
                  est_prob=round(e["p"], 4), prob_method=e["method"], est_ev=round(e["ev"], 4),
                  pessimistic_ev=round(e["ev_pess"], 4), growth=round(e["growth"], 5),
                  suggested_stake_fraction=round(stake_capped, 4), risks=risks,
                  assumptions=notes + [
                      "Stake suggestion = fractional Kelly on the conservative probability (lower end of the "
                      "uncertainty interval).",
                      "Probabilities are model estimates, not certainties. Profit is never guaranteed."],
                  stake_label=stake_label or "", pessimistic_prob=round(e["p_pess"], 4),
                  growth_conservative=round(e["growth_cons"], 6), why=why, exposure=exposure,
                  stake_basis=stake_basis,
                  dependence=[{k: d.get(k) for k in ("relation", "basis", "phi", "rho", "phi_measured", "phi_ci95", "n_pairs", "note")} for d in deps])


RESEARCH_BASIS = {
    "price": "The price is above the consensus of other bookmakers. In the study such prices beat the closing price, but a profit was not proven.",
    "model": "Only the statistical model sees value here. In the study such selections lost money against the closing price."}


def research_pool(cands: list[BetCandidate], exclude=lambda c: False) -> list[BetCandidate]:
    """Selections for the Research mode, not qualified and for which `exclude` (the checks of the Final Decision) finds nothing:
      price   AdmiralBet's price is above the consensus of at least 3 other bookmakers by the margin of the paper rule. The
              probability is the consensus, the model is not used, so its gates (validation, uncertainty, EV) may fail
      model   the model sees value and every failed gate is an evidence gate (validation, uncertainty)
    Every other gate must pass in both cases. Copies are returned: the originals stay NOT qualified."""
    from ..learning.consensus_strategy import RULE
    out = []
    for c in cands:
        failed = {g for g, v in (c.gates or {}).items() if v["status"] == "fail"}
        if c.qualified or not failed or exclude(c):
            continue
        m = (c.details or {}).get("market") or {}
        ev_ref, age = m.get("ev_vs_reference"), m.get("reference_age_hours")
        if ev_ref is not None and RULE["min_ev"] <= ev_ref <= RULE["max_ev"] and m["reference_books"] >= RULE["min_books"] \
                and age is not None and age <= RULE["max_price_age_hours"] and failed <= {*EVIDENCE_GATES, "ev_threshold"}:
            basis, p, ev = "price", m["reference_prob"], ev_ref
        elif failed <= set(EVIDENCE_GATES) and c.ev > 0:
            basis, p, ev = "model", c.adjusted_prob, c.ev
        else:
            continue
        out.append(replace(c, qualified=True, adjusted_prob=p, ev=ev, rank_score=kelly_growth(p, c.odds) * 1e4,
                           details={**(c.details or {}), "research_basis": basis}))
    return out


def build_research_tickets(cands: list[BetCandidate], settings: dict | None = None, correlation: dict | None = None,
                           exclude=lambda c: False) -> dict:
    """Up to two experimental tickets. Stake is always 0."""
    pool = {}
    for c in sorted(research_pool(cands, exclude), key=lambda c: (c.details["research_basis"] == "price", c.rank_score), reverse=True):
        pool.setdefault(c.event_id, c)
    r = build_tickets(list(pool.values()), settings, max_tickets_per_profile=2, stake_label=RESEARCH_LABEL, correlation=correlation,
                      profiles=RESEARCH)
    for t in r["tickets"]["research"]:
        t.stake_basis = "No stake: research tickets are measured, not played."
        t.risks = [x for x in t.risks if not x.startswith("No stake")] + ["The legs have no proven value over the market."]
        t.why = [x.replace(": the extra leg adds value, not only odds", "") for x in t.why]
        t.why += [RESEARCH_BASIS[b] for b in sorted({x["basis"] for x in t.legs}, reverse=True)]
    if not r["tickets"]["research"]:
        r["message"] = ("No experimental combination: no price is above the consensus of other bookmakers and no selection fails only the "
                        "evidence checks.")
    return r
