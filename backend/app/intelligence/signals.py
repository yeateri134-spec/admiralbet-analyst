"""Information signals of one match: what the statistics, the market, the players, the form, the schedule and the public
communities say, side by side.

The purpose is to show whether a difference between model and market has a checkable reason. It is not a prediction and it
never qualifies a bet: the gates of the value engine do that, and they do not read this module. Community opinions are listed
last and are never counted as support."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from ..data_collection.archive import NOT_A_BOOK, dt
from ..db import Database
from ..learning.consensus_strategy import expected_close
from ..value_detection.devig import fair_probabilities
from . import players, schedule, sources, team_news

SEL = ("1", "X", "2")
NAMES = {"1": "home win", "X": "draw", "2": "away win"}
# display thresholds, chosen for readability and not fitted on results
MIN_DIFFERENCE = 0.04
MIN_MOVE = 0.015
PAST = ("In past matches the closing price moved only 3 to 4% of such a difference towards the model. "
        "Usually the market knows something the model does not.")


def market_moves(db: Database, event_id: int) -> dict | None:
    """Average change of the de-vigged 1X2 probabilities from the first to the latest price of the same bookmakers."""
    first, last = {}, {}
    for r in db.query("SELECT bookmaker, provider, selection, odds, captured_at, last_seen_at FROM market_odds WHERE event_id=? AND "
                      "market='1X2' AND validation_status='valid' ORDER BY id", (event_id,)):
        if r["bookmaker"] in NOT_A_BOOK:
            continue
        k = (r["provider"], r["bookmaker"])
        first.setdefault(k, {}).setdefault(r["selection"], r)
        last.setdefault(k, {})[r["selection"]] = r
    d, times = [], []
    for k in first:
        if set(first[k]) == set(SEL):
            a, b = (fair_probabilities([x[k][s]["odds"] for s in SEL]) for x in (first, last))
            d.append([y - x for x, y in zip(a, b)])
            times += [first[k]["1"]["captured_at"], last[k]["1"]["last_seen_at"]]
    if not d:
        return None
    return {"books": len(d), "since": min(times), "until": max(times), "change": {s: round(sum(x[i] for x in d) / len(d), 4) for i, s in enumerate(SEL)}}


def _part(kind: str, title: str, evidence: str, text: str, leans: str | None = None, data=None) -> dict:
    return {"kind": kind, "title": title, "evidence": evidence, "leans": leans, "leans_label": NAMES.get(leans) if leans else None,
            "text": text, "data": data}


def overview(db: Database, event_id: int, results=None, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    ev = db.one("SELECT * FROM events WHERE id=?", (event_id,))
    if not ev or ev["sport"] != "football":
        raise KeyError(event_id)
    parts, a = [], db.one("SELECT at, payload_json FROM event_analyses WHERE event_id=? ORDER BY id DESC LIMIT 1", (event_id,))
    rows = {r["selection"]: r for r in (json.loads(a["payload_json"])["rows"] if a else [])}
    gap = {s: r["model_minus_consensus"] for s, r in rows.items() if r.get("model_minus_consensus") is not None}
    # 1 statistics against the market
    top = max(gap, key=lambda s: gap[s]) if gap else None
    if top is None:
        have = "the model has no estimate" if rows and all(r["model_prob"] is None for r in rows.values()) else "no complete market consensus"
        parts.append(_part("statistics", "Statistical model", "missing", f"Not comparable: {have if rows else 'the match is not analysed yet'}."))
    else:
        parts.append(_part("statistics", "Statistical model", "measured",
                           f"Model {rows[top]['model_prob']:.1%}, market {rows[top]['consensus_prob']:.1%} for {NAMES[top]} "
                           f"({gap[top] * 100:+.1f} points).", top if gap[top] >= MIN_DIFFERENCE else None, gap))
    # 2 market
    mv, ec = market_moves(db, event_id), expected_close(db, event_id, now)
    if mv is None:
        parts.append(_part("market", "Market movement", "missing", "No prices of other bookmakers are stored."))
    else:
        s = max(SEL, key=lambda x: mv["change"][x])
        big = mv["change"][s] >= MIN_MOVE
        t = (f"{mv['books']} bookmakers moved towards {NAMES[s]} by {mv['change'][s] * 100:.1f} points." if big else
             f"No clear move at {mv['books']} bookmakers.")
        parts.append(_part("market", "Market movement", "measured", t, s if big else None, mv))
    if ec:
        s = max(SEL, key=lambda x: ec["probs"][x] - ec["average"][x])
        parts.append(_part("expected_close", "Expected closing price", "measured",
                           f"Compared with the average price, the closing price is expected {100 * (ec['probs'][s] - ec['average'][s]):+.1f} "
                           f"points on {NAMES[s]}. Small and uncertain: candidate model, profit not proven.", None, ec))
    # 3 players
    st = players.state(db, event_id)
    miss = {sd: [p for p in st[sd] if p["availability"] == "out" and p["reliability"] in ("confirmed", "probable")] for sd in ("home", "away")}
    if not st["reports"]:
        parts.append(_part("players", "Injuries and line-ups", "missing", "No report is stored. That does not mean everybody is fit."))
    else:
        key = {sd: sum(p["importance"]["level"] == "high" for p in v) for sd, v in miss.items()}
        lean = "2" if key["home"] > key["away"] else "1" if key["away"] > key["home"] else None
        rum = sum(p["reliability"] == "rumour" for sd in ("home", "away") for p in st[sd])
        parts.append(_part("players", "Injuries and line-ups", "reported",
                           f"Out: {len(miss['home'])} home ({key['home']} important), {len(miss['away'])} away ({key['away']} important)"
                           + (f"; {rum} only as a rumour" if rum else "") + ". Absences are usually already in the price.", lean,
                           {"home": [p["player"] for p in miss["home"]], "away": [p["player"] for p in miss["away"]]}))
    # 4 and 5 form and schedule
    m = db.one("SELECT league, home, away FROM event_mapping WHERE event_id=?", (event_id,)) or {}
    news = team_news.for_match(db, ev["home"], ev["away"], dt(ev["start_time"]))
    ld = team_news.with_extra_matches(schedule.match_load(results, m.get("league"), m.get("home"), m.get("away"), dt(ev["start_time"])), news)
    if not ld["available"]:
        parts.append(_part("form", "Form", "missing", f"Not available: {ld['reason']}."))
        parts.append(_part("schedule", "Rest and schedule", "missing", f"Not available: {ld['reason']}."))
    else:
        h, w = ld["home"], ld["away"]
        g = lambda x: (f"{x['last5']['points']} points, goals {x['last5']['goals_for']}:{x['last5']['goals_against']}"
                       + (f", shots on target {x['last5']['shots_on_target_for']}:{x['last5']['shots_on_target_against']}"
                          if x["last5"]["shots_on_target_for"] is not None else "")
                       + (f", xG {x['last5']['xg_for']:.1f}:{x['last5']['xg_against']:.1f}" if x["last5"]["xg_for"] is not None else ", no xG"))
        parts.append(_part("form", "Form and xG", "measured",
                           f"Last {h['last5']['matches']} league matches, home team: {g(h)}. Away team: {g(w)}.", None, {"home": h["last5"], "away": w["last5"]}))
        parts.append(_part("schedule", "Rest and schedule", "measured",
                           f"Rest {h['rest_days']} and {w['rest_days']} days; matches in 14 days: {h['matches_14d']} and {w['matches_14d']} "
                           + (f"(with {ld['extra_matches']} reported matches outside the league)." if ld["extra_matches"] else f"({schedule.NOTE})."),
                           None, ld))
    # reports on the teams: shown, they never point to a side
    told = [(ev[sd], r) for sd in ("home", "away") for r in news[sd]]
    if told:
        parts.append(_part("news", "Managers and team news", "reported",
                           "; ".join(f"{t}: {r['label'].lower()}, {r['happened_on']}" + (f", {r['text']}" if r["text"] else "") + f" ({r['reliability']}, {r['source']})"
                                     for t, r in told) + ". In the study a new manager added nothing to the price.", None, news))
    else:
        parts.append(_part("news", "Managers and team news", "missing", "No report is stored. That does not mean that nothing changed."))
    # 6 communities: never support
    cv = sources.community_view(db, event_id)
    if cv:
        ver = sorted({s for c in cv for s in c["verified_sources"]})
        parts.append(_part("community", "Public communities", "opinion",
                           f"{sum(c['tips'] for c in cv)} stored tips, {sum(c['independent'] for c in cv)} independent. "
                           + (f"Sources with proven value: {', '.join(ver)}." if ver else "No source has proven value.")
                           + " Opinions never count as support.", None, cv))
    else:
        parts.append(_part("community", "Public communities", "missing", "No tips are stored for this match."))
    # what the difference looks like
    support = [p["title"] for p in parts if p["kind"] in ("market", "players") and top and p["leans"] == top]
    against = [p["title"] for p in parts if p["kind"] in ("market", "players") and top and p["leans"] and p["leans"] != top]
    if top is None:
        status, text = "INSUFFICIENT DATA", "Model and market cannot be compared."
    elif gap[top] < MIN_DIFFERENCE:
        status, text = "NO DIFFERENCE", "Model and market agree within the display threshold."
    elif support and not against:
        status, text = "WORTH A LOOK", f"The model sees more in {NAMES[top]} than the market, and there is a checkable reason: {', '.join(support)}. {PAST}"
    else:
        status, text = "DIFFERENCE WITHOUT SUPPORT", (f"The model sees more in {NAMES[top]} than the market, "
                                                       + (f"but {' and '.join(x.lower() for x in against)} point the other way. " if against else "without a checkable reason. ") + PAST)
    return {"event_id": event_id, "home": ev["home"], "away": ev["away"], "league": ev["league"], "start_time": ev["start_time"],
            "status": status, "text": text, "selection": top if status in ("WORTH A LOOK", "DIFFERENCE WITHOUT SUPPORT") else None,
            "support": support, "against": against, "parts": parts, "analysed_at": a["at"] if a else None, "players": st,
            "is_recommendation": False}
