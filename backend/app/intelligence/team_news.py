"""Reports about a team: a change of manager, a match outside the league, other news.

The same rule as for players: who said it sets how certain a report can be, and a rumour stays a rumour. No free source with
clear terms delivers these reports for current matches, so the user enters them. They are shown next to a match and never
change a probability: in the study neither a new manager nor rest nor European matches added anything to the market price."""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone

from ..data_collection.archive import dt
from ..data_collection.sports_data.names import canonical_team
from ..db import Database
from .players import LEVELS, PlayerReportError, judge

KINDS = {"manager_change": "New manager", "extra_match": "Match outside the league", "news": "Other news"}
SHOWN_DAYS = {"manager_change": (60, 0), "extra_match": (14, 7), "news": (14, 0)}      # days before and after the match day
CERTAIN = ("confirmed", "probable")


def add_report(db: Database, event_id: int, side: str, kind: str, happened_on: str, source_type: str, source: str,
               text: str | None = None, reliability: str | None = None, source_url: str | None = None,
               published_at: str | None = None, now: datetime | None = None) -> int:
    from .sources import IntelError, _http_url
    now = now or datetime.now(timezone.utc)
    ev = db.one("SELECT sport, home, away FROM events WHERE id=?", (event_id,))
    if not ev or ev["sport"] != "football" or side not in ("home", "away"):
        raise PlayerReportError("the football match or the team does not exist")
    if kind not in KINDS:
        raise PlayerReportError("unknown kind of report")
    try:
        day = date.fromisoformat(str(happened_on)[:10])
    except ValueError:
        raise PlayerReportError("the date is not valid") from None
    ahead = SHOWN_DAYS[kind][1] + 14 if kind == "extra_match" else 0        # a planned match may lie in the future, an event may not
    if day > now.date() + timedelta(days=ahead):
        raise PlayerReportError("the date is too far in the future")
    text = (text or "").strip()[:1000] or None
    if kind == "news" and not text:
        raise PlayerReportError("write what the news says")
    source_type, source, level = judge(source_type, source, reliability)
    try:
        url, pub = _http_url(source_url), dt(published_at).isoformat() if published_at else None
    except (IntelError, ValueError) as e:
        raise PlayerReportError(str(e)) from None
    if pub and dt(pub) > now + timedelta(minutes=5):
        raise PlayerReportError("the time of publication is in the future")
    row = dict(team=ev[side], team_key=canonical_team(ev[side]), kind=kind, happened_on=day.isoformat(), text=text, reliability=level,
               source_type=source_type, source=source, source_url=url, published_at=pub)
    h = hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()
    old = db.one("SELECT id FROM team_reports WHERE content_hash=?", (h,))
    return old["id"] if old else db.insert("team_reports", {**row, "collected_at": now.replace(microsecond=0).isoformat(), "content_hash": h})


def for_match(db: Database, home: str, away: str, start: datetime) -> dict:
    """Reports on both teams that were stored before kick-off and are recent enough for this match, the most certain first."""
    out = {}
    for side, team in (("home", home), ("away", away)):
        v = []
        for r in db.query("SELECT * FROM team_reports WHERE team_key=? AND collected_at < ?", (canonical_team(team), start.isoformat())):
            before, after = SHOWN_DAYS[r["kind"]]
            gap = (start.date() - date.fromisoformat(r["happened_on"])).days
            if -after <= gap <= before:
                v.append({**{k: r[k] for k in ("kind", "happened_on", "text", "reliability", "source_type", "source", "source_url",
                                               "published_at", "collected_at")}, "label": KINDS[r["kind"]], "days_before": gap})
        out[side] = sorted(v, key=lambda r: (-LEVELS.index(r["reliability"]), abs(r["days_before"])))
    return out


def with_extra_matches(load: dict, reports: dict) -> dict:
    """Rest and match load of schedule.match_load with the reported matches outside the league. Rumours are left out."""
    if not load["available"]:
        return load
    out = {**load, "extra_matches": 0}
    for side in ("home", "away"):
        t = dict(load[side])
        played = {r["days_before"] for r in reports[side] if r["kind"] == "extra_match" and r["reliability"] in CERTAIN and r["days_before"] > 0}
        played -= {t["rest_days"]}                                    # the league match itself, reported once more
        for k in (7, 14, 30):
            t[f"matches_{k}d"] += sum(d <= k for d in played)
        t["rest_days"] = min([t["rest_days"], *played])
        out["extra_matches"] += len(played)
        out[side] = t
    out["rest_difference"] = out["home"]["rest_days"] - out["away"]["rest_days"]
    return out
