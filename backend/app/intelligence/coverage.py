"""What the app knows about the coming matches, one line per kind of football information, in the order of importance set for
the project: line-ups, injuries, xG, managers, schedule, news, communities.

Every number is a count of matches with a stated definition. A kind without a source is shown as such, and next to every kind
stands what the study found: whether that information added anything to the market price."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pandas as pd

from ..data_collection.archive import dt
from ..db import Database
from ..providers import registry
from . import catalogue, sources, team_news

MIN_XG_MATCHES = 5


def live_catalogue(db: Database) -> dict:
    """The examined sources. The state of the three that work with the user's own key is read live, never assumed."""
    c = json.loads(json.dumps(catalogue()))
    live = {p["key"]: p for p in registry.status(db) if p["key"] in registry.CHECKABLE}
    c["statuses"]["KEY ENTERED, NOT CONFIRMED"] = "A key is stored, but no request has succeeded yet"
    for s in c["sources"]:
        p = live.get(s["id"])
        if p and p["configured"] and p["enabled"]:
            s["status"] = "CONNECTED" if (p["usage"] or {}).get("last_success") else "KEY ENTERED, NOT CONFIRMED"
    return c


def studied(*codes: str) -> str:
    """The result of the published experiments A to E for these features, for example 'C1', 'C4'."""
    from ..research import lab
    parts = (lab.published("experiments_ae") or {}).get("parts") or {}
    rows = [r for p in parts.values() for r in p["rows"] if r["feature"].split(" ")[0] in codes]
    if not rows:
        return "Not studied: no historical data."
    ok = sum(all(x and x.get("passes") for x in (r["phases"].get("discovery"), r["phases"].get("confirmation"))) for r in rows)
    return f"{len(rows)} tests against the market price, {ok} passed." + ("" if ok else " No proven value.")


def xg_teams(results: pd.DataFrame | None, now: datetime) -> set:
    """(league, team) with real xG in at least five league matches of the last year."""
    if results is None or results.empty or "hxg" not in results:
        return set()
    d = pd.Timestamp(now.date())
    m = results[results["hxg"].notna() & results["axg"].notna() & (results["date"] < d) & (results["date"] >= d - pd.Timedelta(days=365))]
    n = pd.concat([m[["league", "home"]].set_axis(["league", "team"], axis=1), m[["league", "away"]].set_axis(["league", "team"], axis=1)])
    c = n.value_counts()
    return set(c[c >= MIN_XG_MATCHES].index)


def coverage(db: Database, results: pd.DataFrame | None, now: datetime | None = None, days: int = 7) -> dict:
    now = now or datetime.now(timezone.utc)
    ev = db.query("SELECT e.id, e.home, e.away, e.start_time, m.league ml, m.home mh, m.away ma FROM events e LEFT JOIN event_mapping m "
                  "ON m.event_id=e.id WHERE e.sport='football' AND e.status='scheduled' AND e.duplicate_of IS NULL AND e.start_time>? "
                  "AND e.start_time<? ORDER BY e.start_time", (now.isoformat(), (now + timedelta(days=days)).isoformat()))
    ids = {e["id"] for e in ev}
    lineup, absent = {}, set()
    for r in db.query("SELECT DISTINCT event_id, side, source_type, availability, cause, reliability FROM player_reports"):
        if r["event_id"] not in ids:
            continue
        if r["source_type"] == "lineup" and r["availability"] == "starting":
            lineup.setdefault(r["event_id"], set()).add(r["side"])
        elif r["cause"] in ("injury", "suspension") and r["reliability"] in team_news.CERTAIN:
            absent.add(r["event_id"])
    have, known = xg_teams(results, now), set()
    if results is not None and not results.empty:
        y = results[results["date"] >= pd.Timestamp(now.date()) - pd.Timedelta(days=365)]
        known = set(zip(y["league"], y["home"])) | set(zip(y["league"], y["away"]))
    both = lambda s: sum((e["ml"], e["mh"]) in s and (e["ml"], e["ma"]) in s for e in ev)
    kinds: dict[str, int] = {k: 0 for k in team_news.KINDS}
    if db.one("SELECT 1 FROM team_reports LIMIT 1"):
        for e in ev:
            t = team_news.for_match(db, e["home"], e["away"], dt(e["start_time"]))
            for k in {r["kind"] for v in t.values() for r in v if r["reliability"] in team_news.CERTAIN}:
                kinds[k] += 1
    tipped = {r["event_id"] for r in db.query("SELECT DISTINCT event_id FROM intel_tips")} & ids
    src = sources.list_sources(db)
    api = next(s["status"] for s in live_catalogue(db)["sources"] if s["id"] == "api_football")
    M = "MANUAL ENTRY ONLY"
    row = lambda key, title, state, source, n, what, history: {"key": key, "title": title, "state": state, "source": source,
                                                               "matches": n, "definition": what, "history": history}
    return {"days": days, "matches": len(ev), "rows": [
        row("lineups", "Confirmed line-ups", api, "API-Football", sum(len(v) == 2 for v in lineup.values()),
            "matches with the announced eleven of both teams", studied("C1", "C4", "C5", "C6")),
        row("injuries", "Injuries and suspensions", api, "API-Football, or reports you enter", len(absent),
            "matches with a confirmed or probable injury or suspension", studied("C2", "C3", "C7")),
        row("xg", "xG and advanced statistics", "CONNECTED", "football-data.co.uk: xG since season 2026/27, no other advanced statistics", both(have),
            f"matches where both teams have xG in at least {MIN_XG_MATCHES} league matches of the last year",
            studied("B1", "B4", "B7", "B8") + " These tests used xG estimated from shots; real xG has only one season, too little to judge."),
        row("manager", "Changes of manager", M, "Reports you enter", kinds["manager_change"],
            f"matches with a confirmed or probable change in the last {team_news.SHOWN_DAYS['manager_change'][0]} days", studied("A7")),
        row("schedule", "Schedule and fatigue", "CONNECTED", "football-data.co.uk: league matches. Cups and Europe only if you enter them", both(known),
            "matches where the last league match of both teams is known", studied("D1", "D2", "D3", "D4", "D5", "D7", "D8")),
        row("news", "Reliable news", M, "Reports you enter", kinds["news"], "matches with a confirmed or probable report on a team",
            "Not studied: no historical data."),
        row("communities", "Public betting communities", M, "Tips you enter or import", len(tipped),
            f"matches with a stored tip. Followed sources: {len(src)}, with proven value: {sum(s['status'] == sources.PROVEN for s in src)}",
            "Not studied: no source has a complete record here.")]}
