"""Paper strategy `consensus_price`: AdmiralBet's price above the fair price of the other bookmakers.

Why it exists: on 42,067 real matches no model beat the market, but a retail bookmaker's price above the de-vigged
consensus of the others had a consistently positive closing line value. Its yield was NOT significantly above zero
(EV of 2% or more: 1,771 bets, -1.4%, 95% CI -9.4% to +6.5%). It has never been measured on AdmiralBet. So it is
recorded on paper only, to find out. It never qualifies a selection, never enters a ticket, and its results never
count for the validation of the app's recommendations.

The rule was fixed before the first bet (RULE below) and is stored with every bet. Changing it needs a new version
name, so that results of different rules are never pooled.

`predicted_close` (0.5.0) is the same rule with one difference: the consensus is replaced by the expected closing price
(probability_engine/football/closing_model.py), a small correction learned from past closing prices. Tested on 22 leagues
its closing line value is positive and its yield is not proven to be above zero, so it is on paper as well.

Version 2 of both rules (0.5.1) adds a limit on the odds. The test H10 (research/quant/price_rule.py) found that bets of this
kind above odds of 7 won less often than their price promised, in both periods and all variants. The limit was chosen after
that result, so it is a precaution and not a proof. It makes the rule stricter; no bet of version 1 was ever recorded on a
real AdmiralBet price.

Version 3 (0.5.4) changes which prices are compared, not how they are judged. Version 2 took the newest price of every
bookmaker and refused the match when the OLDEST of them was more than 6 hours away from AdmiralBet's. One old price (the
public file of the previous day) therefore refused every match, although enough other bookmakers had been read in the same
minute. Now bookmakers outside the 6 hours do not take part at all. Every limit is the same. The change was made before any
result existed: the only installation with real AdmiralBet prices had recorded no bet."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

from ..data_collection import odds_quality
from ..data_collection.archive import MIN_CONSENSUS_BOOKS, consensus, dt
from ..db import Database
from ..probability_engine.football import closing_model
from .paper import CONSENSUS_PRICE, PREDICTED_CLOSE, insert_bet

CONSENSUS_MIN_EV = 0.02
MAX_ODDS = 5.0          # the app's own default limit for a selection; fixed here so that a changed setting cannot change the rule
RULE = {"version": "consensus-3", "market": "1X2", "min_books": MIN_CONSENSUS_BOOKS, "min_ev": CONSENSUS_MIN_EV,
        "max_ev": 0.15, "max_odds": MAX_ODDS, "max_gap_hours": 6.0, "max_price_age_hours": 6.0, "one_bet_per_match": True, "stake": "1 unit"}
RULE_TEXT = (f"1X2 only. At least {MIN_CONSENSUS_BOOKS} other bookmakers. AdmiralBet odds x consensus probability - 1 "
             f"between {RULE['min_ev']:.0%} and {RULE['max_ev']:.0%} (above that a price error is more likely). Odds up to "
             f"{MAX_ODDS:.2f}. Only bookmakers "
             f"read at most {RULE['max_gap_hours']:g} h before or after AdmiralBet take part, and AdmiralBet's price is at most "
             f"{RULE['max_price_age_hours']:g} h old. One bet per match, 1 unit.")

CLOSE_RULE = {**RULE, "version": "predicted-close-3", "min_quoted_books": closing_model.MIN_BOOKS}
CLOSE_RULE_TEXT = ("The same rule, but the consensus is first moved towards the expected closing price: average price of the "
                   "market, corrected by what the Betfair exchange, bet365, bwin and BetVictor show at the same moment "
                   f"(at least {closing_model.MIN_BOOKS} of them). 1X2 only, one bet per match, 1 unit.")


def market_1x2(db: Database, event_id: int, now: datetime, max_age_h: float) -> dict:
    """Latest complete 1X2 prices per bookmaker (never AdmiralBet), all from the provider with the newest average."""
    rows = db.query("SELECT m.provider, m.bookmaker, m.selection, m.odds, m.last_seen_at seen FROM market_odds m WHERE "
                    "m.event_id=? AND m.market='1X2' AND m.validation_status='valid' AND m.id=(SELECT MAX(i.id) FROM "
                    "market_odds i WHERE i.event_id=m.event_id AND i.provider=m.provider AND i.bookmaker=m.bookmaker AND "
                    "i.market='1X2' AND i.selection=m.selection)", (event_id,))
    by: dict = {}
    for r in rows:
        if now - dt(r["seen"]) <= timedelta(hours=max_age_h):
            by.setdefault(r["provider"], {}).setdefault(r["bookmaker"], {})[r["selection"]] = (r["odds"], dt(r["seen"]))
    best = {}
    for provider, books in by.items():
        full = {b: v for b, v in books.items() if set(v) == {"1", "X", "2"}}
        if "market_average" in full:
            seen = min(t for _, t in full["market_average"].values())
            if not best or seen > best["as_of"]:
                best = {"provider": provider, "as_of": seen, "prices": {b: {s: o for s, (o, _) in v.items()} for b, v in full.items()}}
    return best


def expected_close(db: Database, event_id: int, now: datetime | None = None, max_age_h: float = 24 * 8) -> dict | None:
    """Expected closing probabilities of a stored match, or None when the needed prices are not there."""
    m = market_1x2(db, event_id, now or datetime.now(timezone.utc), max_age_h)
    r = closing_model.predict(m["prices"]) if m else None
    return None if r is None else {**r, "as_of": m["as_of"].isoformat(), "provider": m["provider"]}


def evaluate_close(db: Database, event: dict, now: datetime | None = None, reference: dict | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    e = expected_close(db, event["id"], now)
    if e is None:
        return {"bet": None, "best": None, "reason": "no expected closing price (average and two of the needed books missing)"}
    ref = consensus(db, event["id"], now=now, near=dt(e["as_of"]), max_gap_h=CLOSE_RULE["max_gap_hours"])
    n = min((((ref or {}).get("consensus") or {}).get(("1X2", s, None)) or {"n_books": 0})["n_books"] for s in ("1", "X", "2"))
    moved = {"consensus": {("1X2", s, None): {"prob": e["probs"][s], "n_books": n, "spread": 0.0} for s in e["probs"]},
             "as_of": e["as_of"], "books": e["books_used"], "source": e["provider"]}
    return evaluate(db, event, now, moved, CLOSE_RULE, PREDICTED_CLOSE,
                    {"average_prob": e["average"], "expected_close": e["probs"], "closing_model": e["version"]}, chosen=True)


def _at_the_same_time(db: Database, event_id: int, now: datetime, seen: datetime, given: dict | None, rule: dict) -> dict | None:
    """The other bookmakers around the moment of AdmiralBet's price: from the archive, or the consensus of the analysis when
    that one is newer and inside the same hours (The Odds API). When there are not enough of them, the older consensus is
    returned: it cannot open a bet, it only lets the answer say how far apart the prices were."""
    ref = consensus(db, event_id, now=now, near=seen, max_gap_h=rule["max_gap_hours"])
    if given and abs(dt(given["as_of"]) - seen) <= timedelta(hours=rule["max_gap_hours"]) and \
            (ref is None or dt(given["as_of"]) > dt(ref["as_of"])):
        return given
    return ref or given


def evaluate(db: Database, event: dict, now: datetime | None = None, reference: dict | None = None, rule: dict = RULE,
             strategy: str = CONSENSUS_PRICE, extra: dict | None = None, chosen: bool = False) -> dict:
    """{"bet": row or None, "reason": why not, "best": the closest selection}. Reads only stored prices.
    chosen: `reference` is already the one to compare with (the expected closing price), so it is not replaced."""
    now = now or datetime.now(timezone.utc)
    ref = reference or consensus(db, event["id"], now=now)
    q = odds_quality.assess(db, event, now=now, max_age_h=rule["max_price_age_hours"], reference=ref)
    rows = {p.selection: {"odds": p.odds, "seen": p.seen_at, "source": p.source, "id": p.snapshot_id, "status": p.status, "why": p.reasons}
            for p in q.prices.values() if p.market == "1X2" and p.availability != "withdrawn"}
    if set(rows) != {"1", "X", "2"}:
        return {"bet": None, "best": None, "reason": "no complete AdmiralBet 1X2 price"}
    seen = min(dt(r["seen"]) for r in rows.values())
    if now - seen > timedelta(hours=rule["max_price_age_hours"]):
        return {"bet": None, "best": None, "reason": "AdmiralBet price older than the rule allows"}
    bad = next((r for r in rows.values() if r["status"] not in odds_quality.USABLE), None)
    if bad:
        return {"bet": None, "best": None, "reason": f"AdmiralBet price {bad['status']}: {'; '.join(bad['why'])}"}
    if not q.markets[("1X2", None)].comparable:
        return {"bet": None, "best": None, "reason": "AdmiralBet 1X2 prices were not seen together or contradict each other"}
    if not chosen:
        ref = _at_the_same_time(db, event["id"], now, seen, ref, rule)
    probs = {s: ((ref or {}).get("consensus") or {}).get(("1X2", s, None)) for s in ("1", "X", "2")}
    if not all(probs.values()) or min(p["n_books"] for p in probs.values()) < rule["min_books"]:
        return {"bet": None, "best": None, "reason": f"fewer than {rule['min_books']} other bookmakers"}
    gap = abs((dt(ref["as_of"]) - seen).total_seconds()) / 3600
    ev = {s: rows[s]["odds"] * probs[s]["prob"] - 1 for s in probs}
    short = {k: v for k, v in ev.items() if rows[k]["odds"] <= rule["max_odds"]}
    s = max(short or ev, key=(short or ev).get)
    best = {"selection": s, "odds": rows[s]["odds"], "consensus_prob": probs[s]["prob"], "ev": ev[s],
            "books": probs[s]["n_books"], "gap_hours": round(gap, 2)}
    if not short:
        return {"bet": None, "best": best, "reason": f"all odds above {rule['max_odds']:.2f}"}
    if gap > rule["max_gap_hours"]:
        return {"bet": None, "best": best, "reason": f"the two prices were read {gap:.0f} h apart"}
    if ev[s] < rule["min_ev"]:
        return {"bet": None, "best": best, "reason": "no price above the consensus by the required margin"}
    if ev[s] > rule["max_ev"]:
        return {"bet": None, "best": best, "reason": "difference too large: more likely a price error or missing news"}
    row = {"event_id": event["id"], "sport": event["sport"], "league": event["league"],
           "event_label": f"{event['home']} - {event['away']}", "start_time": event["start_time"], "market": "1X2",
           "selection": s, "line": None, "odds_taken": float(rows[s]["odds"]), "model_version": rule["version"],
           "model_prob": None, "adjusted_prob": float(probs[s]["prob"]), "fair_market_prob": float(probs[s]["prob"]),
           "ev": float(ev[s]), "confidence": None, "data_quality": None, "kelly_fraction": 0.0,
           "source": "consensus_rule", "conservative_prob": None, "devig_method": "power",
           "fair_odds": float(1 / probs[s]["prob"]), "strategy": strategy,
           "context_json": json.dumps({**(extra or {}), "rule": rule, "books": ref["books"], "consensus_as_of": ref["as_of"],
                                       "consensus_source": ref.get("source"), "spread": round(probs[s]["spread"], 5),
                                       "admiralbet_seen": seen.isoformat(), "admiralbet_source": rows[s]["source"],
                                       "admiralbet_status": rows[s]["status"], "snapshot_ids": {k: r["id"] for k, r in rows.items()},
                                       "admiralbet_1x2": {k: r["odds"] for k, r in rows.items()}}, sort_keys=True)}
    return {"bet": row, "best": best, "reason": None}


def record(db: Database, events: list[dict], references: dict, now: datetime | None = None) -> dict:
    """Both rules without a model, each with its own ledger."""
    now = now or datetime.now(timezone.utc)
    out = {**_record(db, events, references, now, evaluate), "predicted_close": _record(db, events, references, now, evaluate_close)}
    out["new"] += out["predicted_close"]["new"]
    return out


def _record(db: Database, events: list[dict], references: dict, now: datetime, rule) -> dict:
    out = {"new": 0, "checked": 0, "reasons": {}}
    for e in events:
        if e["sport"] != "football" or not e.get("priced", True):
            continue
        out["checked"] += 1
        r = rule(db, e, now, references.get(e["id"]))
        if r["bet"] and insert_bet(db, r["bet"], now) is not None:
            out["new"] += 1
        else:
            why = re.sub(r"were read \d+ h apart", "were read too far apart", r["reason"] or "already recorded, or too close to the start")
            out["reasons"][why] = out["reasons"].get(why, 0) + 1
    return out
