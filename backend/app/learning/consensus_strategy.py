"""Paper strategy `consensus_price`: AdmiralBet's price above the fair price of the other bookmakers.

Why it exists: on 42,067 real matches no model beat the market, but a retail bookmaker's price above the de-vigged
consensus of the others had a consistently positive closing line value. Its yield was NOT significantly above zero
(EV of 2% or more: 1,771 bets, -1.4%, 95% CI -9.4% to +6.5%). It has never been measured on AdmiralBet. So it is
recorded on paper only, to find out. It never qualifies a selection, never enters a ticket, and its results never
count for the validation of the app's recommendations.

The rule was fixed before the first bet (RULE below) and is stored with every bet. Changing it needs a new version
name, so that results of different rules are never pooled.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from ..data_collection.archive import MIN_CONSENSUS_BOOKS, consensus, dt
from ..db import Database
from .paper import CONSENSUS_PRICE, insert_bet

CONSENSUS_MIN_EV = 0.02
RULE = {"version": "consensus-1", "market": "1X2", "min_books": MIN_CONSENSUS_BOOKS, "min_ev": CONSENSUS_MIN_EV,
        "max_ev": 0.15, "max_gap_hours": 6.0, "max_price_age_hours": 6.0, "one_bet_per_match": True, "stake": "1 unit"}
RULE_TEXT = (f"1X2 only. At least {MIN_CONSENSUS_BOOKS} other bookmakers. AdmiralBet odds x consensus probability - 1 "
             f"between {RULE['min_ev']:.0%} and {RULE['max_ev']:.0%} (above that a price error is more likely). Both prices "
             f"read at most {RULE['max_gap_hours']:g} h apart and AdmiralBet's at most {RULE['max_price_age_hours']:g} h "
             "old. One bet per match, 1 unit.")


def evaluate(db: Database, event: dict, now: datetime | None = None, reference: dict | None = None) -> dict:
    """{"bet": row or None, "reason": why not, "best": the closest selection}. Reads only stored prices."""
    now = now or datetime.now(timezone.utc)
    rows = {r["selection"]: r for r in db.query(
        "SELECT o.selection, o.odds, COALESCE(o.last_seen_at, o.captured_at) seen, o.source, o.id FROM odds_snapshots o "
        "WHERE o.event_id=? AND o.market='1X2' AND o.withdrawn_at IS NULL AND o.id = (SELECT i.id FROM odds_snapshots i "
        "WHERE i.event_id=o.event_id AND i.market='1X2' AND i.selection=o.selection ORDER BY i.captured_at DESC, i.id "
        "DESC LIMIT 1)", (event["id"],))}
    if set(rows) != {"1", "X", "2"}:
        return {"bet": None, "best": None, "reason": "no complete AdmiralBet 1X2 price"}
    seen = min(dt(r["seen"]) for r in rows.values())
    if now - seen > timedelta(hours=RULE["max_price_age_hours"]):
        return {"bet": None, "best": None, "reason": "AdmiralBet price older than the rule allows"}
    ref = reference or consensus(db, event["id"], now=now)
    probs = {s: ((ref or {}).get("consensus") or {}).get(("1X2", s, None)) for s in ("1", "X", "2")}
    if not all(probs.values()) or min(p["n_books"] for p in probs.values()) < RULE["min_books"]:
        return {"bet": None, "best": None, "reason": f"fewer than {RULE['min_books']} other bookmakers"}
    gap = abs((dt(ref["as_of"]) - seen).total_seconds()) / 3600
    ev = {s: rows[s]["odds"] * probs[s]["prob"] - 1 for s in probs}
    s = max(ev, key=ev.get)
    best = {"selection": s, "odds": rows[s]["odds"], "consensus_prob": probs[s]["prob"], "ev": ev[s],
            "books": probs[s]["n_books"], "gap_hours": round(gap, 2)}
    if gap > RULE["max_gap_hours"]:
        return {"bet": None, "best": best, "reason": f"the two prices were read {gap:.0f} h apart"}
    if ev[s] < RULE["min_ev"]:
        return {"bet": None, "best": best, "reason": "no price above the consensus by the required margin"}
    if ev[s] > RULE["max_ev"]:
        return {"bet": None, "best": best, "reason": "difference too large: more likely a price error or missing news"}
    row = {"event_id": event["id"], "sport": event["sport"], "league": event["league"],
           "event_label": f"{event['home']} - {event['away']}", "start_time": event["start_time"], "market": "1X2",
           "selection": s, "line": None, "odds_taken": float(rows[s]["odds"]), "model_version": RULE["version"],
           "model_prob": None, "adjusted_prob": float(probs[s]["prob"]), "fair_market_prob": float(probs[s]["prob"]),
           "ev": float(ev[s]), "confidence": None, "data_quality": None, "kelly_fraction": 0.0,
           "source": "consensus_rule", "conservative_prob": None, "devig_method": "power",
           "fair_odds": float(1 / probs[s]["prob"]), "strategy": CONSENSUS_PRICE,
           "context_json": json.dumps({"rule": RULE, "books": ref["books"], "consensus_as_of": ref["as_of"],
                                       "consensus_source": ref.get("source"), "spread": round(probs[s]["spread"], 5),
                                       "admiralbet_seen": seen.isoformat(), "admiralbet_source": rows[s]["source"],
                                       "admiralbet_1x2": {k: r["odds"] for k, r in rows.items()}}, sort_keys=True)}
    return {"bet": row, "best": best, "reason": None}


def record(db: Database, events: list[dict], references: dict, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    out = {"new": 0, "checked": 0, "reasons": {}}
    for e in events:
        if e["sport"] != "football" or not e.get("priced", True):
            continue
        out["checked"] += 1
        r = evaluate(db, e, now, references.get(e["id"]))
        if r["bet"] and insert_bet(db, r["bet"], now) is not None:
            out["new"] += 1
        else:
            why = r["reason"] or "already recorded, or too close to the start"
            out["reasons"][why.split(" were read")[0]] = out["reasons"].get(why.split(" were read")[0], 0) + 1
    return out
