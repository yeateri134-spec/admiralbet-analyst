"""Value bet detection and the intelligent match filter.

For each offered selection we compute:
  implied prob       = 1 / odds
  fair market prob   = de-vigged AdmiralBet probability (needs the whole market; DC is derived from 1X2)
  model prob         = calibrated model output
  adjusted prob      = w * model + (1 - w) * fair market                <- uncertainty shrinkage
  conservative prob  = w_lo * model + (1 - w_lo) * fair market          <- lower 95% bound of w
  EV                 = adjusted prob * odds - 1

w (model weight) comes from out-of-sample evidence: the blend weight that minimised log loss against the
market in the walk-forward backtest, with a block-bootstrap 95% interval. A market is VALIDATED only when
that interval excludes zero; otherwise the model gets no weight and nothing in that market can qualify
(this gate cannot be switched off). w is further scaled by the prediction's confidence.
A positive raw model EV alone never qualifies a bet, and neither does a positive EV that disappears at
the lower bound of the weight.

Selections without a fair market probability (an incomplete market in the offer) are not evaluated:
there is no assumed margin.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from ..domain import MARKETS, ModelPrediction, OfferedOdd, selection_label
from .fair import FairPrice, fair_prices

SUSPICIOUS_EDGE = 0.12          # model vs market gap this large usually means missing info
MIN_START_MINUTES = 10          # no recommendation this close to (or after) the start
UNVALIDATED_TAG = "UNVALIDATED \u00b7 research only"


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
    fair_odds: float | None = None            # 1 / fair market prob
    devig_method: str | None = None           # method actually used (power, shin, multiplicative)
    fair_source: str | None = None            # "market" or "derived from 1X2"
    model_weight_lo: float = 0.0              # lower 95% bound of the weight (scaled by confidence)
    conservative_prob: float | None = None    # probability at the lower bound of the weight
    ev_conservative: float | None = None
    validation_status: str = "no_evidence"    # validated | not_significant | no_interval | no_evidence
    home: str | None = None                   # team / player names: tickets never combine two legs of one team
    away: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


MIN_EVIDENCE_N = 500


def evidence_key(market: str, line: float | None) -> str:
    return market if line is None else f"{market}:{line:g}"


@dataclass(frozen=True)
class WeightInfo:
    w: float           # model weight (point estimate x confidence / 100)
    w_lo: float        # lower 95% bound of the weight x confidence / 100 (0 unless validated)
    source: str
    status: str        # validated | not_significant | no_interval | no_evidence

    @property
    def validated(self) -> bool:
        return self.status == "validated"


def model_weight(settings: dict, evidence: dict | None, market: str, confidence: float,
                 line: float | None = None) -> WeightInfo:
    """Model weight for one market and line. Evidence is keyed per market and line (e.g. 'OU:2.5'):
    validating over 2.5 says nothing about over 3.5.

    * validated: n >= MIN_EVIDENCE_N and the bootstrap 95% interval of w lies above zero;
    * not_significant: the interval includes zero -> the model gets weight 0 (a point estimate on noise
      would create fake edges);
    * no_interval: legacy evidence without a bootstrap interval -> not validated, point weight shown for
      research only;
    * no_evidence: the conservative prior, research only."""
    scale = max(0.0, min(1.0, confidence / 100.0))
    ev = (evidence or {}).get(evidence_key(market, line))
    if ev and ev.get("n", 0) >= MIN_EVIDENCE_N and ev.get("optimal_blend_weight") is not None:
        w_pt, n = float(ev["optimal_blend_weight"]), ev["n"]
        ci = ev.get("w_ci95")
        if ev.get("significant") is True and ci and float(ci[0]) > 0:
            return WeightInfo(min(1.0, w_pt * scale), min(1.0, float(ci[0]) * scale),
                              f"walk-forward backtest (n={n}): w={w_pt:.2f}, 95% CI [{ci[0]:.2f}, {ci[1]:.2f}]",
                              "validated")
        if ev.get("significant") is False or (ci and float(ci[0]) <= 0):
            lo, hi = ci or (0.0, 0.0)
            return WeightInfo(0.0, 0.0, f"walk-forward backtest (n={n}): w={w_pt:.2f}, 95% CI [{lo:.2f}, {hi:.2f}] "
                                        "includes 0 -> 0", "not_significant")
        return WeightInfo(min(1.0, w_pt * scale), 0.0,
                          f"walk-forward backtest (n={n}) without a bootstrap interval: w={w_pt:.2f} is a point "
                          "estimate only", "no_interval")
    prior = float(settings["filter.prior_model_weight"])
    return WeightInfo(min(1.0, prior * scale), 0.0, "prior (no out-of-sample evidence yet)", "no_evidence")


def _group_key(o: OfferedOdd):
    return (o.market, o.line)


def build_rationale(c: BetCandidate, pred: ModelPrediction) -> str:
    d = pred.details
    parts = [f"Model {c.model_prob:.1%} vs AdmiralBet implied {c.implied_prob:.1%}"]
    if c.fair_market_prob is not None:
        how = (f"after removing {c.market_margin:.1%} margin" if c.market_margin is not None
               else "de-vigged")
        if c.fair_source and c.fair_source != "market":
            how += f", {c.fair_source}"
        parts[-1] += f" (fair {how}: {c.fair_market_prob:.1%})"
    parts.append(f"after shrinking towards the market (model weight {c.model_weight:.2f}) -> {c.adjusted_prob:.1%}, "
                 f"EV {c.ev:+.1%}")
    if c.conservative_prob is not None and c.validation_status == "validated":
        parts.append(f"at the lower bound of the weight ({c.model_weight_lo:.2f}) -> {c.conservative_prob:.1%}, "
                     f"EV {c.ev_conservative:+.1%}")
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
                   now: datetime | None = None, sport_backtested: bool = True,
                   unpriced: list | None = None) -> list[BetCandidate]:
    """Evaluates every offered selection the model prices. Selections without a fair market probability
    are not evaluated; they are appended to `unpriced` (when given) with the reason."""
    now = now or datetime.now(timezone.utc)
    first_seen_odds = first_seen_odds or {}
    groups: dict[tuple, dict[str, OfferedOdd]] = {}
    for o in offered:
        if o.market in MARKETS:
            groups.setdefault(_group_key(o), {})[o.selection] = o
    method = settings.get("filter.devig_method", "power")
    fair = fair_prices({k: {s: o.odds for s, o in v.items()} for k, v in groups.items()}, method)

    out: list[BetCandidate] = []
    start = datetime.fromisoformat(event["start_time"])
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    for (market, line), by_sel in groups.items():
        for o in by_sel.values():
            key = (market, o.selection, line)
            if key not in pred.probs:
                continue
            fp: FairPrice | None = fair.get(key)
            if fp is None:
                if unpriced is not None:
                    unpriced.append({"event": event["label"], "event_id": event["id"], "market": market,
                                     "selection": o.selection, "line": line, "odds": o.odds,
                                     "reason": "market incomplete or invalid in the offer: no fair probability "
                                               "(no assumed margin is used), not evaluated"})
                continue
            c = _evaluate_selection(event, o, market, line, fp, pred, settings, evidence,
                                    first_seen_odds, start, now, sport_backtested)
            out.append(c)
    return out


def _evaluate_selection(event, o: OfferedOdd, market, line, fp: FairPrice, pred: ModelPrediction, settings,
                        evidence, first_seen_odds, start, now, sport_backtested) -> BetCandidate:
    p_model = float(pred.probs[(market, o.selection, line)])
    implied = 1.0 / o.odds
    p_fair = fp.prob
    notes: list[str] = []
    if fp.source != "market":
        notes.append(f"Fair probability {fp.source} (same offer, {fp.method} de-vig).")
    wi = model_weight(settings, evidence, market, pred.confidence, line)
    w = wi.w
    p_adj = w * p_model + (1 - w) * p_fair
    p_cons = wi.w_lo * p_model + (1 - wi.w_lo) * p_fair
    ev_raw = p_model * o.odds - 1
    ev = p_adj * o.odds - 1
    ev_cons = p_cons * o.odds - 1
    edge = p_adj - p_fair
    fs = first_seen_odds.get((market, o.selection, line))
    move = None if not fs else (o.odds / fs - 1) * 100.0
    ek = evidence_key(market, line)
    reasons: list[str] = []
    if settings.get("risk.system_stopped"):
        reasons.append("System is stopped (kill switch).")
    if (start - now).total_seconds() < MIN_START_MINUTES * 60:
        reasons.append(f"Event starts in <{MIN_START_MINUTES} minutes or has started.")
    # validation gate: always on
    if wi.status == "no_evidence":
        reasons.append(f"{UNVALIDATED_TAG}: market {ek} has no out-of-sample backtest evidence "
                       f"(n>={MIN_EVIDENCE_N}).")
    elif wi.status == "no_interval":
        reasons.append(f"{UNVALIDATED_TAG}: backtest evidence for {ek} has no bootstrap interval; a point "
                       "estimate of the model weight is not evidence.")
    elif wi.status == "not_significant":
        reasons.append(f"{UNVALIDATED_TAG}: backtest shows no significant information over the market for {ek} "
                       "(95% CI of the model weight includes 0).")
    elif w < 0.05:
        reasons.append(f"Model weight {w:.2f} after confidence scaling is below 0.05: the model adds too little "
                       "over the market here.")
    if wi.status != "validated":
        notes.append(f"{UNVALIDATED_TAG}: the model weight is not a measured edge.")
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
    if wi.validated and ev_raw > 0 and ev_cons <= 0:
        reasons.append(f"EV at the lower 95% bound of the model weight is {ev_cons:+.1%}: the value does not "
                       "survive the uncertainty of the backtest evidence.")
    if p_model - p_fair > SUSPICIOUS_EDGE:
        reasons.append(f"Model disagrees with market by {p_model - p_fair:+.1%}: likely information the model "
                       "lacks (injuries, line-ups, motivation). Skipped as unreliable.")
    if move is not None and move < -settings["filter.max_odds_drift_pct"]:
        reasons.append(f"Odds shortened {move:.1f}% since first seen - market moved against the bet; "
                       "re-check before playing.")
    elif move is not None and move > settings["filter.max_odds_drift_pct"]:
        notes.append(f"Odds drifted +{move:.1f}% since first seen; market may know something the model doesn't.")
    # scores (presentation only; they never qualify a selection)
    prob_score = 100 * p_adj
    value_score = max(0.0, min(100.0, ev / 0.10 * 100))
    risk_score = 100 * (0.45 * (1 - p_adj) + 0.2 * (1 - pred.confidence / 100)
                        + 0.2 * (1 - pred.data_quality / 100) + 0.15 * min(1.0, abs(move or 0) / 10))
    rank = (max(ev, 0) * 100) * (pred.confidence / 100) * (pred.data_quality / 100) * (1 - risk_score / 200)
    c = BetCandidate(
        event_id=event["id"], event_label=event["label"], sport=event["sport"], league=event.get("league"),
        start_time=event["start_time"], market=market, selection=o.selection, line=line,
        selection_label=selection_label(market, o.selection, line), odds=o.odds, implied_prob=implied,
        fair_market_prob=p_fair, market_margin=fp.margin if fp.source == "market" else None,
        model_prob=p_model, model_weight=w,
        adjusted_prob=p_adj, ev_raw=ev_raw, ev=ev, edge=edge, confidence=pred.confidence,
        data_quality=pred.data_quality, probability_score=round(prob_score, 1),
        value_score=round(value_score, 1), risk_score=round(risk_score, 1), rank_score=round(rank, 3),
        odds_movement_pct=None if move is None else round(move, 2), model_version=pred.model_version,
        qualified=not reasons, reasons=reasons, notes=notes + [f"Model weight source: {wi.source}."] + list(pred.warnings),
        details=pred.details, fair_odds=1.0 / p_fair if p_fair > 0 else None, devig_method=fp.method,
        fair_source=fp.source, model_weight_lo=wi.w_lo, conservative_prob=p_cons, ev_conservative=ev_cons,
        validation_status=wi.status, home=event.get("home"), away=event.get("away"),
    )
    c.rationale = build_rationale(c, pred)
    return c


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
