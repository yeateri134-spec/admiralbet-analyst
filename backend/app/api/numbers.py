"""The numbers of the football dashboard, separated by where the data comes from.

Every number has one kind (REAL, MANUAL, SIMULATED, HISTORICAL, UNVERIFIED, or DECISION for what the app concluded from the
data) and one definition. Rules:

  * test data is counted only under SIMULATED and never adds to another number;
  * a match without a usable AdmiralBet price is never counted as a match with one, whatever else is known about it;
  * None means "not known" (for example no analysis yet). It is never shown as zero."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from ..data_collection import odds_quality as oq
from ..data_collection.archive import complete_market, consensus, latest_market
from ..db import Database
from ..intelligence import sources as tipsters
from ..learning.paper import CONSENSUS_PRICE, MIN_BETS_FOR_CLAIMS, MODEL_VALUE, PREDICTED_CLOSE, STRATEGIES
from ..providers import registry
from ..research import lab

HOURS = 72
KINDS = {
    "REAL": ("Real data", "Collected from a connected source and checked. No test data."),
    "MANUAL": ("Manual data", "Entered or imported by you. The app can find contradictions, but cannot compare it with the original."),
    "SIMULATED": ("Simulated data", "Test data. Never part of a recommendation, a ticket, a paper bet or another number."),
    "HISTORICAL": ("Historical data", "Finished matches and old prices. It describes the past, not today's offer."),
    "UNVERIFIED": ("Unverified data", "Stored, but the source is not confirmed or something contradicts it. Never used for a recommendation."),
    "DECISION": ("What the app decided", "Computed from the usable data above. Most of the time the correct result is zero: NO BET."),
}
COMPLETE_MARKET = ("Markets with a usable AdmiralBet price for every outcome, seen within 30 minutes of each other. Only these have a margin and "
                   "a fair probability.")
SHORT = {MODEL_VALUE: "model", CONSENSUS_PRICE: "market consensus", PREDICTED_CLOSE: "expected closing price"}


def _n(db: Database, sql: str, args: tuple = ()) -> int:
    return db.one(sql, args)["n"] or 0


def still_valid(db: Database, quality: dict[int, oq.EventQuality]) -> tuple[list[dict] | None, list[dict] | None]:
    """The qualified selections and proposed tickets of the last analysis that still hold: the match has not started, the
    AdmiralBet price is still usable and not lower than the one that was analysed. None when no analysis has finished."""
    run = db.one("SELECT id FROM analysis_runs WHERE status='ok' ORDER BY id DESC LIMIT 1")
    if not run:
        return None, None

    def holds(event_id, market, selection, line, odds) -> bool:
        q = quality.get(event_id)
        p = q.prices.get((market, selection, line)) if q else None
        return bool(p and p.usable and p.odds >= odds - 1e-9)
    picks = [r for r in db.query("SELECT event_id, market, selection, line, odds FROM predictions WHERE run_id=? AND qualified=1 AND "
                                 "sport='football'", (run["id"],))
             if holds(r["event_id"], r["market"], r["selection"], r["line"], r["odds"])]
    keys = {(r["event_id"], r["market"], r["selection"], r["line"]) for r in picks}
    tickets = [t for t in db.query("SELECT id, category, legs_json FROM tickets WHERE run_id=? AND status='proposed' AND category<>'research'",
                                   (run["id"],))
               if (legs := json.loads(t["legs_json"])) and
               all((g["event_id"], g["market"], g["selection"], g.get("line")) in keys for g in legs)]
    return picks, tickets


def numbers(db: Database, last_run: dict | None = None, dataset: dict | None = None, hours: int = HOURS,
            now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    lo, hi = now.isoformat(), (now + timedelta(hours=hours)).isoformat()
    ev = db.query("SELECT id, source FROM events WHERE sport='football' AND status='scheduled' AND duplicate_of IS NULL AND start_time > ? "
                  "AND start_time <= ?", (lo, hi))
    sim_events = {e["id"] for e in ev if e["source"] == oq.SIM_SOURCE}
    ids = [e["id"] for e in ev if e["id"] not in sim_events]
    real = set(ids)
    by_hand = sum(e["source"] == "admiralbet_manual" for e in ev)
    full = oq.event_statuses(db, now=now, full=True)                         # later matches too: a proposal may be for one
    quality = {i: q for i, q in full.items() if i in real}
    status = {s: {i for i, q in quality.items() if q.status == s} for s in oq.STATUSES}
    price_n = {s: sum(p.status == s for q in quality.values() for p in q.prices.values()) for s in oq.STATUSES}

    def complete(states) -> int:
        """AdmiralBet markets with every outcome priced, seen together and of one origin."""
        return sum(m.complete and m.comparable and all(p.status in states for k, p in q.prices.items() if (k[0], k[2]) == key)
                   for q in quality.values() for key, m in q.markets.items())
    max_age = float(db.get_settings()["decision.max_odds_age_hours"])
    ref, state, any_ref, fresh_ref = {}, {}, 0, 0
    for i in ids:
        ref[i] = consensus(db, i, now=now)
        state[i] = complete_market(db, i, ref[i])
        any_ref += bool(latest_market(db, i))
        fresh_ref += bool(ref[i] and ref[i]["age_hours"] <= max_age)
    with_ref = sum(bool(c) for c in ref.values())
    both = sum(c["all"] for c in state.values())

    reports = {"own": 0, "feed": 0, "weak": 0}
    for r in db.query("SELECT event_id, reliability, source_type, COUNT(*) n FROM player_reports GROUP BY 1, 2, 3"):
        if r["event_id"] in real:
            weak = r["reliability"] not in ("confirmed", "probable")
            reports["weak" if weak else "feed" if r["source_type"] in ("data_provider", "lineup") else "own"] += r["n"]
    src = tipsters.list_sources(db)
    unverified_src = sum(s["status"] == tipsters.UNVERIFIED for s in src)
    keyed = [p for p in registry.status(db) if p["key"] in registry.CHECKABLE]
    unproven = [p["name"] for p in keyed if not oq.provider_confirmed(db, p["key"])]
    study = lab.published("football_quant") or {}
    ds = dataset or {}
    picks, tickets = still_valid(db, full)
    lr = last_run or {}
    settled = {k: _n(db, "SELECT COUNT(*) n FROM paper_bets WHERE sport='football' AND strategy=? AND status IN ('won','lost')", (k,)) for k in STRATEGIES}
    awaiting = _n(db, "SELECT COUNT(*) n FROM paper_bets WHERE sport='football' AND status='open'")
    out: list[dict] = []

    def add(kind, key, label, value, definition, hint=None, link=None):
        out.append({"kind": kind, "key": key, "label": label, "value": value, "definition": definition, "hint": hint, "link": link})

    add("REAL", "matches", f"Matches, next {hours} h", len(ids),
        "Upcoming football matches in the database. A match stored twice counts once; test matches do not count. It says nothing about AdmiralBet prices.",
        f"{by_hand} entered by you" if by_hand else None, "/matches")
    add("REAL", "admiralbet_verified", "With a verified AdmiralBet price", len(status[oq.VERIFIED]),
        f"Matches with at least one AdmiralBet price read from an API that passed its check with your own key, at most {max_age:g} hours old and without a problem.",
        None if status[oq.VERIFIED] else "no confirmed automatic source", "/providers")
    add("REAL", "complete_verified", "Complete markets, verified AdmiralBet prices", complete({oq.VERIFIED}), COMPLETE_MARKET, None, "/market?tab=intel")
    add("REAL", "reference", "With reference odds", with_ref,
        "Matches where at least 3 other bookmakers price all outcomes of a market. These are never AdmiralBet prices.",
        f"{fresh_ref} at most {max_age:g} h old · any other price: {any_ref}", "/market?tab=books")
    add("REAL", "reference_complete", "Complete reference markets", both,
        "Matches where both 1X2 and over/under 2.5 are completely priced by other bookmakers or by their published average.",
        f"1X2 by single bookmakers: {sum(c['1X2'] == 'books' for c in state.values())}, goals: {sum(c['OU 2.5'] == 'books' for c in state.values())}", "/matches")
    if reports["feed"]:
        add("REAL", "reports_feed", "Injury and line-up reports", reports["feed"],
            "Confirmed or probable reports of a connected data provider for these matches.", None, "/injuries")

    add("MANUAL", "admiralbet_manual", "With an AdmiralBet price you entered", len(status[oq.MANUAL]),
        f"Matches with at least one price you copied from AdmiralBet, seen at most {max_age:g} hours ago and without a problem.",
        None if status[oq.MANUAL] else "none entered", "/market?tab=import")
    add("MANUAL", "complete_manual", "Complete markets, AdmiralBet prices you entered", complete({oq.MANUAL}), COMPLETE_MARKET, None, "/market?tab=intel")
    add("MANUAL", "reports_manual", "Player reports you entered", reports["own"],
        "Confirmed or probable reports about injuries, suspensions and line-ups for these matches, entered with a source.", None, "/injuries")

    sim_prices = _n(db, "SELECT COUNT(*) n FROM odds_snapshots WHERE origin='simulated'")
    sim_market = _n(db, "SELECT COUNT(*) n FROM market_odds WHERE origin='simulated'")
    add("SIMULATED", "simulated_matches", "Test matches", len(sim_events), f"Upcoming matches that exist only because of a test import, next {hours} h.")
    add("SIMULATED", "simulated_prices", "Test prices", sim_prices + sim_market,
        "All stored prices marked as simulated, for AdmiralBet and other bookmakers together. The mark can never be removed.",
        f"AdmiralBet {sim_prices} · other bookmakers {sim_market}")

    fd = ds.get("football") or {}
    add("HISTORICAL", "results", "Finished matches the model learns from", fd.get("rows"),
        "Real results downloaded from football-data.co.uk to this computer.", f"{fd.get('from')} to {fd.get('to')}" if fd.get("rows") else "nothing downloaded yet", "/models")
    add("HISTORICAL", "study_matches", "Finished matches in the study", (study.get("dataset") or {}).get("matches"),
        "Real matches used to test 63 models against the market during development. No model was proven better." if
        (study.get("summary") or {}).get("models_tested") == 63 and not (study.get("summary") or {}).get("market_validated") else
        "Real matches used to test the models against the market during development.", None, "/models")
    add("HISTORICAL", "stale_prices", "AdmiralBet prices that are too old", price_n[oq.STALE],
        f"Prices of these matches that are older than {max_age:g} hours, withdrawn or contradicted by your later check. They are kept as history and not used.",
        f"{len(status[oq.STALE])} match(es) have only old prices", "/market?tab=quality")

    add("UNVERIFIED", "unverified_prices", "AdmiralBet prices not verified", price_n[oq.UNVERIFIED],
        "Prices from a source without a passed check, or prices that contradict the rest of the offer.",
        f"{len(status[oq.UNVERIFIED])} match(es) have only such prices", "/market?tab=quality")
    add("UNVERIFIED", "connectors", "Connectors never proven with a real key", len(unproven),
        "Data services whose connector was tested only with simulated answers. They count as working after a successful check with your own key.",
        ", ".join(unproven) or None, "/providers")
    add("UNVERIFIED", "weak_reports", "Rumours and reports without a clear source", reports["weak"],
        "Player reports for these matches with the level rumour or unknown. Shown, never used in a decision.", None, "/injuries")
    add("UNVERIFIED", "tip_sources", "Tip sources without a proven record", unverified_src,
        "Followed tipsters and communities without a complete record of at least 200 settled tips and 90 days.", f"of {len(src)} followed", "/sources")

    add("DECISION", "analysed", "Selections checked", lr.get("selections_evaluated"),
        "Selections with a stored AdmiralBet price that the last analysis checked. Test prices are left out.",
        None if last_run else "no analysis yet", "/value-bets")
    add("DECISION", "qualified", "Qualified selections, still valid", None if picks is None else len(picks),
        "Selections that passed every check in the last analysis, whose match has not started and whose AdmiralBet price is still usable and not lower.",
        None if picks is None else f"{lr.get('qualified_bets', 0)} at the time of the analysis", "/value-bets")
    add("DECISION", "tickets", "Qualified tickets, still valid", None if tickets is None else len(tickets),
        "Proposed tickets of the last analysis whose every selection is still valid. Research combinations are not tickets and do not count.",
        None if tickets is None else f"{lr.get('tickets', 0)} at the time of the analysis", "/tickets")
    add("DECISION", "paper_settled", "Settled paper bets", sum(settled.values()),
        f"Paper bets with a won or lost result, all strategies together. Each strategy is judged alone and needs at least {MIN_BETS_FOR_CLAIMS}.",
        " · ".join(f"{SHORT[k]}: {n}" for k, n in settled.items()) + f" · open: {awaiting}", "/paper")
    return {"at": lo, "hours": hours, "max_price_age_hours": max_age,
            "groups": [{"kind": k, "title": t, "note": d, "items": [x for x in out if x["kind"] == k]} for k, (t, d) in KINDS.items()],
            # used by the counts of `dashboard.football_counts` (same definitions)
            "counts": {"matches": len(ids), "with_admiralbet": len(status[oq.VERIFIED] | status[oq.MANUAL]), "complete": both,
                       "complete_1x2_books": sum(c["1X2"] == "books" for c in state.values()),
                       "complete_goals_books": sum(c["OU 2.5"] == "books" for c in state.values()),
                       "complete_both": sum(state[i]["all"] for i in status[oq.VERIFIED] | status[oq.MANUAL])}}
