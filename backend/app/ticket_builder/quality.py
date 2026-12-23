"""What a ticket is worth looking at for, and what speaks against it.

* reasons_for / reasons_against: plain sentences from the stored facts of one selection
* simulate: Monte Carlo of the ticket (win probability with its error, number of winning legs, the same money on singles, risk of
  a large loss over many such bets)
* quality_score: seven visible components from 0 to 100 (validation of the model, reliability of the data, disagreement with the
  market, conservative EV, dependence between the legs, sample size, validation of the strategy). The score describes the evidence
  behind a ticket. It is NOT the probability that the ticket wins: a verdict in words comes first and names every part without
  evidence. Something that was not measured or not compared gets 0 points, never a middle value.
"""
from __future__ import annotations

import itertools
import math

import numpy as np
from scipy.stats import norm

from ..probability_engine.monte_carlo import bankroll_paths, latent_correlation, nearest_psd, ticket_win_probability

SIMS = 100_000
SERIES = 100                 # number of equal bets in the large-loss simulation
SERIES_WEEK = 10             # bets of one week in the stress variant of that simulation
SERIES_RHO = 0.10            # stress assumption, NOT measured: how strongly the results of one week move together
REFERENCE_MAX_AGE_H = 24.0   # an older consensus (or one of unknown age) can object but never confirm
DISAGREE_LIMIT = 0.10        # model this far from the consensus = 0 points (the default of decision.max_reference_disagreement)
PRICE_POINTS = {"VERIFIED": 100, "MANUAL": 75}        # every other status (stale, simulated, unverified, unknown) = 0
STATUS_TEXT = {"validated": "the model beat the market in the locked test on future matches",
               "not_significant": "the model shows no significant information beyond the market for this kind of bet",
               "backtest_only": "the model looked better than the market on old matches only; the locked test on future matches is not passed",
               "no_interval": "the evidence for this market has no confidence interval", "no_evidence": "this market was never tested out of sample"}
WEIGHTS = {"model": 0.20, "strategy": 0.20, "conservative_ev": 0.20, "data": 0.12, "disagreement": 0.12, "correlation": 0.08, "sample": 0.08}
TITLES = {"model": "Model validation", "data": "Data reliability", "disagreement": "Market disagreement", "conservative_ev": "Conservative EV",
          "correlation": "Correlation risk", "sample": "Sample size", "strategy": "Strategy validation"}


# ---------------------------------------------------------------------------------------------- one selection
def _market(c) -> dict:
    return (c.details or {}).get("market") or {}


def price_facts(c) -> dict | None:
    """Status, origin and time of the AdmiralBet price; None = the origin was not recorded."""
    return (getattr(c, "details", None) or {}).get("price")


def reference_facts(c) -> dict | None:
    """The other bookmakers' consensus next to this selection, or None when there is none."""
    m = (getattr(c, "details", None) or {}).get("market") or {}
    if m.get("reference_prob") is None:
        return None
    x = lambda k, d: None if m.get(k) is None else round(float(m[k]), d)
    return {"prob": x("reference_prob", 4), "fair_odds": x("reference_fair_odds", 3), "books": m.get("reference_books"), "spread": x("reference_spread", 4),
            "age_hours": x("reference_age_hours", 1), "ev": x("ev_vs_reference", 4), "model_minus": x("model_minus_reference", 4), "fresh": _fresh(m)}


def _fresh(m: dict) -> bool:
    return m.get("reference_age_hours") is not None and m["reference_age_hours"] <= REFERENCE_MAX_AGE_H


def _missing(c, side: str) -> list[str]:
    return ((c.details or {}).get("injuries") or {}).get(f"{side}_missing") or []


def reasons_for(c) -> list[str]:
    out, m = [], _market(c)
    if c.ev > 0:
        out.append(f"Estimated EV {c.ev:+.1%} at odds {c.odds:.2f}.")
    if c.ev_conservative is not None and c.ev_conservative > 0:
        out.append(f"EV stays positive at the conservative estimate ({c.ev_conservative:+.1%}).")
    if c.validation_status == "validated":
        out.append(STATUS_TEXT["validated"].capitalize() + ".")
    if m.get("reference_prob") is not None and _fresh(m) and m.get("ev_vs_reference", 0) > 0:
        out.append(f"The price is above the fair odds of {m['reference_books']} other bookmakers ({c.odds:.2f} against {m['reference_fair_odds']:.2f}).")
    if c.data_quality >= 80:
        out.append(f"Data quality {c.data_quality:.0f} of 100.")
    return out


def reasons_against(c) -> list[str]:
    out, m = [], _market(c)
    if c.validation_status != "validated":
        out.append(STATUS_TEXT.get(c.validation_status, "the model is not validated").capitalize() + ".")
    if c.ev_conservative is not None and c.ev_conservative <= 0:
        out.append(f"At the conservative estimate the EV is {c.ev_conservative:+.1%}.")
    price = price_facts(c)
    if price is None:
        out.append("The origin of the AdmiralBet price is not recorded.")
    elif price["status"] == "MANUAL":
        out.append("The AdmiralBet price was entered by hand; no source confirmed it.")
    elif price["status"] != "VERIFIED":
        out.append(f"Price status {price['status']}: {price.get('reason') or 'not a usable price'}.")
    if m.get("reference_prob") is None:
        out.append("No prices of other bookmakers to compare with.")
    elif not _fresh(m):
        out.append("The prices of the other bookmakers are " + ("of unknown age" if m.get("reference_age_hours") is None else
                   f"{m['reference_age_hours']:.0f} hours old") + ", too old to confirm anything.")
    elif m.get("ev_vs_reference", 0) <= 0:
        out.append(f"Other bookmakers see no value: their fair odds are {m['reference_fair_odds']:.2f}.")
    if c.odds_movement_pct is not None and c.odds_movement_pct <= -2:
        out.append(f"The price fell by {abs(c.odds_movement_pct):.1f}% since it was first seen.")
    elif c.odds_movement_pct is not None and c.odds_movement_pct >= 2:
        out.append(f"The price rose by {c.odds_movement_pct:.1f}%: the market moved away from this selection.")
    gap = c.market_disagreement
    if gap is not None and gap > 0.05:
        out.append(f"The model is {gap * 100:.0f} points above the market. In the past the market was usually closer.")
    if c.data_quality < 80:
        out.append(f"Data quality only {c.data_quality:.0f} of 100.")
    names = _missing(c, "home") + _missing(c, "away")
    if names:
        out.append(f"Reported absences the model does not know: {', '.join(names[:4])}.")
    elif not (c.details or {}).get("injuries"):
        out.append("No injury report for this match.")
    return out


# ---------------------------------------------------------------------------------------------------- simulation
def simulate(probs: list[float], odds: list[float], corr: np.ndarray | None = None, stake: float = 0.0, n: int = SIMS, seed: int = 7) -> dict:
    """The same simulated outcomes for the ticket and for equal singles, so both are compared under the same dependence.
    Returns are per unit staked. stake: fraction of the bankroll per bet for the large-loss risk (0 = 1% is shown)."""
    p, o = np.asarray(probs, dtype=float), np.asarray(odds, dtype=float)
    k = len(p)
    z = np.random.default_rng(seed).standard_normal((n, k))
    if corr is not None and k > 1:
        z = z @ np.linalg.cholesky(nearest_psd(np.asarray(corr, dtype=float))).T
    win = z < norm.ppf(p)
    allw = win.all(1)
    total = float(np.prod(o))
    ticket, singles = np.where(allw, total - 1, -1.0), (np.where(win, o, 0.0).sum(1) / k) - 1
    pa = float(allw.mean())
    d = lambda x: {"expected_return": round(float(x.mean()), 4), "std": round(float(x.std()), 4), "p_loss": round(float((x < 0).mean()), 4),
                   "p_lose_everything": round(float((x <= -1 + 1e-12).mean()), 4)}
    f = stake if stake > 0 else 0.01
    bets = [(f, total, float(np.clip(pa, 1e-6, 1 - 1e-6)))] * SERIES
    show = lambda s: {"p_overall_loss": round(s["p_loss"], 4), "result_p5": round(s["final_p5"] - 1, 4), "result_p95": round(s["final_p95"] - 1, 4),
                      "max_drawdown_p95": round(s["max_drawdown_p95"], 4)}
    return {"n": n, "p_all": round(pa, 4), "p_all_se": round(math.sqrt(pa * (1 - pa) / n), 5),
            "winning_legs": [round(float((win.sum(1) == i).mean()), 4) for i in range(k + 1)], "ticket": d(ticket), "singles": d(singles),
            "series": {"bets": SERIES, "stake_pct": round(100 * f, 2), **show(bankroll_paths(bets, 1.0, 4000, seed + 1)),
                       "stress": show(bankroll_paths(bets, 1.0, 4000, seed + 1, SERIES_WEEK, SERIES_RHO)),
                       "note": f"The same bet repeated {SERIES} times, if the estimated probability is right. The first numbers treat the bets as "
                               f"independent. In the stress case {SERIES_WEEK} bets of a week win and lose together more often (correlation "
                               f"{SERIES_RHO:g}, chosen as a test, not measured)."}}


# --------------------------------------------------------------------------------------------------- quality score
def quality_score(legs: list, e: dict, deps: list[dict], paper_validated: bool) -> dict:
    worst = lambda f: min(f(c) for c in legs)
    st = {"validated": 100, "not_significant": 0, "backtest_only": 25, "no_interval": 25, "no_evidence": 0}
    n_ev = worst(lambda c: float((c.details or {}).get("evidence_n") or 0))
    price = [(price_facts(c) or {}).get("status") for c in legs]
    price_pts = min(PRICE_POINTS.get(p, 0) for p in price)
    data_pts = worst(lambda c: float(c.data_quality))
    risk = correlation_risk(legs, e, deps)
    parts = {
        "model": (worst(lambda c: st.get(c.validation_status, 0)), "; ".join(sorted({STATUS_TEXT.get(c.validation_status, "not validated") for c in legs}))),
        "strategy": (100 if paper_validated else 0, "paper trading confirmed the strategy" if paper_validated else
                     "paper trading has not confirmed the strategy (500 settled bets and positive results are needed)"),
        "conservative_ev": (float(np.clip(e["ev_pess"] / 0.10, 0, 1) * 100), f"conservative EV {e['ev_pess']:+.1%} (100 points from +10%)"),
        "data": (min(price_pts, data_pts), f"lowest data quality of the legs {data_pts:.0f}; AdmiralBet price "
                 + ", ".join(sorted({(p or "of unrecorded origin").lower() for p in price}))),
        "disagreement": _disagreement(legs),
        "correlation": ({"none": 100.0, "low": 100.0, "medium": 50.0}.get(risk, 0.0),
                        "single, no dependence" if len(legs) == 1 else f"{risk}: " + "; ".join(sorted({d["note"] for d in deps}))),
        "sample": (100 * min(1.0, n_ev / 5000), f"{n_ev:.0f} matches in the out-of-sample test (100 points from 5,000)"),
    }
    comp = [{"key": k, "title": TITLES[k], "score": round(float(v)), "weight": WEIGHTS[k], "why": why} for k, (v, why) in parts.items()]
    low = min(comp, key=lambda x: (x["score"], -x["weight"]))
    small = lambda t: t[0].lower() + t[1:]
    none = [small(x["title"]) for x in comp if x["score"] == 0]
    verdict = (f"EVIDENCE INCOMPLETE: nothing supports {', '.join(none)}" if none else
               f"EVIDENCE WEAK: {small(low['title'])}" if low["score"] < 50 else "EVERY PART HAS EVIDENCE")
    return {"verdict": verdict, "complete": not none, "total": round(sum(x["score"] * x["weight"] for x in comp)), "components": comp, "weakest": low["title"], "weakest_score": low["score"],
            "note": "Points for the evidence behind the ticket. They are not the probability of winning, and a high total does not replace a missing part."}


def _disagreement(legs: list) -> tuple[float, str]:
    """100 = the price is above the consensus' fair odds and the model agrees with the consensus; falls to 0 at DISAGREE_LIMIT."""
    pts, why = [], set()
    for c in legs:
        m = _market(c)
        if m.get("reference_prob") is None:
            pts.append(0.0)
            why.add("no prices of other bookmakers to compare with")
        elif not _fresh(m):
            pts.append(0.0)
            why.add("the prices of other bookmakers are too old or of unknown age")
        elif m.get("ev_vs_reference", 0) <= 0:
            pts.append(0.0)
            why.add("the other bookmakers see no value at this price")
        else:
            gap = abs(m["model_minus_reference"]) if m.get("model_minus_reference") is not None else DISAGREE_LIMIT
            pts.append(100 * max(0.0, 1 - gap / DISAGREE_LIMIT))
            why.add(f"the estimate is {gap * 100:.1f} points from the consensus of {m.get('reference_books')} bookmakers")
    return min(pts), "; ".join(sorted(why))


def correlation_risk(legs: list, e: dict, deps: list[dict]) -> str:
    """none (single) | not measured | low, medium, high = how much of the win probability the measured dependence takes away
    at the lower end of its interval (below 2%, below 5%, more)."""
    if len(legs) == 1:
        return "none"
    if not deps or any(d.get("basis") != "measured" for d in deps):
        return "not measured"
    naive = math.prod(c.adjusted_prob for c in legs)
    lost = 1 - e["p"] / naive if e.get("p") is not None and naive > 0 else 0.0
    return "low" if lost < 0.02 else "medium" if lost < 0.05 else "high"


def dependence_range(legs: list, deps: list[dict]) -> list[float] | None:
    """The win probability at both ends of the 95% intervals of the measured correlations (not capped at zero)."""
    k = len(legs)
    if k < 2 or any(d.get("phi_ci95") is None for d in deps):
        return None
    p, out = [c.adjusted_prob for c in legs], []
    for end in (0, 1):
        C = np.eye(k)
        for (i, j), d in zip(itertools.combinations(range(k), 2), deps):
            C[i, j] = C[j, i] = latent_correlation(float(d["phi_ci95"][end]), p[i], p[j])
        out.append(round(ticket_win_probability(p, C)["p_all"], 4))
    return out


def model_range(legs: list, corr) -> list[float] | None:
    """The win probability with every leg at the lower and at the upper end of its own uncertainty interval."""
    iv = [getattr(c, "prob_interval", None) for c in legs]
    if any(x is None for x in iv):
        return None
    return [round(ticket_win_probability([min(max(x[i], 1e-6), 1 - 1e-6) for x in iv], corr)["p_all"], 4) for i in (0, 1)]


def analyse(legs: list, e: dict, deps: list[dict], corr, stake: float, paper_validated: bool) -> dict:
    from .builder import conservative_prob
    naive = math.prod(c.adjusted_prob for c in legs)
    weakest = min(legs, key=lambda c: (conservative_prob(c) * c.odds - 1, c.adjusted_prob))
    sim = simulate([c.adjusted_prob for c in legs], [c.odds for c in legs], corr, stake)
    diff = sim["p_all"] - e["p"]
    return {"market_prob": round(e["p_market"], 4), "market_basis": e.get("market_basis"), "market_ev": round(e["p_market"] * e["odds"] - 1, 4), "product_if_independent": round(naive, 4),
            "correlation_risk": correlation_risk(legs, e, deps), "correlation_effect": round(e["p"] - naive, 5),
            "dependence_range": dependence_range(legs, deps), "model_range": model_range(legs, corr), "method": e["method"],
            # two independent calculations of the same number: numerical integration and simulation
            "simulation_check": {"difference": round(diff, 5), "agrees": bool(abs(diff) <= 4 * sim["p_all_se"] + 1e-4)},
            "weakest_leg": {"event": weakest.event_label, "selection": weakest.selection_label, "odds": weakest.odds,
                            "adjusted_prob": round(weakest.adjusted_prob, 4), "ev_conservative": round(conservative_prob(weakest) * weakest.odds - 1, 4)},
            "simulation": sim,
            "simulation_conservative": {k: v for k, v in simulate([conservative_prob(c) for c in legs], [c.odds for c in legs], corr, stake).items()
                                        if k in ("p_all", "ticket", "singles", "series")},
            "quality": quality_score(legs, e, deps, paper_validated)}
