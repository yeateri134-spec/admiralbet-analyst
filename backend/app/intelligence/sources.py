"""Source intelligence: who published which tip, when, at what price, and how it ended.

Tips are entered by the user (form or CSV). The app does not read forums, Telegram, Discord or tipster sites itself, because
their rules do not allow it (see catalogue.json).

Rules that keep the record honest:
  * a tip counts for the quality of a source only if the app stored it BEFORE kick-off
  * the return uses the lower of the claimed price and the highest price other bookmakers showed at that time
  * a repeated tip (same match and selection, similar text, or a source declared as a copy) is linked to the first one and
    is not an independent confirmation
  * without a complete, long enough history the status is UNVERIFIED, whatever the results look like
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from datetime import datetime, timedelta, timezone

import numpy as np

from ..backtesting.metrics import block_bootstrap_ci, block_bootstrap_means
from ..data_collection.archive import consensus, dt, latest_market
from ..data_collection.sports_data.names import canonical_team, normalize
from ..db import Database, utcnow
from ..domain import MARKETS
from ..learning.settlement import outcome_won

TYPES = {"forum": "Betting forum", "tipster_platform": "Tipster platform", "telegram_public": "Public Telegram channel",
         "discord_public": "Public Discord community", "reddit": "Reddit", "analytics_community": "Analytics community",
         "prediction_site": "Prediction site", "news": "News or journalist", "other": "Other public source"}
UNVERIFIED, TRACKED, PROVEN = "UNVERIFIED", "TRACKED", "PROVEN VALUE"
MIN_TIPS, MIN_DAYS, MIN_ODDS_SHARE = 200, 90, 0.8
SIMILAR_TEXT = 0.6            # share of common word pairs from which two texts are the same tip
COPY_WINDOW_H = 72
TIP_MARKETS = ("1X2", "DC", "OU", "BTTS")
CSV_COLUMNS = ("source", "published_at", "home", "away", "market", "selection", "line", "odds", "reason", "text", "url")


class IntelError(ValueError):
    pass


# ------------------------------------------------------------------------------------------------------- sources
def _http_url(url: str | None) -> str | None:
    url = (url or "").strip()
    if not url:
        return None
    if not re.match(r"^https?://[^\s]+$", url) or len(url) > 500:
        raise IntelError("the address must start with http:// or https://")
    return url


def add_source(db: Database, name: str, type: str, url: str | None = None, note: str | None = None,
               copies_of: int | None = None) -> int:
    name = " ".join(str(name or "").split())
    if not 2 <= len(name) <= 120:
        raise IntelError("the name of the source must have 2 to 120 characters")
    if type not in TYPES:
        raise IntelError(f"unknown type of source: {type}")
    if any(normalize(r["name"]) == normalize(name) for r in db.query("SELECT name FROM intel_sources")):
        raise IntelError(f"the source {name} already exists")
    if copies_of is not None and not db.one("SELECT id FROM intel_sources WHERE id=?", (copies_of,)):
        raise IntelError("the original source does not exist")
    return db.insert("intel_sources", dict(name=name, url=_http_url(url), type=type, note=(note or "")[:500] or None,
                                           copies_of=copies_of, created_at=utcnow()))


def update_source(db: Database, source_id: int, *, history_complete: bool | None = None, tracked_from: str | None = None,
                  copies_of: int | None = None, clear_copy: bool = False, note: str | None = None) -> None:
    r = db.one("SELECT * FROM intel_sources WHERE id=?", (source_id,))
    if not r:
        raise IntelError("no such source")
    if history_complete:
        if not tracked_from and not r["tracked_from"]:
            raise IntelError("enter the date from which every tip of this source is recorded")
    if tracked_from:
        dt(tracked_from)
        db.execute("UPDATE intel_sources SET tracked_from=? WHERE id=?", (tracked_from, source_id))
    if history_complete is not None:
        db.execute("UPDATE intel_sources SET history_complete=? WHERE id=?", (int(history_complete), source_id))
    if copies_of is not None:
        seen, cur = {source_id}, copies_of
        while cur is not None:
            if cur in seen:
                raise IntelError("a source cannot be a copy of itself")
            seen.add(cur)
            o = db.one("SELECT copies_of FROM intel_sources WHERE id=?", (cur,))
            if o is None:
                raise IntelError("the original source does not exist")
            cur = o["copies_of"]
        db.execute("UPDATE intel_sources SET copies_of=? WHERE id=?", (copies_of, source_id))
    elif clear_copy:
        db.execute("UPDATE intel_sources SET copies_of=NULL WHERE id=?", (source_id,))
    if note is not None:
        db.execute("UPDATE intel_sources SET note=? WHERE id=?", (note[:500] or None, source_id))


# ---------------------------------------------------------------------------------------------------------- tips
def _pairs(text: str | None) -> set:
    w = normalize(text or "").split()
    return {tuple(w[i:i + 2]) for i in range(len(w) - 1)}


def text_similarity(a: str | None, b: str | None) -> float:
    """Share of common word pairs (Jaccard). Texts with fewer than 5 pairs are too short to compare: 0."""
    x, y = _pairs(a), _pairs(b)
    return 0.0 if min(len(x), len(y)) < 5 else len(x & y) / len(x | y)


def highest_price(db: Database, event_id: int, market: str, selection: str, line, now: datetime,
                  max_age_h: float = 24 * 8) -> float | None:
    v = [r["odds"] for r in latest_market(db, event_id) if r["bookmaker"] not in ("betfair_exchange", "market_average")
         and r["market"] == market and r["selection"] == selection
         and (r["line"] == line or (r["line"] is None and line is None)) and now - dt(r["last_seen_at"]) <= timedelta(hours=max_age_h)]
    return max(v) if v else None


def _original(db: Database, tip: dict) -> int | None:
    """The earliest stored tip this one repeats: same match and selection within 72 hours, and either similar text or a
    source that is declared as a copy of the other one (directly or through a chain)."""
    parent = {r["id"]: r["copies_of"] for r in db.query("SELECT id, copies_of FROM intel_sources")}

    def root(s):
        seen = set()
        while parent.get(s) is not None and s not in seen:
            seen.add(s)
            s = parent[s]
        return s
    for o in db.query("SELECT * FROM intel_tips WHERE event_id=? AND market=? AND selection=? AND IFNULL(line,-999)=IFNULL(?,-999) "
                      "ORDER BY published_at, id", (tip["event_id"], tip["market"], tip["selection"], tip["line"])):
        if abs((dt(o["published_at"]) - dt(tip["published_at"])).total_seconds()) > COPY_WINDOW_H * 3600:
            continue
        if o["source_id"] == tip["source_id"] or root(o["source_id"]) == root(tip["source_id"]) or \
                text_similarity(o["original_text"] or o["reason"], tip["original_text"] or tip["reason"]) >= SIMILAR_TEXT:
            return o["copy_of"] or o["id"]
    return None


def add_tip(db: Database, source_id: int, event_id: int, published_at: str, market: str, selection: str, line=None, odds=None,
            reason: str | None = None, original_text: str | None = None, url: str | None = None,
            now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    ev = db.one("SELECT * FROM events WHERE id=?", (event_id,))
    if not ev or ev["sport"] != "football":
        raise IntelError("the football match does not exist")
    if not db.one("SELECT id FROM intel_sources WHERE id=?", (source_id,)):
        raise IntelError("no such source")
    market, selection = str(market).upper(), str(selection).upper()
    if market not in TIP_MARKETS or selection not in MARKETS[market]["selections"]:
        raise IntelError(f"unknown market or selection: {market} {selection}")
    if market == "OU":
        if line is None:
            raise IntelError("a tip on the number of goals needs a line, for example 2.5")
        line = float(line)
    else:
        line = None
    if odds is not None and not 1.0 < float(odds) <= 1000:
        raise IntelError("decimal odds must be above 1")
    try:
        pub = dt(published_at)
    except ValueError:
        raise IntelError("the time of publication is not valid") from None
    if pub > now + timedelta(minutes=5):
        raise IntelError("the time of publication is in the future")
    if pub >= dt(ev["start_time"]):
        raise IntelError("published after kick-off: this is not a tip")
    row = dict(source_id=source_id, event_id=event_id, published_at=pub.isoformat(), market=market, selection=selection, line=line,
               odds=None if odds is None else float(odds), reason=(reason or "").strip()[:2000] or None,
               original_text=(original_text or "").strip()[:5000] or None, url=_http_url(url))
    h = hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()
    if db.one("SELECT id FROM intel_tips WHERE content_hash=?", (h,)):
        raise IntelError("this tip is already stored")
    ref = highest_price(db, event_id, market, selection, line, now) if now < dt(ev["start_time"]) else None
    return db.insert("intel_tips", {**row, "collected_at": now.replace(microsecond=0).isoformat(), "reference_odds": ref,
                                    "copy_of": _original(db, row), "content_hash": h})


def find_event(db: Database, home: str, away: str, published_at: str) -> int | None:
    """The first football match of these two teams that starts within 14 days after the publication."""
    t, (h, a) = dt(published_at), (canonical_team(home), canonical_team(away))
    m = [e["id"] for e in db.query("SELECT * FROM events WHERE sport='football' AND start_time BETWEEN ? AND ? ORDER BY start_time",
                                   (t.isoformat(), (t + timedelta(days=14)).isoformat()))
         if canonical_team(e["home"]) == h and canonical_team(e["away"]) == a]
    return m[0] if m else None


def import_csv(db: Database, text: str, now: datetime | None = None) -> dict:
    """Every line is checked on its own; refused lines are returned with the reason. Unknown sources are not created."""
    rd = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), delimiter=";" if text[:300].count(";") > text[:300].count(",") else ",")
    missing = [c for c in ("source", "published_at", "home", "away", "market", "selection") if c not in (rd.fieldnames or [])]
    if missing:
        raise IntelError("missing columns: " + ", ".join(missing))
    ids = {normalize(r["name"]): r["id"] for r in db.query("SELECT id, name FROM intel_sources")}
    out = {"stored": 0, "refused": []}
    for i, r in enumerate(rd, start=2):
        if i > 5001:
            out["refused"].append({"line": i, "reason": "at most 5000 lines at once"})
            break
        try:
            g = lambda k: (r.get(k) or "").strip() or None
            sid = ids.get(normalize(g("source") or ""))
            if sid is None:
                raise IntelError(f"unknown source {g('source')}: add it first")
            ev = find_event(db, g("home") or "", g("away") or "", g("published_at") or "")
            if ev is None:
                raise IntelError("the match is not in the app")
            num = lambda k: float(g(k).replace(",", ".")) if g(k) else None
            add_tip(db, sid, ev, g("published_at"), g("market") or "", g("selection") or "", num("line"), num("odds"), g("reason"),
                    g("text"), g("url"), now)
            out["stored"] += 1
        except (IntelError, ValueError, KeyError) as e:
            out["refused"].append({"line": i, "reason": str(e)})
    return out


# ---------------------------------------------------------------------------------------------------- settlement
def closing_consensus(db: Database, event_id: int, market: str, selection: str, line, start: datetime, gap_h: float = 24.0):
    """De-vigged consensus of the other bookmakers from prices seen in the last 24 hours before the start."""
    ref = consensus(db, event_id, max_age_h=gap_h, now=start)
    p = lambda s: ((ref or {}).get("consensus") or {}).get(("1X2", s, None), {}).get("prob")
    if market == "DC":
        v = [p(s) for s in selection]
        return None if any(x is None for x in v) else sum(v)
    return ((ref or {}).get("consensus") or {}).get((market, selection, line), {}).get("prob")


def settle_tips(db: Database) -> int:
    n = 0
    for t in db.query("SELECT t.*, e.start_time, e.home_score, e.away_score FROM intel_tips t JOIN events e ON e.id=t.event_id "
                      "LEFT JOIN intel_tip_results r ON r.tip_id=t.id WHERE r.tip_id IS NULL AND e.status='finished' "
                      "AND e.home_score IS NOT NULL AND e.away_score IS NOT NULL"):
        won = outcome_won(t["market"], t["selection"], t["line"], t["home_score"], t["away_score"])
        used = None
        if t["odds"] and t["reference_odds"]:
            used = min(t["odds"], t["reference_odds"])
        close = closing_consensus(db, t["event_id"], t["market"], t["selection"], t["line"], dt(t["start_time"]))
        n += db.execute("INSERT OR IGNORE INTO intel_tip_results(tip_id, settled_at, result, odds_used, pnl, closing_prob, clv) "
                        "VALUES (?,?,?,?,?,?,?)",
                        (t["id"], utcnow(), "push" if won is None else "won" if won else "lost", used,
                         None if used is None else 0.0 if won is None else used - 1 if won else -1.0, close,
                         None if used is None or close is None else used * close - 1)).rowcount
    return n


# ------------------------------------------------------------------------------------------------------- quality
def _summary(rows: list[dict]) -> dict:
    done = [r for r in rows if r["result"]]
    priced = [r for r in done if r["pnl"] is not None]
    clv = [r["clv"] for r in done if r["clv"] is not None]
    wk = [dt(r["start_time"]).strftime("%G-%V") for r in priced]
    out = {"tips": len(rows), "settled": len(done), "won": sum(r["result"] == "won" for r in done),
           "lost": sum(r["result"] == "lost" for r in done), "with_checked_odds": len(priced),
           "roi": float(np.mean([r["pnl"] for r in priced])) if priced else None, "roi_ci95": None,
           "clv": float(np.mean(clv)) if clv else None, "clv_n": len(clv)}
    if len(priced) >= 30:
        lo, hi = block_bootstrap_ci(np.array([r["pnl"] for r in priced]), np.array(wk))
        out["roi_ci95"] = [float(lo), float(hi)]
    return out


def quality(db: Database, source_id: int) -> dict:
    s = db.one("SELECT * FROM intel_sources WHERE id=?", (source_id,))
    if not s:
        raise IntelError("no such source")
    rows = db.query("SELECT t.*, e.start_time, e.league, r.result, r.pnl, r.clv FROM intel_tips t JOIN events e ON e.id=t.event_id "
                    "LEFT JOIN intel_tip_results r ON r.tip_id=t.id WHERE t.source_id=? ORDER BY t.published_at", (source_id,))
    in_time = [r for r in rows if dt(r["collected_at"]) < dt(r["start_time"])]
    own = [r for r in in_time if r["copy_of"] is None]
    q = _summary(in_time)
    days = (dt(in_time[-1]["published_at"]) - dt(in_time[0]["published_at"])).days if in_time else 0
    need = []
    if not s["history_complete"]:
        need.append("nobody has confirmed that every tip of this source is recorded")
    if q["settled"] < MIN_TIPS:
        need.append(f"{q['settled']} of {MIN_TIPS} settled tips stored before kick-off")
    if days < MIN_DAYS:
        need.append(f"{days} of {MIN_DAYS} days observed")
    if q["settled"] and q["with_checked_odds"] < MIN_ODDS_SHARE * q["settled"]:
        need.append("too few tips with a price that could be checked")
    status = UNVERIFIED
    if not need:
        # the more sources are watched, the easier one of them looks good by chance: Bonferroni over all sources
        k = max(1, db.one("SELECT COUNT(*) n FROM intel_sources")["n"])
        priced = [r for r in in_time if r["pnl"] is not None]
        m = block_bootstrap_means(np.array([r["pnl"] for r in priced]), np.array([dt(r["start_time"]).strftime("%G-%V") for r in priced]))
        ok = float(np.percentile(m, 100 * 0.025 / k)) > 0 and q["clv"] is not None and q["clv"] > 0
        status = PROVEN if ok else TRACKED
    by = lambda f: {k: _summary([r for r in in_time if f(r) == k]) for k in sorted({f(r) for r in in_time}, key=str)}
    return {"id": s["id"], "name": s["name"], "url": s["url"], "type": s["type"], "type_label": TYPES.get(s["type"], s["type"]),
            "note": s["note"], "copies_of": s["copies_of"], "history_complete": bool(s["history_complete"]),
            "tracked_from": s["tracked_from"], "status": status, "missing_for_verification": need, **q,
            "entered_after_kickoff": len(rows) - len(in_time), "copied_tips": len(in_time) - len(own),
            "period": [in_time[0]["published_at"], in_time[-1]["published_at"]] if in_time else None, "days": days,
            "by_market": by(lambda r: r["market"]), "by_league": by(lambda r: r["league"] or "unknown league")}


def list_sources(db: Database) -> list[dict]:
    return [quality(db, r["id"]) for r in db.query("SELECT id FROM intel_sources ORDER BY name")]


def tips(db: Database, event_id: int | None = None, limit: int = 200) -> list[dict]:
    w, a = ("WHERE t.event_id=?", (event_id,)) if event_id is not None else ("", ())
    return db.query("SELECT t.*, s.name AS source, s.type AS source_type, e.home, e.away, e.start_time, r.result, r.pnl, r.clv, "
                    "r.odds_used FROM intel_tips t JOIN intel_sources s ON s.id=t.source_id JOIN events e ON e.id=t.event_id "
                    f"LEFT JOIN intel_tip_results r ON r.tip_id=t.id {w} ORDER BY t.id DESC LIMIT ?", (*a, limit))


def community_view(db: Database, event_id: int) -> list[dict]:
    """Per selection: how many tips there are and how many of them are independent of each other."""
    status = {s["id"]: s["status"] for s in list_sources(db)}
    by: dict[tuple, list[dict]] = {}
    for t in tips(db, event_id, 1000):
        by.setdefault((t["market"], t["selection"], t["line"]), []).append(t)
    return [{"market": k[0], "selection": k[1], "line": k[2], "tips": len(v),
             "independent": len({t["copy_of"] or t["id"] for t in v}), "sources": sorted({t["source"] for t in v}),
             "verified_sources": sorted({t["source"] for t in v if status.get(t["source_id"]) == PROVEN})} for k, v in by.items()]
