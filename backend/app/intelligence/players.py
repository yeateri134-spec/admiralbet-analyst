"""Reports about players: injuries, suspensions, returns and announced line-ups.

Every report has a reliability that depends on WHO said it, not on how certain it sounds:
  confirmed   club, league or national association, or the announced line-up
  probable    a data provider or established news source
  rumour      forum, tipster, social network, anonymous
  unknown     no source given
The user can lower the reliability of a report but never raise it above the level of its source, and many rumours stay a
rumour. The newest report of the highest reliability is shown as the current state; disagreement is shown, not hidden.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

from ..data_collection.archive import dt
from ..data_collection.sports_data.names import normalize
from ..db import Database

LEVELS = ("unknown", "rumour", "probable", "confirmed")
MAX_LEVEL = {"club_official": "confirmed", "league_official": "confirmed", "lineup": "confirmed", "data_provider": "probable",
             "news": "probable", "community": "rumour", "other": "rumour", "none": "unknown"}
SOURCE_LABELS = {"club_official": "Club (official)", "league_official": "League or association (official)",
                 "lineup": "Announced line-up", "data_provider": "Data provider", "news": "News source",
                 "community": "Forum, tipster or social network", "other": "Other", "none": "No source"}
AVAILABILITY = ("out", "doubtful", "available", "starting", "bench")
CAUSES = ("injury", "suspension", "line-up", "return", "other")
POSITIONS = ("goalkeeper", "defender", "midfielder", "attacker")


class PlayerReportError(ValueError):
    pass


def importance(position: str | None, minutes_share: float | None, goals_share: float | None) -> dict:
    """How much the team relies on the player, from measured shares only. A description for the reader, not a correction of
    a probability: the study found no proven effect of absences beyond the market price (hypothesis H6)."""
    if minutes_share is None:
        return {"level": "unknown", "score": None, "why": "no data on minutes played"}
    score = 0.7 * min(1.0, minutes_share) + 0.3 * min(1.0, (goals_share or 0.0) / 0.4)
    if position == "goalkeeper" and minutes_share >= 0.6:
        score = max(score, 0.75)                       # a team has one goalkeeper
    why = [f"{minutes_share:.0%} of the team's minutes"]
    if goals_share is not None:
        why.append(f"{goals_share:.0%} of its goals and assists")
    if position:
        why.append(position)
    return {"level": "high" if score >= 0.6 else "medium" if score >= 0.35 else "low", "score": round(score, 2), "why": ", ".join(why)}


def judge(source_type: str, source: str | None, reliability: str | None) -> tuple[str, str, str]:
    """(kind of source, its name, reliability). Who said it sets the highest level; the user can only lower it."""
    if source_type not in MAX_LEVEL:
        raise PlayerReportError("unknown type of source")
    source = " ".join(str(source or "").split())
    if not source:
        source_type, source = "none", "not stated"
    top = MAX_LEVEL[source_type]
    level = reliability or top
    if level not in LEVELS:
        raise PlayerReportError("unknown reliability")
    if LEVELS.index(level) > LEVELS.index(top):
        raise PlayerReportError(f"a report from this type of source can be at most '{top}'")
    return source_type, source, level


def add_report(db: Database, event_id: int, side: str, player: str, availability: str, cause: str, source_type: str, source: str,
               reliability: str | None = None, position: str | None = None, minutes_share: float | None = None,
               goals_share: float | None = None, source_url: str | None = None, published_at: str | None = None,
               note: str | None = None, now: datetime | None = None) -> int:
    from .sources import IntelError, _http_url
    now = now or datetime.now(timezone.utc)
    ev = db.one("SELECT sport, start_time FROM events WHERE id=?", (event_id,))
    if not ev or ev["sport"] != "football":
        raise PlayerReportError("the football match does not exist")
    player = " ".join(str(player or "").split())
    if side not in ("home", "away") or not 2 <= len(player) <= 100:
        raise PlayerReportError("the team or the name of the player is missing")
    if availability not in AVAILABILITY or cause not in CAUSES:
        raise PlayerReportError("unknown availability or cause")
    if position is not None and position not in POSITIONS:
        raise PlayerReportError("unknown position")
    for v in (minutes_share, goals_share):
        if v is not None and not 0 <= float(v) <= 1:
            raise PlayerReportError("a share must be between 0 and 1")
    source_type, source, level = judge(source_type, source, reliability)
    try:
        url = _http_url(source_url)
        pub = dt(published_at).isoformat() if published_at else None
    except (IntelError, ValueError) as e:
        raise PlayerReportError(str(e)) from None
    if pub and dt(pub) > now + timedelta(minutes=5):
        raise PlayerReportError("the time of publication is in the future")
    row = dict(event_id=event_id, side=side, player=player, availability=availability, cause=cause, reliability=level,
               position=position, minutes_share=minutes_share, goals_share=goals_share, source_type=source_type, source=source,
               source_url=url, published_at=pub, note=(note or "").strip()[:1000] or None)
    h = hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()
    old = db.one("SELECT id FROM player_reports WHERE content_hash=?", (h,))
    return old["id"] if old else db.insert("player_reports", {**row, "collected_at": now.replace(microsecond=0).isoformat(),
                                                              "content_hash": h})


def state(db: Database, event_id: int) -> dict:
    """Current state per team and player, with every report behind it."""
    out = {"home": [], "away": [], "reports": 0, "by_reliability": {k: 0 for k in reversed(LEVELS)}, "lineup": {"home": False, "away": False}}
    groups: dict[tuple, list[dict]] = {}
    for r in db.query("SELECT * FROM player_reports WHERE event_id=? ORDER BY id", (event_id,)):
        groups.setdefault((r["side"], normalize(r["player"])), []).append(r)
        out["reports"] += 1
        out["by_reliability"][r["reliability"]] += 1
        if r["source_type"] == "lineup" and r["availability"] == "starting":
            out["lineup"][r["side"]] = True
    for (side, _), v in groups.items():
        best = max(v, key=lambda r: (LEVELS.index(r["reliability"]), r["published_at"] or r["collected_at"], r["id"]))
        known = next((r for r in reversed(v) if r["minutes_share"] is not None), best)
        plays = lambda a: a in ("available", "starting", "bench")
        out[side].append({"player": best["player"], "availability": best["availability"], "cause": best["cause"],
                          "reliability": best["reliability"], "source": best["source"], "source_url": best["source_url"],
                          "published_at": best["published_at"], "collected_at": best["collected_at"],
                          "importance": importance(known["position"] or best["position"], known["minutes_share"], known["goals_share"]),
                          "conflict": len({plays(r["availability"]) for r in v if r["availability"] != "doubtful"}) > 1,
                          "reports": [{k: r[k] for k in ("availability", "cause", "reliability", "source_type", "source", "source_url",
                                                         "published_at", "collected_at", "note")} for r in v]})
    rank = {"out": 0, "doubtful": 1, "available": 2, "starting": 3, "bench": 4}
    for side in ("home", "away"):
        out[side].sort(key=lambda p: (rank[p["availability"]], -(p["importance"]["score"] or 0), p["player"]))
    return out


def from_provider(db: Database, event_id: int, items: list[dict], sides: dict[str, str], provider: str, fetched_at: str) -> int:
    """Stores a provider's injury list. sides: provider team name -> home/away. The provider's word is 'probable'."""
    n = 0
    for it in items:
        side = sides.get(it["team"])
        if side is None or not it.get("player"):
            continue
        why = (it.get("reason") or "").lower()
        cause = "suspension" if any(w in why for w in ("suspen", "card", "ban")) else "injury" if why else "other"
        before = db.one("SELECT COUNT(*) n FROM player_reports")["n"]
        add_report(db, event_id, side, it["player"], "out" if it["type"] == "Missing Fixture" else "doubtful", cause, "data_provider",
                   provider, note=it.get("reason") or None)
        n += db.one("SELECT COUNT(*) n FROM player_reports")["n"] - before
    return n


def from_lineup(db: Database, event_id: int, teams: dict[str, dict], provider: str) -> int:
    """Stores announced line-ups. teams: side -> {"starting": [...], "bench": [...]} with 11 starters. This is the one report
    of a data provider that counts as confirmed: the clubs announced it."""
    n = 0
    for side, t in teams.items():
        for availability, key in (("starting", "starting"), ("bench", "bench")):
            for p in t[key]:
                add_report(db, event_id, side, p["player"], availability, "line-up", "lineup", f"Line-up via {provider}", position=p["position"])
                n += 1
    return n
