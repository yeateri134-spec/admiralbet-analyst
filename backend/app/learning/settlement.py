"""Settling predictions and tickets from real results.

Results come from the same statistical sources the models use (football-data,
tennis-data) via the stored event -> dataset mapping. Nothing is settled
without a matching real result; unmatched predictions stay open and are shown
as 'awaiting result'.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone

import pandas as pd

from ..db import Database, utcnow
from .closing import DEFAULT_MAX_GAP_MINUTES, closing_line


def outcome_won(market: str, selection: str, line: float | None, hg: float, ag: float) -> bool | None:
    if market == "1X2":
        return {"1": hg > ag, "X": hg == ag, "2": hg < ag}[selection]
    if market == "DC":
        return {"1X": hg >= ag, "X2": hg <= ag, "12": hg != ag}[selection]
    if market in ("OU", "TOTAL"):
        t = hg + ag
        if t == line:
            return None   # push (only possible for whole lines)
        return t > line if selection == "O" else t < line
    if market == "BTTS":
        both = hg > 0 and ag > 0
        return both if selection == "Y" else not both
    if market == "ML":
        return hg > ag if selection == "1" else ag > hg
    if market == "SPREAD":
        diff = hg + line - ag
        if diff == 0:
            return None
        return diff > 0 if selection == "1" else diff < 0
    return None


def find_football_result(results: pd.DataFrame, league: str, home: str, away: str, start: datetime):
    if results is None or results.empty:
        return None
    d = pd.Timestamp(start.date())
    m = results[(results["league"] == league) & (results["home"] == home) & (results["away"] == away)
                & (results["date"] >= d - pd.Timedelta(days=1)) & (results["date"] <= d + pd.Timedelta(days=1))]
    m = m.dropna(subset=["hg", "ag"])
    if len(m) != 1:
        return None
    r = m.iloc[0]
    return float(r["hg"]), float(r["ag"])


def find_tennis_result(results: pd.DataFrame, p1: str, p2: str, start: datetime):
    """Returns (1,0) if p1 won, (0,1) if p2 won."""
    if results is None or results.empty:
        return None
    d = pd.Timestamp(start.date())
    w = results[(results["date"] >= d - pd.Timedelta(days=3)) & (results["date"] <= d + pd.Timedelta(days=3))]
    a = w[(w["winner"] == p1) & (w["loser"] == p2)]
    b = w[(w["winner"] == p2) & (w["loser"] == p1)]
    if len(a) + len(b) != 1:
        return None
    return (1.0, 0.0) if len(a) else (0.0, 1.0)


def closing_odds(db: Database, event_id: int, market: str, selection: str, line, start_time: str,
                 max_gap_minutes: float = DEFAULT_MAX_GAP_MINUTES) -> float | None:
    """Closing AdmiralBet odds, or None when the last price before the start is older than the allowed gap
    (see learning.closing)."""
    cl = closing_line(db, event_id, market, selection, line, start_time, max_gap_minutes)
    return cl["odds"] if cl["valid"] else None


AWAITING_DAYS = 30          # an event without a result is listed this long


def why_no_result(db: Database, event: dict, now: datetime | None = None) -> str:
    """Why a finished event has no verified result yet. The app never fills in a result itself."""
    now = now or datetime.now(timezone.utc)
    m = db.one("SELECT league FROM event_mapping WHERE event_id=?", (event["id"],))
    if event["sport"] not in ("football", "tennis"):
        return "no result source for this sport is connected"
    if m is None:
        return "the teams or the competition could not be matched to the result files"
    if event["sport"] == "football" and m["league"] not in db.get_settings()["sources.football_leagues"]:
        return "this league is not among the downloaded leagues (Settings, Data & Models)"
    start = datetime.fromisoformat(event["start_time"].replace("Z", "+00:00"))
    start = start if start.tzinfo else start.replace(tzinfo=timezone.utc)
    if now - start < timedelta(days=4):
        return "the result file is usually updated within a few days"
    return "not in the result file: postponed, abandoned or listed on another date"


def settle(db: Database, football: pd.DataFrame | None, tennis: pd.DataFrame | None, log=print) -> dict:
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    events = db.query("SELECT e.*, m.league AS d_league, m.home AS d_home, m.away AS d_away FROM events e "
                      "JOIN event_mapping m ON m.event_id=e.id WHERE e.status='scheduled' AND e.start_time < ?",
                      (cutoff,))
    settled_events = settled_preds = 0
    gap = float(db.get_settings().get("settlement.max_closing_gap_minutes", DEFAULT_MAX_GAP_MINUTES))
    for e in events:
        start = datetime.fromisoformat(e["start_time"])
        if e["sport"] == "football":
            res = find_football_result(football, e["d_league"], e["d_home"], e["d_away"], start)
        elif e["sport"] == "tennis":
            res = find_tennis_result(tennis, e["d_home"], e["d_away"], start)
        else:
            res = None
        if res is None:
            continue
        hg, ag = res
        # One transaction per event, and every write is conditional on nothing being settled yet: two settlement
        # runs at the same time (or a retry after a crash) cannot settle anything twice (audit phase 5).
        with db.tx() as c:
            if c.execute("UPDATE events SET status='finished', home_score=?, away_score=? WHERE id=? AND "
                         "status='scheduled'", (hg, ag, e["id"])).rowcount != 1:
                continue
            settled_events += 1
            for p in [dict(r) for r in c.execute("SELECT * FROM predictions WHERE event_id=? AND result IS NULL",
                                                 (e["id"],)).fetchall()]:
                won = outcome_won(p["market"], p["selection"], p["line"], hg, ag)
                co = closing_odds(db, e["id"], p["market"], p["selection"], p["line"], e["start_time"], gap)
                settled_preds += c.execute(
                    "UPDATE predictions SET result=?, won=?, closing_odds=?, settled_at=? WHERE id=? AND result IS NULL",
                    ("push" if won is None else ("won" if won else "lost"), None if won is None else int(won),
                     co, utcnow(), p["id"])).rowcount
    # tickets
    settled_tickets = 0
    for t in db.query("SELECT * FROM tickets WHERE status IN ('proposed','accepted_by_user','research') AND result IS NULL"):
        legs = json.loads(t["legs_json"])
        outcomes = []
        for leg in legs:
            r = db.one("SELECT result FROM predictions WHERE event_id=? AND market=? AND selection=? AND "
                       "IFNULL(line,-999)=IFNULL(?,-999) AND result IS NOT NULL ORDER BY id DESC LIMIT 1",
                       (leg["event_id"], leg["market"], leg["selection"], leg["line"]))
            outcomes.append(r["result"] if r else None)
        if "lost" in outcomes:
            result, payout = "lost", None
        elif all(o in ("won", "push") for o in outcomes):
            # a push leg is void: it pays at odds 1, so the ticket pays the product of the winning legs (L3).
            # A leg stored without its odds (tickets from older versions) leaves the reduced payout unknown (NULL).
            result = "won" if "won" in outcomes else "void"
            if result == "void":
                payout = 1.0
            elif "push" not in outcomes:
                payout = float(t["total_odds"])
            elif all(leg.get("odds") for leg in legs):
                payout = math.prod(float(leg["odds"]) for leg, o in zip(legs, outcomes) if o == "won")
            else:
                payout = None
        else:
            continue
        settled_tickets += db.execute("UPDATE tickets SET result=?, payout_odds=?, settled_at=? WHERE id=? AND "
                                      "result IS NULL", (result, payout, utcnow(), t["id"])).rowcount
    from .paper import settle_paper
    settled_paper = settle_paper(db)
    from ..intelligence.sources import settle_tips
    settled_tips = settle_tips(db)
    log(f"settled {settled_events} events, {settled_preds} predictions, {settled_tickets} tickets, "
        f"{settled_paper} paper bets")
    return {"events": settled_events, "predictions": settled_preds, "tickets": settled_tickets,
            "paper_bets": settled_paper, "tips": settled_tips}
