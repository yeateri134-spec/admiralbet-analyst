"""Value bet detection and the intelligent match filter.

For each offered selection we compute:
  implied prob       = 1 / odds
  fair market prob   = de-vigged AdmiralBet probability (needs the whole market; DC is derived from 1X2)
  model prob         = calibrated model output
  adjusted prob      = w * model + (1 - w) * fair market                <- uncertainty shrinkage
  probability interval = range of w' * model + (1 - w') * f over w' in [w_lo, w_hi] (95% interval of the weight)
                       and f in the fair probabilities of the production de-vig methods (power, Shin, multiplicative)
  conservative prob  = lower end of that interval (normally w_lo * model + (1 - w_lo) * lowest fair probability)
  EV                 = adjusted prob * odds - 1;  EV interval = probability interval * odds - 1

w (model weight) comes from out-of-sample evidence: the blend weight that minimised log loss against the
market in the walk-forward backtest, with a block-bootstrap 95% interval. A market is VALIDATED only when
that interval excludes zero; otherwise the model gets no weight and nothing in that market can qualify
(this gate cannot be switched off). w is further scaled by the prediction's confidence.
A positive raw model EV alone never qualifies a bet, and neither does a positive EV that disappears at
the lower bound of the weight.

Every selection passes or fails seven named gates (audit phase 4): data quality, model validation, probability
uncertainty, market comparison, EV threshold, freshness and risk. It qualifies only if no gate fails; the Final
Decision agent can still fail a gate (price age, other bookmakers' consensus, injuries), never pass one.

Ranking uses the conservative probability: rank score = expected log growth per bet at full Kelly on the
conservative probability (in basis points). A selection whose value disappears at the lower end of the interval
ranks at 0, however high its point EV.

The evidence grade (NOT VALIDATED / NOT QUALIFIED / LOW / MEDIUM / HIGH, `evidence_grade`) is never derived from
the size of the model probability: it counts which pieces of evidence exist (validated weight, value surviving
the uncertainty, fresh price, other bookmakers' consensus, a validated paper record).

Selections without a fair market probability (an incomplete market in the offer) are not evaluated:
there is no assumed margin.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from ..data_collection.odds_quality import USABLE
from ..domain import MARKETS, ModelPrediction, OfferedOdd, selection_label
from .fair import FairPrice, fair_prices

SUSPICIOUS_EDGE = 0.12          # model vs market gap this large usually means missing info
MIN_START_MINUTES = 10          # no recommendation this close to (or after) the start
UNVALIDATED_TAG = "UNVALIDATED \u00b7 research only"
# de-vig methods that production may use; their spread is part of the probability interval
PRODUCTION_DEVIG = ("power", "shin", "multiplicative")
GATES = ("data_quality", "model_validation", "uncertainty", "market_comparison", "ev_threshold", "freshness", "risk")
GATE_TITLES = {"data_quality": "Data quality", "model_validation": "Model validation",
               "uncertainty": "Probability uncertainty", "market_comparison": "Market comparison",
               "ev_threshold": "EV threshold", "freshness": "Freshness", "risk": "Risk"}
GRADES = ("NOT VALIDATED", "NOT QUALIFIED", "LOW", "MEDIUM", "HIGH")
MEDIUM_MIN_DATA_QUALITY = 75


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
    model_weight_hi: float = 0.0              # upper end of the weight range used for the interval
    fair_prob_range: tuple | None = None      # (lowest, highest) fair probability across PRODUCTION_DEVIG
    prob_interval: tuple | None = None        # (low, high) probability interval
    ev_interval: tuple | None = None          # (low, high) EV interval; low = ev_conservative
    market_disagreement: float | None = None  # model prob - fair market prob
    gates: dict = field(default_factory=dict)  # gate -> {"status": pass|fail|not_evaluated, "detail": [...]}
    evidence_grade: str = "NOT VALIDATED"
    grade_notes: list[str] = field(default_factory=list)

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
    status: str        # validated | backtest_only | not_significant | no_interval | no_evidence
    w_hi: float = 0.0  # upper end of the weight range (95% bound when validated; the point weight otherwise)

    @property
    def validated(self) -> bool:
        return self.status == "validated"


def model_weight(settings: dict, evidence: dict | None, market: str, confidence: float,
                 line: float | None = None) -> WeightInfo:
    """Model weight for one market and line. Evidence is keyed per market and line (e.g. 'OU:2.5'):
    validating over 2.5 says nothing about over 3.5.

    * validated: n >= MIN_EVIDENCE_N, the bootstrap 95% interval of w lies above zero, AND this model version passed the locked
      future holdout for this market (`holdout`, attached by research.holdout.evaluate.attach from the append-only results);
    * backtest_only: the same backtest result without that proof. The history was looked at many times, so a good backtest alone
      is a candidate for a test on new matches, not a reason to bet. The point weight is shown for research only;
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
        proof = ev.get("holdout") or {}
        if ev.get("significant") is True and ci and float(ci[0]) > 0 and proof.get("passed") is not True:
            return WeightInfo(min(1.0, w_pt * scale), 0.0, f"walk-forward backtest (n={n}): w={w_pt:.2f}, 95% CI [{ci[0]:.2f}, "
                              f"{ci[1]:.2f}], not confirmed on the locked future holdout", "backtest_only", min(1.0, w_pt * scale))
        if ev.get("significant") is True and ci and float(ci[0]) > 0:
            return WeightInfo(min(1.0, w_pt * scale), min(1.0, float(ci[0]) * scale),
                              f"walk-forward backtest (n={n}): w={w_pt:.2f}, 95% CI [{ci[0]:.2f}, {ci[1]:.2f}]",
                              "validated", min(1.0, max(float(ci[1]), w_pt) * scale))
        if ev.get("significant") is False or (ci and float(ci[0]) <= 0):
            lo, hi = ci or (0.0, 0.0)
            return WeightInfo(0.0, 0.0, f"walk-forward backtest (n={n}): w={w_pt:.2f}, 95% CI [{lo:.2f}, {hi:.2f}] "
                                        "includes 0 -> 0", "not_significant")
        return WeightInfo(min(1.0, w_pt * scale), 0.0,
                          f"walk-forward backtest (n={n}) without a bootstrap interval: w={w_pt:.2f} is a point "
                          "estimate only", "no_interval", min(1.0, w_pt * scale))
    prior = float(settings["filter.prior_model_weight"])
    return WeightInfo(min(1.0, prior * scale), 0.0, "prior (no out-of-sample evidence yet)", "no_evidence",
                      min(1.0, prior * scale))


def kelly_growth(p: float, odds: float) -> float:
    """Expected log growth of one bet staked at full Kelly for win probability p (0 when there is no edge)."""
    b = odds - 1.0
    if b <= 0 or not (0.0 < p < 1.0):
        return 0.0
    f = (p * b - (1.0 - p)) / b
    if f <= 0:
        return 0.0
    return p * math.log1p(f * b) + (1.0 - p) * math.log1p(-f)


def probability_interval(p_model: float, w_lo: float, w_hi: float, fair_lo: float, fair_hi: float) -> tuple:
    """Range of w * p_model + (1 - w) * f over w in [w_lo, w_hi] and f in [fair_lo, fair_hi] (bilinear: the
    extremes are at the corners)."""
    corners = [w * p_model + (1.0 - w) * f for w in (w_lo, w_hi) for f in (fair_lo, fair_hi)]
    return min(corners), max(corners)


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
    are not evaluated; they are appended to `unpriced` (when given) with the reason.

    When the offer carries times and data statuses (odds_quality), prices of one market seen too far apart have no fair
    probability, and only a VERIFIED or MANUAL price can qualify."""
    now = now or datetime.now(timezone.utc)
    first_seen_odds = first_seen_odds or {}
    groups: dict[tuple, dict[str, OfferedOdd]] = {}
    for o in offered:
        if o.market in MARKETS:
            groups.setdefault(_group_key(o), {})[o.selection] = o
    method = settings.get("filter.devig_method", "power")
    apart = _seen_apart(groups)
    odds_groups = {k: {s: o.odds for s, o in v.items()} for k, v in groups.items() if k not in apart}
    fair = fair_prices(odds_groups, method)
    # the other defensible de-vig methods: their spread widens the probability interval
    by_method = {m: (fair if m == method else fair_prices(odds_groups, m)) for m in PRODUCTION_DEVIG}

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
                                     "reason": apart.get((market, line)) or "market incomplete or invalid in the offer: no fair "
                                               "probability (no assumed margin is used), not evaluated"})
                continue
            alts = [fm[key].prob for fm in by_method.values() if key in fm] + [fp.prob]
            c = _evaluate_selection(event, o, market, line, fp, pred, settings, evidence,
                                    first_seen_odds, start, now, sport_backtested, (min(alts), max(alts)))
            out.append(c)
    return out


def _seen_apart(groups: dict) -> dict[tuple, str]:
    """Markets whose prices were not seen together: a margin computed from them belongs to an offer that never existed.
    Double chance is priced from 1X2, so the two must have been seen together as well."""
    from ..data_collection.odds_quality import ALIGN_MINUTES

    def span(offers) -> float:
        t = [datetime.fromisoformat(o.seen_at.replace("Z", "+00:00")) for o in offers if o.seen_at]
        return (max(t) - min(t)).total_seconds() / 60 if t else 0.0
    out = {}
    for k, v in groups.items():
        both = list(v.values()) + (list(groups.get(("1X2", None), {}).values()) if k[0] == "DC" else [])
        if span(both) > ALIGN_MINUTES:
            out[k] = (f"prices of this market were seen {span(both):.0f} minutes apart (limit {ALIGN_MINUTES:g}): they cannot be compared, "
                      "enter or refresh the whole market")
    return out


class _Gates:
    """Collects the outcome of the seven gates. `fail` also records the reason in the flat list that the UI and the
    paper ledger have always used, in the order the checks run."""

    def __init__(self):
        self.reasons: list[str] = []
        self.g = {k: {"status": "pass", "detail": []} for k in GATES}

    def ok(self, gate: str, text: str) -> None:
        self.g[gate]["detail"].append(text)

    def fail(self, gate: str, text: str) -> None:
        self.g[gate]["status"] = "fail"
        self.g[gate]["detail"].append(text)
        self.reasons.append(text)

    def skip(self, gate: str, text: str) -> None:
        if self.g[gate]["status"] == "pass":
            self.g[gate]["status"] = "not_evaluated"
        self.g[gate]["detail"].append(text)


def _evaluate_selection(event, o: OfferedOdd, market, line, fp: FairPrice, pred: ModelPrediction, settings,
                        evidence, first_seen_odds, start, now, sport_backtested,
                        fair_range: tuple | None = None) -> BetCandidate:
    p_model = float(pred.probs[(market, o.selection, line)])
    implied = 1.0 / o.odds
    p_fair = fp.prob
    f_lo, f_hi = fair_range or (p_fair, p_fair)
    notes: list[str] = []
    if fp.source != "market":
        notes.append(f"Fair probability {fp.source} (same offer, {fp.method} de-vig).")
    wi = model_weight(settings, evidence, market, pred.confidence, line)
    w = wi.w
    p_adj = w * p_model + (1 - w) * p_fair
    p_lo, p_hi = probability_interval(p_model, wi.w_lo, max(wi.w_hi, w), f_lo, f_hi)
    p_cons = p_lo
    ev_raw = p_model * o.odds - 1
    ev = p_adj * o.odds - 1
    ev_cons = p_cons * o.odds - 1
    edge = p_adj - p_fair
    fs = first_seen_odds.get((market, o.selection, line))
    move = None if not fs else (o.odds / fs - 1) * 100.0
    ek = evidence_key(market, line)
    G = _Gates()
    # risk
    if settings.get("risk.system_stopped"):
        G.fail("risk", "System is stopped (kill switch).")
    # freshness (the price age and the dataset age are checked by the Final Decision agent)
    mins = (start - now).total_seconds() / 60
    if mins < MIN_START_MINUTES:
        G.fail("freshness", f"Event starts in <{MIN_START_MINUTES} minutes or has started.")
    else:
        G.ok("freshness", f"starts in {mins / 60:.1f} h (minimum {MIN_START_MINUTES} min)")
    # model validation: always on
    if wi.status == "no_evidence":
        G.fail("model_validation", f"{UNVALIDATED_TAG}: market {ek} has no out-of-sample backtest evidence "
                                   f"(n>={MIN_EVIDENCE_N}).")
    elif wi.status == "backtest_only":
        G.fail("model_validation", f"{UNVALIDATED_TAG}: the backtest for {ek} looks better than the market, but this model version has not "
                                   "passed the locked test on future matches.")
    elif wi.status == "no_interval":
        G.fail("model_validation", f"{UNVALIDATED_TAG}: backtest evidence for {ek} has no bootstrap interval; a "
                                   "point estimate of the model weight is not evidence.")
    elif wi.status == "not_significant":
        G.fail("model_validation", f"{UNVALIDATED_TAG}: backtest shows no significant information over the market "
                                   f"for {ek} (95% CI of the model weight includes 0).")
    elif w < 0.05:
        G.fail("model_validation", f"Model weight {w:.2f} after confidence scaling is below 0.05: the model adds "
                                   "too little over the market here.")
    else:
        G.ok("model_validation", f"model weight for {ek} validated: {wi.source}")
    if wi.status != "validated":
        notes.append(f"{UNVALIDATED_TAG}: the model weight is not a measured edge.")
    if not sport_backtested:
        G.fail("model_validation", f"{pred.sport} model has not been backtested - recommendations disabled.")
    # data quality: the price itself, then the statistics
    if o.status is not None:
        if o.status in USABLE:
            G.ok("data_quality", f"price status {o.status}" + (f", seen {o.seen_at[:16]} UTC" if o.seen_at else ""))
        else:
            G.fail("freshness" if o.status == "STALE" else "data_quality",
                   f"Price status {o.status}: {o.reason or 'not a usable price'}.")
    if pred.data_quality < settings["filter.min_data_quality"]:
        G.fail("data_quality", f"Data quality {pred.data_quality:.0f} < {settings['filter.min_data_quality']}.")
    else:
        G.ok("data_quality", f"data quality {pred.data_quality:.0f} >= {settings['filter.min_data_quality']}")
    if pred.confidence < settings["filter.min_confidence"]:
        G.fail("data_quality", f"Model confidence {pred.confidence:.0f} < {settings['filter.min_confidence']}.")
    else:
        G.ok("data_quality", f"model confidence (sample size, agreement of components) {pred.confidence:.0f} >= "
                             f"{settings['filter.min_confidence']}")
    # risk: odds range
    if not (settings["filter.min_odds"] <= o.odds <= settings["filter.max_odds"]):
        G.fail("risk", f"Odds {o.odds} outside [{settings['filter.min_odds']}, {settings['filter.max_odds']}].")
    else:
        G.ok("risk", f"odds {o.odds} within [{settings['filter.min_odds']}, {settings['filter.max_odds']}]")
    # EV threshold
    if ev_raw <= 0:
        G.fail("ev_threshold", "Model sees no value even before shrinkage.")
    elif ev < settings["filter.min_ev"]:
        G.fail("ev_threshold", f"EV after uncertainty shrinkage {ev:+.1%} < {settings['filter.min_ev']:.0%}.")
    else:
        G.ok("ev_threshold", f"EV after shrinkage {ev:+.1%} >= {settings['filter.min_ev']:.0%}")
    if ev_raw > 0 and edge < settings["filter.min_edge"]:
        G.fail("ev_threshold", f"Edge vs fair market {edge:+.1%} < {settings['filter.min_edge']:.0%}.")
    elif ev_raw > 0:
        G.ok("ev_threshold", f"edge vs fair market {edge:+.1%} >= {settings['filter.min_edge']:.0%}")
    # probability uncertainty
    spread = (f" and {f_hi - f_lo:.2%} between de-vig methods" if f_hi - f_lo > 5e-5 else "")
    if ev_raw <= 0:
        G.skip("uncertainty", "not evaluated: no value even at the point estimate")
    elif ev_cons <= 0:
        G.fail("uncertainty", f"EV at the lower end of the uncertainty interval is {ev_cons:+.1%} (lower 95% bound "
                              f"of the model weight {wi.w_lo:.2f}{spread}): the value does not survive the "
                              "uncertainty of the evidence.")
    else:
        G.ok("uncertainty", f"EV interval {ev_cons:+.1%} to {p_hi * o.odds - 1:+.1%} stays positive "
                            f"(weight {wi.w_lo:.2f}-{max(wi.w_hi, w):.2f}{spread})")
    # market comparison
    if p_model - p_fair > SUSPICIOUS_EDGE:
        G.fail("market_comparison", f"Model disagrees with market by {p_model - p_fair:+.1%}: likely information "
                                    "the model lacks (injuries, line-ups, motivation). Skipped as unreliable.")
    else:
        G.ok("market_comparison", f"model vs de-vigged AdmiralBet {p_model - p_fair:+.1%} (limit "
                                  f"{SUSPICIOUS_EDGE:+.0%})")
    if move is not None and move < -settings["filter.max_odds_drift_pct"]:
        G.fail("market_comparison", f"Odds shortened {move:.1f}% since first seen - market moved against the bet; "
                                    "re-check before playing.")
    elif move is not None and move > settings["filter.max_odds_drift_pct"]:
        notes.append(f"Odds drifted +{move:.1f}% since first seen; market may know something the model doesn't.")
    reasons = G.reasons
    # scores (presentation and ranking only; they never qualify a selection). Ranking and the value score use
    # the CONSERVATIVE probability: value that disappears at the lower end of the interval ranks at 0.
    prob_score = 100 * p_adj
    value_score = max(0.0, min(100.0, ev_cons / 0.10 * 100))
    risk_score = 100 * (0.45 * (1 - p_adj) + 0.2 * (1 - pred.confidence / 100)
                        + 0.2 * (1 - pred.data_quality / 100) + 0.15 * min(1.0, abs(move or 0) / 10))
    rank = kelly_growth(p_cons, o.odds) * 1e4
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
        details={**pred.details, "evidence_n": ((evidence or {}).get(ek) or {}).get("n"),
                 **({"price": {"status": o.status, "origin": o.origin, "seen_at": o.seen_at, "reason": o.reason,
                               "snapshot_id": o.snapshot_id}} if o.status else {})},   # own copy: later agents add facts about THIS selection
        fair_odds=1.0 / p_fair if p_fair > 0 else None, devig_method=fp.method,
        fair_source=fp.source, model_weight_lo=wi.w_lo, conservative_prob=p_cons, ev_conservative=ev_cons,
        validation_status=wi.status, home=event.get("home"), away=event.get("away"),
        model_weight_hi=max(wi.w_hi, w), fair_prob_range=(f_lo, f_hi), prob_interval=(p_lo, p_hi),
        ev_interval=(ev_cons, p_hi * o.odds - 1), market_disagreement=p_model - p_fair, gates=G.g,
    )
    c.evidence_grade, c.grade_notes = evidence_grade(c, settings)
    c.rationale = build_rationale(c, pred)
    return c


def fail_gate(c: BetCandidate, gate: str, text: str) -> None:
    """A later check (Final Decision) fails a gate. It can only demote: it never passes a failed gate."""
    g = c.gates.setdefault(gate, {"status": "pass", "detail": []})
    g["status"] = "fail"
    g["detail"].append(text)


def note_gate(c: BetCandidate, gate: str, text: str) -> None:
    c.gates.setdefault(gate, {"status": "pass", "detail": []})["detail"].append(text)


def evidence_grade(c: BetCandidate, settings: dict, *, price_age_checked: bool = False,
                   reference_agrees: bool = False, paper_validated: bool = False) -> tuple[str, list[str]]:
    """How much evidence supports a selection, from evidence only (never from the size of its probability):

    NOT VALIDATED  the market's model weight is not validated out of sample;
    NOT QUALIFIED  validated, but at least one gate failed;
    LOW            all gates passed;
    MEDIUM         + conservative EV >= the minimum EV, data quality >= 75 and the AdmiralBet price age was checked;
    HIGH           + other bookmakers' consensus checked and agreeing, and the paper strategy validated
                   (>= 500 settled paper bets, positive CLV, yield CI above 0, ... see learning.paper).
    Returns (grade, what is missing for the next grades)."""
    if c.validation_status != "validated":
        return "NOT VALIDATED", ["The model weight for this market is not validated out of sample."]
    if not c.qualified:
        return "NOT QUALIFIED", ["At least one gate failed."]
    missing_medium = []
    ev_cons = c.ev_conservative if c.ev_conservative is not None else -1.0
    if ev_cons < float(settings["filter.min_ev"]):
        missing_medium.append(f"conservative EV {ev_cons:+.1%} is below {float(settings['filter.min_ev']):.0%}")
    if c.data_quality < MEDIUM_MIN_DATA_QUALITY:
        missing_medium.append(f"data quality {c.data_quality:.0f} < {MEDIUM_MIN_DATA_QUALITY}")
    if not price_age_checked:
        missing_medium.append("the AdmiralBet price age was not checked")
    missing_high = []
    if not reference_agrees:
        missing_high.append("no agreeing consensus of other bookmakers (reference odds not available or not +EV)")
    if not paper_validated:
        missing_high.append("the paper strategy is NOT VALIDATED (needs >= 500 settled paper bets and the other "
                            "criteria)")
    if missing_medium:
        return "LOW", [f"For MEDIUM: {m}." for m in missing_medium] + [f"For HIGH: {m}." for m in missing_high]
    if missing_high:
        return "MEDIUM", [f"For HIGH: {m}." for m in missing_high]
    return "HIGH", []


def _rank_key(c: BetCandidate) -> tuple:
    ev_cons = getattr(c, "ev_conservative", None)
    ev_cons = -math.inf if ev_cons is None else ev_cons
    return (c.qualified, c.rank_score, ev_cons, c.ev)


def rank_candidates(cands: list[BetCandidate]) -> list[BetCandidate]:
    """Qualified first, then by conservative Kelly growth, conservative EV and point EV."""
    return sorted(cands, key=_rank_key, reverse=True)


def best_per_event(cands: list[BetCandidate]) -> list[BetCandidate]:
    """At most one qualified selection per event (avoids correlated duplicates): the best by the conservative
    ranking."""
    best: dict[int, BetCandidate] = {}
    for c in cands:
        if not c.qualified:
            continue
        if c.event_id not in best or _rank_key(c) > _rank_key(best[c.event_id]):
            best[c.event_id] = c
    return rank_candidates(list(best.values()))
