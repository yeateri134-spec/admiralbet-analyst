"""Value bet detection and the intelligent match filter.

For each offered selection we compute:
  implied prob      = 1 / odds
  fair market prob  = de-vigged AdmiralBet probability (needs the whole market)
  model prob        = calibrated model output
  adjusted prob     = w * model + (1 - w) * fair market            <- uncertainty shrinkage
  EV                = adjusted prob * odds - 1

w (model weight) comes from out-of-sample evidence when available (the blend
weight that minimised log loss against the market in the walk-forward
backtest); otherwise a conservative prior. It is further scaled by the
prediction's confidence. A positive raw model EV alone never qualifies a bet.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from ..domain import COMPLETE_MARKETS, MARKETS, ModelPrediction, OfferedOdd, selection_label
from .devig import fair_probabilities, overround

TYPICAL_MARGIN = 0.06           # used only when a market is incomplete; flagged in notes
SUSPICIOUS_EDGE = 0.12          # model vs market gap this large usually means missing info


@dataclass
class BetCandidate:
    event_id: int
    event_label: str
    sport: str
    league: str | None
    start_time: str
    market: str
    selection: str
    line: float | None
    selection_label: str
    odds: float
    implied_prob: float
    fair_market_prob: float | None
    market_margin: float | None
    model_prob: float
    model_weight: float
    adjusted_prob: float
    ev_raw: float
    ev: float
    edge: float
    confidence: float
    data_quality: float
    probability_score: float
    value_score: float
    risk_score: float
    rank_score: float
    odds_movement_pct: float | None
    model_version: str
    qualified: bool = False
    reasons: list[str] = field(default_factory=list)     # why rejected (empty if qualified)
    notes: list[str] = field(default_factory=list)       # informational
    rationale: str = ""
    details: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


MIN_EVIDENCE_N = 500


def evidence_key(market: str, line: float | None) -> str:
    return market if line is None else f"{market}:{line:g}"


def model_weight(settings: dict, evidence: dict | None, market: str, confidence: float,
                 line: float | None = None) -> tuple[float, str, bool]:
    """Returns (weight, source description, validated_by_backtest). Evidence is keyed per market
    and line (e.g. 'OU:2.5'): validating over 2.5 says nothing about over 3.5."""
    ev = (evidence or {}).get(evidence_key(market, line))
    if ev and ev.get("n", 0) >= MIN_EVIDENCE_N and ev.get("optimal_blend_weight") is not None:
        base, src, ok = float(ev["optimal_blend_weight"]), f"walk-forward backtest (n={ev['n']})", True
        if ev.get("significant") is False:
            # the bootstrap interval of w includes 0: the model has not shown information beyond the
            # market price, so it gets no weight (point estimates of w on noise would create fake edges)
            lo, hi = ev.get("w_ci95", [0.0, 0.0])
            base = 0.0
            src = f"walk-forward backtest (n={ev['n']}): w={ev['optimal_blend_weight']:.2f}, 95% CI [{lo:.2f}, {hi:.2f}] includes 0 -> 0"
    else:
        base, src, ok = float(settings["filter.prior_model_weight"]), "prior (no out-of-sample evidence yet)", False
    return max(0.0, min(1.0, base * confidence / 100.0)), src, ok


def _group_key(o: OfferedOdd):
    return (o.market, o.line)


def build_rationale(c: BetCandidate, pred: ModelPrediction) -> str:
    d = pred.details
    parts = [f"Model {c.model_prob:.1%} vs AdmiralBet implied {c.implied_prob:.1%}"]
    if c.fair_market_prob is not None:
        parts[-1] += f" (fair after removing {c.market_margin:.1%} margin: {c.fair_market_prob:.1%})"
    parts.append(f"after shrinking towards the market (model weight {c.model_weight:.2f}) -> {c.adjusted_prob:.1%}, "
                 f"EV {c.ev:+.1%}")
    if "expected_goals" in d:
        eg = d["expected_goals"]
        parts.append(f"Dixon-Coles expected goals {eg['home']}-{eg['away']}")
    if "elo" in d:
        parts.append(f"Elo {d['elo']['home']} vs {d['elo']['away']}")
    f = d.get("form_last6")
    if f and f.get("gf_h") is not None:
        parts.append(f"last 6: home {f['gf_h']}/{f['ga_h']} GF/GA, away {f['gf_a']}/{f['ga_a']} GF/GA"
                     + (f"; shots on target {f['sot_h']} vs {f['sot_a']}" if f.get("sot_h") is not None else ""))
    if "elo_surface_only" in d:
        parts.append(f"surface Elo {d['elo_surface_only']:.1%}, overall Elo {d['elo_overall_only']:.1%} ({d['surface']})")
    if "expected_margin" in d:
        parts.append(f"expected margin {d['expected_margin']:+} pts")
    return "; ".join(parts) + "."


def evaluate_event(event: dict, offered: list[OfferedOdd], pred: ModelPrediction, settings: dict,
                   evidence: dict | None = None, first_seen_odds: dict | None = None,
                   now: datetime | None = None, sport_backtested: bool = True) -> list[BetCandidate]:
    now = now or datetime.now(timezone.utc)
    first_seen_odds = first_seen_odds or {}
    groups: dict[tuple, list[OfferedOdd]] = {}
    for o in offered:
        groups.setdefault(_group_key(o), []).append(o)

    out: list[BetCandidate] = []
    start = datetime.fromisoformat(event["start_time"])
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    for (market, line), outs in groups.items():
        if market not in MARKETS:
            continue
        fair_map: dict[str, float] = {}
        margin = None
        expected = set(MARKETS[market]["selections"])
        complete = market in COMPLETE_MARKETS and {o.selection for o in outs} == expected
        if complete:
            fp = fair_probabilities([o.odds for o in outs])
            fair_map = {o.selection: p for o, p in zip(outs, fp)}
            margin = overround([o.odds for o in outs])
        for o in outs:
            key = (market, o.selection, line)
            if key not in pred.probs:
                continue
            p_model = float(pred.probs[key])
            implied = 1.0 / o.odds
            notes: list[str] = []
            if complete:
                p_fair = fair_map[o.selection]
            else:
                p_fair = implied / (1 + TYPICAL_MARGIN)
                notes.append(f"Market incomplete in offer; fair prob estimated with an assumed {TYPICAL_MARGIN:.0%} margin.")
            w, w_src, validated = model_weight(settings, evidence, market, pred.confidence, line)
            p_adj = w * p_model + (1 - w) * p_fair
            ev_raw = p_model * o.odds - 1
            ev = p_adj * o.odds - 1
            edge = p_adj - p_fair
            fs = first_seen_odds.get((market, o.selection, line))
            move = None if not fs else (o.odds / fs - 1) * 100.0
            reasons: list[str] = []
            if settings.get("risk.system_stopped"):
                reasons.append("System is stopped (kill switch).")
            if (start - now).total_seconds() < 10 * 60:
                reasons.append("Event starts in <10 minutes or has started.")
            if settings.get("filter.require_backtest", True) and not validated:
                reasons.append(f"Market {evidence_key(market, line)} has no out-of-sample backtest evidence "
                               f"(n>={MIN_EVIDENCE_N}) - recommendations disabled until validated.")
            elif validated and (evidence or {})[evidence_key(market, line)]["optimal_blend_weight"] < 0.05:
                reasons.append("Backtest shows the model adds nothing over the market for this market.")
            if not validated:
                notes.append("UNVALIDATED: no out-of-sample evidence for this market; the model weight is a prior, "
                             "not a measured edge.")
            if not sport_backtested:
                reasons.append(f"{pred.sport} model has not been backtested - recommendations disabled.")
            if pred.data_quality < settings["filter.min_data_quality"]:
                reasons.append(f"Data quality {pred.data_quality:.0f} < {settings['filter.min_data_quality']}.")
            if pred.confidence < settings["filter.min_confidence"]:
                reasons.append(f"Model confidence {pred.confidence:.0f} < {settings['filter.min_confidence']}.")
            if not (settings["filter.min_odds"] <= o.odds <= settings["filter.max_odds"]):
                reasons.append(f"Odds {o.odds} outside [{settings['filter.min_odds']}, {settings['filter.max_odds']}].")
            if ev_raw <= 0:
                reasons.append("Model sees no value even before shrinkage.")
            elif ev < settings["filter.min_ev"]:
                reasons.append(f"EV after uncertainty shrinkage {ev:+.1%} < {settings['filter.min_ev']:.0%}.")
            if ev_raw > 0 and edge < settings["filter.min_edge"]:
                reasons.append(f"Edge vs fair market {edge:+.1%} < {settings['filter.min_edge']:.0%}.")
            if p_model - p_fair > SUSPICIOUS_EDGE:
                reasons.append(f"Model disagrees with market by {p_model - p_fair:+.1%}: likely information the model "
                               "lacks (injuries, line-ups, motivation). Skipped as unreliable.")
            if move is not None and move < -settings["filter.max_odds_drift_pct"]:
                reasons.append(f"Odds shortened {move:.1f}% since first seen - market moved against the bet; "
                               "re-check before playing.")
            elif move is not None and move > settings["filter.max_odds_drift_pct"]:
                notes.append(f"Odds drifted +{move:.1f}% since first seen; market may know something the model doesn't.")
            # scores
            prob_score = 100 * p_adj
            value_score = max(0.0, min(100.0, ev / 0.10 * 100))
            risk_score = 100 * (0.45 * (1 - p_adj) + 0.2 * (1 - pred.confidence / 100)
                                + 0.2 * (1 - pred.data_quality / 100) + 0.15 * min(1.0, abs(move or 0) / 10))
            rank = (max(ev, 0) * 100) * (pred.confidence / 100) * (pred.data_quality / 100) * (1 - risk_score / 200)
            c = BetCandidate(
                event_id=event["id"], event_label=event["label"], sport=event["sport"], league=event.get("league"),
                start_time=event["start_time"], market=market, selection=o.selection, line=line,
                selection_label=selection_label(market, o.selection, line), odds=o.odds, implied_prob=implied,
                fair_market_prob=p_fair, market_margin=margin, model_prob=p_model, model_weight=w,
                adjusted_prob=p_adj, ev_raw=ev_raw, ev=ev, edge=edge, confidence=pred.confidence,
                data_quality=pred.data_quality, probability_score=round(prob_score, 1),
                value_score=round(value_score, 1), risk_score=round(risk_score, 1), rank_score=round(rank, 3),
                odds_movement_pct=None if move is None else round(move, 2), model_version=pred.model_version,
                qualified=not reasons, reasons=reasons, notes=notes + [f"Model weight source: {w_src}."] + pred.warnings,
                details=pred.details,
            )
            c.rationale = build_rationale(c, pred)
            out.append(c)
    return out


def rank_candidates(cands: list[BetCandidate]) -> list[BetCandidate]:
    return sorted(cands, key=lambda c: (c.qualified, c.rank_score, c.ev), reverse=True)


def best_per_event(cands: list[BetCandidate]) -> list[BetCandidate]:
    """At most one qualified selection per event (avoids correlated duplicates)."""
    best: dict[int, BetCandidate] = {}
    for c in cands:
        if not c.qualified:
            continue
        if c.event_id not in best or c.rank_score > best[c.event_id].rank_score:
            best[c.event_id] = c
    return rank_candidates(list(best.values()))
