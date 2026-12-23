"""Checks a combination the user has in mind: how likely is it really, and what does the dependence between the legs do?

Several selections of ONE match are not independent (over 2.5 goals and both teams to score, or a favourite's win and over).
Their joint probability is computed from the score distribution implied by the market (probability_engine/football/market_goals).
When that distribution cannot be derived, the combination is refused instead of assuming independence. Selections of different
matches use the same measured correlations as the ticket builder; a dependence that is not measured is refused too, and the limits
are shown that the probability cannot leave whatever the dependence is.

The result is information. A combination is never recommended here, and the ticket builder itself never puts two selections of one
match on a ticket."""
from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np

from ..data_collection.archive import consensus, goal_prices
from ..data_collection.store import latest_odds
from ..db import Database
from ..domain import MARKETS, selection_label
from ..probability_engine.football import market_goals
from ..probability_engine.football import score_distribution as sd
from ..probability_engine.monte_carlo import ticket_win_probability
from ..research.studies import correlation_studies
from .builder import _corr_matrix, pair_dependence, probability_bounds

SCORE_MARKETS = ("1X2", "DC", "OU", "BTTS")
MAX_LEGS = 8


class CheckError(ValueError):
    pass


def score_matrix(cons: dict | None) -> np.ndarray | None:
    g = market_goals.derive(cons)
    return None if g is None else sd.score_matrices(*(np.array([g["exact"][k]]) for k in ("lam", "mu")), "dixon_coles", np.array([g["exact"]["rho"]]))[0]


def _leg(db: Database, s: dict) -> dict:
    try:
        eid, market, sel = int(s["event_id"]), str(s["market"]).upper(), str(s["selection"]).upper()
        line = None if s.get("line") in (None, "") else float(s["line"])
        odds = None if s.get("odds") in (None, "") else float(s["odds"])
    except (KeyError, TypeError, ValueError):
        raise CheckError("every selection needs a match, a market and a selection") from None
    ev = db.one("SELECT * FROM events WHERE id=?", (eid,))
    if not ev or ev["sport"] != "football":
        raise CheckError("the football match does not exist")
    if market not in SCORE_MARKETS or sel not in MARKETS[market]["selections"] or (market == "OU") != (line is not None):
        raise CheckError(f"this selection cannot be checked: {market} {sel}")
    if line is not None and (line * 2) % 2 != 1:
        raise CheckError("only lines ending in .5 can be checked")
    src = "entered by you"
    if odds is None:
        o = next((o for o in latest_odds(db, eid) if (o.market, o.selection, o.line) == (market, sel, line)), None)
        if o and o.status == "SIMULATED":
            raise CheckError(f"the stored price for {ev['home']} - {ev['away']} is simulated test data, not an AdmiralBet price: enter the odds")
        odds = o and o.odds
        src = "AdmiralBet, last stored price" + ("" if not o or o.status in ("VERIFIED", "MANUAL") else f" ({o.status}: {o.reason})")
    if odds is None:
        raise CheckError(f"no AdmiralBet price is stored for {ev['home']} - {ev['away']}, {selection_label(market, sel, line)}: enter the odds")
    if not 1 < odds <= 1000:
        raise CheckError("decimal odds must be above 1")
    p = db.one("SELECT adjusted_prob, model_prob, conservative_prob, qualified FROM predictions WHERE event_id=? AND market=? AND selection=? AND "
               "IFNULL(line,-999)=IFNULL(?,-999)", (eid, market, sel, line)) or {}
    return {"event_id": eid, "event": f"{ev['home']} - {ev['away']}", "league": ev["league"], "start_time": ev["start_time"], "home": ev["home"],
            "away": ev["away"], "market": market, "selection": sel, "line": line, "label": selection_label(market, sel, line), "odds": odds,
            "odds_source": src, "model_prob": p.get("model_prob"), "adjusted_prob": p.get("adjusted_prob"),
            "conservative_prob": p.get("conservative_prob"), "qualified": bool(p.get("qualified"))}


def check(db: Database, selections: list[dict]) -> dict:
    if not isinstance(selections, list) or not 1 <= len(selections) <= MAX_LEGS:
        raise CheckError(f"choose 1 to {MAX_LEGS} selections")
    legs = [_leg(db, s) for s in selections]
    if len({(x["event_id"], x["market"], x["selection"], x["line"]) for x in legs}) < len(legs):
        raise CheckError("the same selection is there twice")
    groups: dict[int, list[dict]] = {}
    for x in legs:
        groups.setdefault(x["event_id"], []).append(x)
    notes, refused, joint, units = [], [], {}, []
    for eid, g in groups.items():
        cons = goal_prices(db, eid, consensus(db, eid))
        M = score_matrix(cons)
        masks = [sd.selection_mask(x["market"], x["selection"], x["line"]) for x in g]
        for x, m in zip(g, masks):
            direct = (cons or {}).get((x["market"], x["selection"], x["line"]))
            x["market_prob"] = direct["prob"] if direct else float(M[m].sum()) if M is not None else None
            x["market_prob_basis"] = None if x["market_prob"] is None else direct.get("basis", "consensus of other bookmakers") if direct else "derived from their 1X2 and over/under 2.5"
        if len(g) == 1:
            joint[eid] = g[0]["market_prob"]
        elif M is None:
            joint[eid] = None
            refused.append(f"{g[0]['event']}: several selections of one match depend on each other, and the prices needed to compute the "
                           "dependence (1X2 and over/under 2.5 of other bookmakers) are not stored.")
        else:
            both = float(M[np.logical_and.reduce(masks)].sum())
            alone = math.prod(float(M[m].sum()) for m in masks)
            joint[eid] = both
            if both <= 0:
                refused.append(f"{g[0]['event']}: these selections cannot all win.")
            notes.append(f"{g[0]['event']}: the {len(g)} selections together {both:.1%}. Multiplying them as if independent would give {alone:.1%}.")
        units.append(g[0])
    if any(v is None for v in joint.values()) and not refused:
        refused += [f"{groups[e][0]['event']}: no complete prices of other bookmakers, so the market probability is unknown." for e, v in joint.items() if v is None]
    corr, unknown = None, False
    if not refused and len(units) > 1:
        studies = correlation_studies(db)
        c = [SimpleNamespace(event_id=u["event_id"], event_label=u["event"], sport="football", league=u["league"], start_time=u["start_time"],
                             home=u["home"], away=u["away"], market=u["market"], selection=u["selection"], line=u["line"],
                             adjusted_prob=min(max(joint[u["event_id"]], 1e-4), 1 - 1e-4)) for u in units]
        dep = {}
        for i in range(len(c)):
            for j in range(i + 1, len(c)):
                single = len(groups[c[i].event_id]) == len(groups[c[j].event_id]) == 1
                d = pair_dependence(c[i], c[j], studies if single else None)
                if not d["ok"]:
                    unknown = True
                    refused.append(f"{c[i].event_label} and {c[j].event_label}: " + (d["note"] if single or d["basis"] == "rule" else
                                   "several selections of one match together with another match: the dependence is not measured, and independence is not assumed."))
                else:
                    notes.append(f"{c[i].event_label} and {c[j].event_label}: {d['note']}")
                dep[frozenset((c[i].event_id, c[j].event_id))] = {"rho": d.get("rho", 0.0)}
        corr = _corr_matrix(c, dep) if not refused else None
    odds = math.prod(x["odds"] for x in legs)
    out = {"legs": legs, "total_odds": round(odds, 2), "refused": sorted(set(refused)), "notes": sorted(set(notes)), "is_recommendation": False,
           "note": "A check, not a recommendation. A bookmaker may also refuse or price selections of one match differently."}
    if refused:
        if not unknown:
            return {**out, "status": "CANNOT BE EVALUATED"}
        lo, hi = probability_bounds([joint[u["event_id"]] for u in units])
        return {**out, "status": "CANNOT BE EVALUATED", "market_prob_bounds": [round(lo, 4), round(hi, 4)],
                "bounds_note": f"Whatever the dependence is, the market's probability lies between {lo:.1%} and {hi:.1%}; the odds ask for at least "
                               f"{1 / odds:.1%}."}
    p = ticket_win_probability([joint[u["event_id"]] for u in units], corr)["p_all"]
    prod = math.prod(x["market_prob"] for x in legs)
    weakest = min(legs, key=lambda x: x["market_prob"] * x["odds"])
    return {**out, "status": "NO VALUE AGAINST THE MARKET" if p * odds <= 1 else "ABOVE THE MARKET'S FAIR PRICE, NOT PROVEN",
            "market_prob": round(p, 4), "product_if_independent": round(prod, 4), "fair_odds": round(1 / p, 2) if p > 0 else None,
            "ev_against_market": round(p * odds - 1, 4), "all_legs_qualified": all(x["qualified"] for x in legs),
            "weakest_leg": {"event": weakest["event"], "label": weakest["label"], "ev_against_market": round(weakest["market_prob"] * weakest["odds"] - 1, 4)}}
