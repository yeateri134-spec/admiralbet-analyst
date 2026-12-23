"""Source intelligence: who published which tip, when, at what price, and how it ended.

Tips are entered by the user (form or CSV). The app does not read forums, Telegram, Discord or tipster sites itself, because
their rules do not allow it (see catalogue.json).

Rules that keep the record honest:
  * a tip counts for the quality of a source only if the app stored it BEFORE kick-off, so a picture of a winning ticket
    can never improve a record; an address that shows only a picture or leads to a private group is refused
  * the return uses the lower of the claimed price and the highest price other bookmakers showed at that time
  * one match and selection counts once per source, however often it is repeated. A tip that another source published
    earlier (similar text, or a source declared as a copy) is not an independent confirmation and earns the copier nothing.
    What counts is the time of publication, not the order in which the tips were entered
  * without a complete, long enough history the status is UNVERIFIED, whatever the results look like
  * the number of followers is not stored and plays no part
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
MAX_LATE_SHARE = 0.05         # more tips entered after kick-off than this: the record before kick-off is not complete
MIN_COMPLETE = 0.98           # stored tips against the number the source itself shows
MAX_DELAY_H = 24              # a tip stored later than this after its publication counts as slow (information only)
SIMILAR_TEXT = 0.6            # share of common word pairs from which two texts are the same tip
COPY_WINDOW_H = 72
TIP_MARKETS = ("1X2", "DC", "OU", "BTTS")
CSV_COLUMNS = ("source", "published_at", "home", "away", "market", "selection", "line", "odds", "reason", "text", "url")


class IntelError(ValueError):
    pass


# ------------------------------------------------------------------------------------------------------- sources
_PRIVATE = re.compile(r"^https?://(www\.)?((t|telegram)\.me/(\+|joinchat/|c/)|discord(app)?\.com/channels/|chat\.whatsapp\.com/|"
                      r"wa\.me/|(m\.)?facebook\.com/messages|messenger\.com/|instagram\.com/direct/|mail\.google\.com/)", re.I)
_PICTURE = re.compile(r"^https?://([^/?#]*\.)?(imgur\.com|i\.redd\.it|prnt\.sc|gyazo\.com|ibb\.co)(/|$)|\.(png|jpe?g|gif|webp|bmp|heic)([?#]|$)", re.I)


def _http_url(url: str | None) -> str | None:
    url = (url or "").strip()
    if not url:
        return None
    if not re.match(r"^https?://[^\s]+$", url) or len(url) > 500:
        raise IntelError("the address must start with http:// or https://")
    if _PRIVATE.match(url):
        raise IntelError("this address leads to a private group or message: only public sources may be entered")
    if _PICTURE.search(url):
        raise IntelError("a picture proves nothing: enter the address of the public post")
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


def _links(rows: list[dict], parent: dict[int, int | None]) -> dict[int, dict]:
    """Which stored tips are the same tip. rows: tips on ONE match, market, selection and line.

    Two tips are the same when they come from the same source (at any distance in time) or were published within 72 hours of
    each other and either have similar texts or come from sources of which one is declared as a copy. Of every group one tip
    is the original: the one published first, tips of a declared copy only if there is no other. Returns for every tip
    {"original": id, "kind": None | "repeat" | "copy"}; "repeat" = this source had already published it."""
    def root(s):
        seen = set()
        while parent.get(s) is not None and s not in seen:
            seen.add(s)
            s = parent[s]
        return s

    at = {r["id"]: dt(r["published_at"]) for r in rows}
    head = {r["id"]: r["id"] for r in rows}

    def find(i):
        while head[i] != i:
            i = head[i]
        return i
    for i, a in enumerate(rows):
        for b in rows[:i]:
            if a["source_id"] == b["source_id"] or (
                    abs((at[a["id"]] - at[b["id"]]).total_seconds()) <= COPY_WINDOW_H * 3600
                    and (root(a["source_id"]) == root(b["source_id"])
                         or text_similarity(a["original_text"] or a["reason"], b["original_text"] or b["reason"]) >= SIMILAR_TEXT)):
                head[find(a["id"])] = find(b["id"])
    groups: dict[int, list[dict]] = {}
    for r in rows:
        groups.setdefault(find(r["id"]), []).append(r)
    out = {}
    for g in groups.values():
        first = min(g, key=lambda r: (parent.get(r["source_id"]) is not None, at[r["id"]], r["id"]))
        for r in g:
            again = any(o["source_id"] == r["source_id"] and (at[o["id"]], o["id"]) < (at[r["id"]], r["id"]) for o in g)
            out[r["id"]] = {"original": first["id"], "original_source": first["source_id"],
                            "kind": None if r is first else "repeat" if again or r["source_id"] == first["source_id"] else "copy"}
    return out


def links(db: Database, event_id: int | None = None, extra: dict | None = None) -> dict[int, dict]:
    """The same for all stored tips, or those of one match. Computed from the publication times on every reading, because the
    original can be entered later than its copy. extra: a tip that is not stored yet, with id 0."""
    parent = {r["id"]: r["copies_of"] for r in db.query("SELECT id, copies_of FROM intel_sources")}
    w, a = ("WHERE event_id=?", (event_id,)) if event_id is not None else ("", ())
    groups: dict[tuple, list[dict]] = {}
    for r in [*db.query(f"SELECT id, source_id, event_id, published_at, market, selection, line, original_text, reason FROM intel_tips {w}", a),
              *([extra] if extra else [])]:
        groups.setdefault((r["event_id"], r["market"], r["selection"], r["line"]), []).append(r)
    return {k: v for g in groups.values() for k, v in _links(g, parent).items()}


def highest_price(db: Database, event_id: int, market: str, selection: str, line, now: datetime,
                  max_age_h: float = 24 * 8) -> float | None:
    v = [r["odds"] for r in latest_market(db, event_id) if r["bookmaker"] not in ("betfair_exchange", "market_average")
         and r["market"] == market and r["selection"] == selection
         and (r["line"] == line or (r["line"] is None and line is None)) and now - dt(r["last_seen_at"]) <= timedelta(hours=max_age_h)]
    return max(v) if v else None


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
    known = links(db, event_id, {**row, "id": 0})[0]       # what is known now; every later reading computes it again
    return db.insert("intel_tips", {**row, "collected_at": now.replace(microsecond=0).isoformat(), "reference_odds": ref,
                                    "copy_of": known["original"] or None, "content_hash": h})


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


def add_count(db: Database, source_id: int, published_total: int, counted_at: str | None = None, now: datetime | None = None) -> int:
    """Stores how many football tips the source itself says it has published. Two such numbers show whether every tip between
    them was recorded here; one's own confirmation cannot show that."""
    now = now or datetime.now(timezone.utc)
    if not db.one("SELECT id FROM intel_sources WHERE id=?", (source_id,)):
        raise IntelError("no such source")
    try:
        at, n = (dt(counted_at) if counted_at else now), int(published_total)
    except (TypeError, ValueError):
        raise IntelError("a number of tips and a valid time are needed") from None
    if n < 0 or at > now + timedelta(minutes=5):
        raise IntelError("the number must not be negative and the time must not be in the future")
    return db.insert("intel_source_counts", dict(source_id=source_id, counted_at=at.isoformat(), published_total=n, collected_at=utcnow()))


def completeness(db: Database, source_id: int, rows: list[dict]) -> dict:
    """Stored tips against the source's own counter. checked=False when there are not two usable numbers."""
    c = sorted(db.query("SELECT counted_at, published_total FROM intel_source_counts WHERE source_id=?", (source_id,)),
               key=lambda r: dt(r["counted_at"]))
    out = {"checked": False, "counts": len(c), "published": None, "stored": None, "share": None, "from": None, "to": None}
    if len(c) < 2 or c[-1]["published_total"] <= c[0]["published_total"]:
        return out
    a, b = dt(c[0]["counted_at"]), dt(c[-1]["counted_at"])
    pub, have = c[-1]["published_total"] - c[0]["published_total"], sum(a < dt(r["published_at"]) <= b for r in rows)
    return {**out, "checked": True, "published": pub, "stored": have, "share": round(have / pub, 4), "from": c[0]["counted_at"], "to": c[-1]["counted_at"]}


def _reliability(s: dict, rows: list[dict], in_time: list[dict], full: dict) -> list[dict]:
    """How far the record itself can be trusted, one line per question. ok=None: cannot be judged yet."""
    n = len(rows)
    share = lambda k: k / n if n else None
    late = share(n - len(in_time))
    slow = share(sum(dt(r["collected_at"]) - dt(r["published_at"]) > timedelta(hours=MAX_DELAY_H) for r in rows))
    link, odds = share(sum(bool(r["url"]) for r in rows)), share(sum(r["odds"] is not None for r in rows))
    both = [r for r in in_time if r["odds"] and r["reference_odds"]]
    high = sum(r["odds"] > 1.02 * r["reference_odds"] for r in both) / len(both) if both else None
    pc = lambda x: "no tips" if x is None else f"{x:.0%} of the stored tips"
    row = lambda key, title, ok, text: {"key": key, "title": title, "ok": ok, "text": text}
    return [
        row("declared", "Every tip is recorded", bool(s["history_complete"]),
            f"confirmed by you since {s['tracked_from'][:10]}" if s["history_complete"] else "not confirmed"),
        row("counter", "Agrees with the source's own number of tips", full["share"] >= MIN_COMPLETE if full["checked"] else None,
            f"{full['stored']} stored of {full['published']} published" if full["checked"] else "two readings of its public counter are needed"),
        row("before", "Stored before kick-off", None if late is None else late <= MAX_LATE_SHARE, pc(None if late is None else 1 - late)),
        row("fast", f"Stored within {MAX_DELAY_H} hours of publication", None if slow is None else slow <= 0.2, pc(None if slow is None else 1 - slow)),
        row("link", "Link to the public post", None if link is None else link >= 0.8, pc(link)),
        row("odds", "Price stated by the source", None if odds is None else odds >= MIN_ODDS_SHARE, pc(odds)),
        row("real_odds", "Stated price was on offer elsewhere", None if high is None else high <= 0.2,
            "no price to compare" if high is None else f"{high:.0%} of {len(both)} prices were more than 2% above every bookmaker we know")]


def quality(db: Database, source_id: int, linked: dict | None = None) -> dict:
    s = db.one("SELECT * FROM intel_sources WHERE id=?", (source_id,))
    if not s:
        raise IntelError("no such source")
    linked = links(db) if linked is None else linked
    rows = db.query("SELECT t.*, e.start_time, e.league, r.result, r.pnl, r.clv FROM intel_tips t JOIN events e ON e.id=t.event_id "
                    "LEFT JOIN intel_tip_results r ON r.tip_id=t.id WHERE t.source_id=?", (source_id,))
    rows.sort(key=lambda r: (dt(r["published_at"]), r["id"]))
    in_time = [r for r in rows if dt(r["collected_at"]) < dt(r["start_time"])]
    own, seen = [], set()                 # the first tip per match and selection that this source published before anybody else
    for r in in_time:
        k = linked[r["id"]]
        if k["original_source"] == source_id and k["original"] not in seen:
            seen.add(k["original"])
            own.append(r)
    copied = [r for r in in_time if linked[r["id"]]["original_source"] != source_id]
    q, full = _summary(own), completeness(db, source_id, rows)
    days = (dt(own[-1]["published_at"]) - dt(own[0]["published_at"])).days if own else 0
    late = len(rows) - len(in_time)
    need = []
    if not s["history_complete"]:
        need.append("nobody has confirmed that every tip of this source is recorded")
    if full["checked"] and full["share"] < MIN_COMPLETE:
        need.append(f"the source shows {full['published']} tips for the period, {full['stored']} are stored")
    if rows and late > MAX_LATE_SHARE * len(rows):
        need.append(f"{late} of {len(rows)} tips were entered after kick-off, so the record before kick-off is not complete")
    if s["copies_of"] is not None:
        need.append("the source is declared as a copy: its tips are not its own")
    if q["settled"] < MIN_TIPS:
        need.append(f"{q['settled']} of {MIN_TIPS} settled own tips stored before kick-off")
    if days < MIN_DAYS:
        need.append(f"{days} of {MIN_DAYS} days observed")
    if q["settled"] and q["with_checked_odds"] < MIN_ODDS_SHARE * q["settled"]:
        need.append("too few tips with a price that could be checked")
    status = UNVERIFIED
    if not need:
        # the more sources are watched, the easier one of them looks good by chance: Bonferroni over all sources
        k = max(1, db.one("SELECT COUNT(*) n FROM intel_sources")["n"])
        priced = [r for r in own if r["pnl"] is not None]
        m = block_bootstrap_means(np.array([r["pnl"] for r in priced]), np.array([dt(r["start_time"]).strftime("%G-%V") for r in priced]))
        ok = float(np.percentile(m, 100 * 0.025 / k)) > 0 and q["clv"] is not None and q["clv"] > 0
        status = PROVEN if ok else TRACKED
    by = lambda f: {k: _summary([r for r in own if f(r) == k]) for k in sorted({f(r) for r in own}, key=str)}
    return {"id": s["id"], "name": s["name"], "url": s["url"], "type": s["type"], "type_label": TYPES.get(s["type"], s["type"]),
            "note": s["note"], "copies_of": s["copies_of"], "history_complete": bool(s["history_complete"]),
            "tracked_from": s["tracked_from"], "status": status, "missing_for_verification": need, **q, "stored": len(rows),
            "entered_after_kickoff": late, "copied_tips": len(copied), "repeated_tips": len(in_time) - len(copied) - len(own),
            "period": [own[0]["published_at"], own[-1]["published_at"]] if own else None, "days": days,
            "completeness": full, "reliability": _reliability(s, rows, in_time, full),
            "by_market": by(lambda r: r["market"]), "by_league": by(lambda r: r["league"] or "unknown league")}


def list_sources(db: Database) -> list[dict]:
    k = links(db)
    return [quality(db, r["id"], k) for r in db.query("SELECT id FROM intel_sources ORDER BY name")]


def tips(db: Database, event_id: int | None = None, limit: int = 200) -> list[dict]:
    w, a = ("WHERE t.event_id=?", (event_id,)) if event_id is not None else ("", ())
    rows = db.query("SELECT t.*, s.name AS source, s.type AS source_type, e.home, e.away, e.start_time, r.result, r.pnl, r.clv, "
                    "r.odds_used FROM intel_tips t JOIN intel_sources s ON s.id=t.source_id JOIN events e ON e.id=t.event_id "
                    f"LEFT JOIN intel_tip_results r ON r.tip_id=t.id {w} ORDER BY t.id DESC LIMIT ?", (*a, limit))
    k = links(db, event_id)
    return [{**r, "copy_of": k[r["id"]]["original"] if k[r["id"]]["kind"] else None, "same_as": k[r["id"]]["kind"],
             "in_time": dt(r["collected_at"]) < dt(r["start_time"])} for r in rows]


def community_view(db: Database, event_id: int) -> list[dict]:
    """Per selection: how many tips there are and how many of them are independent of each other."""
    status = {s["id"]: s["status"] for s in list_sources(db)}
    by: dict[tuple, list[dict]] = {}
    for t in tips(db, event_id, 1000):
        by.setdefault((t["market"], t["selection"], t["line"]), []).append(t)
    return [{"market": k[0], "selection": k[1], "line": k[2], "tips": len(v),
             "independent": len({t["copy_of"] or t["id"] for t in v}), "sources": sorted({t["source"] for t in v}),
             "verified_sources": sorted({t["source"] for t in v if status.get(t["source_id"]) == PROVEN})} for k, v in by.items()]
