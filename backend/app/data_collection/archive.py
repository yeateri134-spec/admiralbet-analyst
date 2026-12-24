"""The permanent odds archive and the identity of matches across sources.

Two separate stores, never mixed:
* odds_snapshots - AdmiralBet prices only (manual import or a provider that names admiralbet.rs). One row per price
  CHANGE; `last_seen_at` moves forward while the price stays on offer; `withdrawn_at` marks its removal.
* market_odds    - other bookmakers' prices and averages. Used for comparison and research, always shown under their
  own name. A database constraint refuses an AdmiralBet price here, and nothing copies a row to the other store.

Rows are append-only (database triggers): opening, every movement, the last price before the start and the closing
line can always be reconstructed.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from ..db import Database, utcnow
from ..domain import MARKETS
from ..value_detection.devig import fair_probabilities, overround
from .admiralbet.importer import _market_checks
from .odds_quality import ALIGN_MINUTES
from .sports_data.names import canonical_team, load_user_aliases

SAME_EVENT_H = 2.0              # same teams within this many hours of start = the same match
SAME_FIXTURE_DAYS = 3.0         # same league, home and away in the dataset within this many days = moved kick-off
MIN_CONSENSUS_BOOKS = 3
# names that are not a bookmaker with its own prices, and the exchange (excluded from the consensus, as in the study)
NOT_A_BOOK = frozenset({"market_average", "market_maximum", "betfair_exchange"})
COMPLETE = {"1X2": ("1", "X", "2"), "OU": ("O", "U"), "BTTS": ("Y", "N"), "ML": ("1", "2"), "TOTAL": ("O", "U")}


def dt(s) -> datetime:
    d = s if isinstance(s, datetime) else datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).isoformat()


# ------------------------------------------------------------------------------------------------ match identity
def set_mapping(db: Database, event_id: int, mapping: dict | None) -> None:
    if mapping:
        db.execute("INSERT OR REPLACE INTO event_mapping(event_id, dataset, league, home, away, match_info_json) "
                   "VALUES (?,?,?,?,?,?)", (event_id, mapping["dataset"], mapping.get("league"), mapping["home"],
                                            mapping["away"], json.dumps(mapping)))


def resolve_event(db: Database, provider: str, provider_event_id: str, *, sport: str, league: str | None, home: str,
                  away: str, start: datetime, mapping: dict | None = None, authoritative_time: bool = False,
                  aliases: dict | None = None) -> dict:
    """The app's event for a provider's match: known link, else the same match from another source, else a new event.
    Returns {"event_id", "method", "created", "moved"}. Different names without a common dataset identity are never
    merged on similarity alone."""
    aliases = load_user_aliases().get("teams", {}) if aliases is None else aliases
    link = db.one("SELECT e.* FROM event_links l JOIN events e ON e.id=l.event_id WHERE l.provider=? AND "
                  "l.provider_event_id=?", (provider, provider_event_id))
    if link:
        return {"event_id": link["id"], "method": "linked", "created": False,
                "moved": _move(db, link, provider, start, authoritative_time)}
    found, method = None, ""
    lo, hi = iso(start - timedelta(days=SAME_FIXTURE_DAYS)), iso(start + timedelta(days=SAME_FIXTURE_DAYS))
    near = db.query("SELECT e.*, m.league d_league, m.home d_home, m.away d_away FROM events e LEFT JOIN event_mapping "
                    "m ON m.event_id=e.id WHERE e.sport=? AND e.status='scheduled' AND e.start_time BETWEEN ? AND ?",
                    (sport, lo, hi))
    if mapping:
        same = [e for e in near if (e["d_league"], e["d_home"], e["d_away"]) ==
                (mapping.get("league"), mapping["home"], mapping["away"]) and e["d_home"]]
        if same:
            found, method = min(same, key=lambda e: abs(dt(e["start_time"]) - start)), "dataset_names"
    if found is None:
        ch, ca = canonical_team(home, aliases), canonical_team(away, aliases)
        same = [e for e in near if abs(dt(e["start_time"]) - start) <= timedelta(hours=SAME_EVENT_H)
                and (canonical_team(e["home"], aliases), canonical_team(e["away"], aliases)) == (ch, ca)]
        if same:
            found, method = min(same, key=lambda e: abs(dt(e["start_time"]) - start)), "normalised_names"
    created = found is None
    if created:
        eid, method = db.upsert_event(sport, league, iso(start), home, away, provider, provider_event_id), "created"
        moved = None
    else:
        eid = int(found["id"])
        moved = _move(db, found, provider, start, authoritative_time)
    db.execute("INSERT OR IGNORE INTO event_links(event_id, provider, provider_event_id, method, linked_at) "
               "VALUES (?,?,?,?,?)", (eid, provider, provider_event_id, method, utcnow()))
    if mapping and not db.one("SELECT 1 FROM event_mapping WHERE event_id=?", (eid,)):
        set_mapping(db, eid, mapping)
    return {"event_id": eid, "method": method, "created": created, "moved": moved}


def _move(db: Database, ev: dict, provider: str, start: datetime, authoritative: bool) -> dict | None:
    """Follows a changed kick-off. Only the source that created the event, or an authoritative one, may change it."""
    old = dt(ev["start_time"])
    if ev["status"] != "scheduled" or abs(old - start) < timedelta(minutes=1):
        return None
    if ev["source"] != provider and not authoritative:
        return None
    db.execute("UPDATE events SET start_time=? WHERE id=?", (iso(start), ev["id"]))
    return {"from": iso(old), "to": iso(start)}


# ------------------------------------------------------------------------------------------------ AdmiralBet prices
def store_admiralbet(db: Database, event_id: int, label: str, prices: list[dict], *, provider: str,
                     bookmaker: str, captured_at: str, start: datetime, origin: str = "feed",
                     response_id: str | None = None) -> dict:
    """Checks and stores one match's AdmiralBet offer as it is right now. `prices`: market, selection, line, odds,
    source_ts. Selections this provider reported before and does not offer any more are marked as withdrawn.
    Prices that contradict each other (a sure profit, disordered lines) are not stored; they are kept as invalid data
    points with the reason."""
    from ..providers.provenance import record
    if not bookmaker.startswith("admiralbet"):
        raise ValueError("only AdmiralBet prices belong here")
    out = {"new": 0, "unchanged": 0, "withdrawn": 0, "rejected": 0, "issues": []}
    if dt(captured_at) >= start:
        out["issues"].append("match already started: pre-match prices only")
        return out
    groups: dict[tuple, dict[str, float]] = {}
    for p in prices:
        if p["market"] not in MARKETS or p["selection"] not in MARKETS[p["market"]]["selections"]:
            raise ValueError(f"unknown selection {p['market']} {p['selection']}")
        groups.setdefault((p["market"], p["line"]), {})[p["selection"]] = p["odds"]
    bad, issues = _market_checks(label, groups)
    out["issues"] = [f"{i.market}: {i.message}" for i in issues if i.level == "error"]
    with db.tx():
        last = {(r["market"], r["selection"], r["line"]): r for r in db.query(
            "SELECT o.* FROM odds_snapshots o WHERE o.event_id=? AND o.id = (SELECT i.id FROM odds_snapshots i WHERE "
            "i.event_id=o.event_id AND i.market=o.market AND i.selection=o.selection AND IFNULL(i.line,-999)="
            "IFNULL(o.line,-999) AND (i.origin='simulated')=? ORDER BY i.captured_at DESC, i.id DESC LIMIT 1)",
            (event_id, origin == "simulated"))}
        offered = set()
        for p in prices:
            key = (p["market"], p["selection"], p["line"])
            if (p["market"], p["line"]) in bad:
                out["rejected"] += 1
                continue
            offered.add(key)
            prev = last.get(key)
            if prev and not prev["withdrawn_at"] and abs(prev["odds"] - p["odds"]) < 1e-9:
                if captured_at > (prev["last_seen_at"] or prev["captured_at"]):
                    db.execute("UPDATE odds_snapshots SET last_seen_at=? WHERE id=?", (captured_at, prev["id"]))
                out["unchanged"] += 1
                continue
            if prev and prev["captured_at"] > captured_at:
                continue                                    # a newer price is already known
            db.insert("odds_snapshots", dict(event_id=event_id, source=provider, market=p["market"],
                                             selection=p["selection"], line=p["line"], odds=float(p["odds"]),
                                             captured_at=captured_at, collected_at=utcnow(), last_seen_at=captured_at,
                                             bookmaker=bookmaker, provider=provider, source_ts=p.get("source_ts"),
                                             origin=origin, response_id=response_id))
            out["new"] += 1
        for key, prev in last.items():
            if key not in offered and prev["provider"] == provider and not prev["withdrawn_at"]:
                db.execute("UPDATE odds_snapshots SET withdrawn_at=? WHERE id=?", (captured_at, prev["id"]))
                out["withdrawn"] += 1
        if bad:
            record(db, "rejected_odds", provider,
                   {"bookmaker": bookmaker, "captured_at": captured_at, "issues": out["issues"],
                    "prices": [p for p in prices if (p["market"], p["line"]) in bad]},
                   event_id=event_id, validation_status="invalid", validation_notes="; ".join(out["issues"])[:500])
    return out


# ------------------------------------------------------------------------------------------------ other bookmakers
def store_market(db: Database, event_id: int, *, provider: str, bookmaker: str, prices: list[dict], seen_at: str,
                 source_ts: str | None = None, origin: str = "feed", response_id: str | None = None) -> dict:
    """Other bookmakers' prices. seen_at: when the source showed them (publication time of a file, or now). Refused: prices
    seen at or after the start, and markets that contradict themselves (kept as an invalid data point with the reason). The
    published maximum over all bookmakers is not one bookmaker's offer, so its sum may be below 1."""
    from ..providers.provenance import record
    if "admiral" in bookmaker.lower():
        raise ValueError("AdmiralBet prices belong in odds_snapshots")
    out = {"new": 0, "unchanged": 0, "rejected": 0, "issues": []}
    now = utcnow()
    ev = db.one("SELECT home, away, start_time FROM events WHERE id=?", (event_id,))
    if prices and dt(seen_at) >= dt(ev["start_time"]):
        out.update(rejected=len(prices), issues=["seen at or after the start: pre-match prices only"])
        return out
    groups: dict[tuple, dict[str, float]] = {}
    for p in prices:
        if p["market"] not in MARKETS or p["selection"] not in MARKETS[p["market"]]["selections"] or not p["odds"] > 1.0:
            raise ValueError(f"unknown selection or impossible odds: {p['market']} {p['selection']} {p['odds']}")
        groups.setdefault((p["market"], p["line"]), {})[p["selection"]] = p["odds"]
    bad, issues = _market_checks(f"{ev['home']} - {ev['away']}", groups) if bookmaker != "market_maximum" and prices else (set(), [])
    if bad:
        out["issues"] = [f"{bookmaker} {i.market}: {i.message}" for i in issues if i.level == "error"]
        wrong = [p for p in prices if (p["market"], p["line"]) in bad]
        out["rejected"] = len(wrong)
        record(db, "rejected_odds", provider, {"bookmaker": bookmaker, "seen_at": seen_at, "issues": out["issues"], "prices": wrong},
               event_id=event_id, validation_status="invalid", validation_notes="; ".join(out["issues"])[:500])
        prices = [p for p in prices if (p["market"], p["line"]) not in bad]
    for p in prices:
        prev = db.one("SELECT id, odds, last_seen_at FROM market_odds WHERE event_id=? AND provider=? AND bookmaker=? "
                      "AND market=? AND selection=? AND IFNULL(line,-999)=IFNULL(?,-999) AND (origin='simulated')=? "
                      "ORDER BY id DESC LIMIT 1",
                      (event_id, provider, bookmaker, p["market"], p["selection"], p["line"], origin == "simulated"))
        if prev and abs(prev["odds"] - p["odds"]) < 1e-9:
            if seen_at > prev["last_seen_at"]:
                db.execute("UPDATE market_odds SET last_seen_at=? WHERE id=?", (seen_at, prev["id"]))
            out["unchanged"] += 1
            continue
        if prev and prev["last_seen_at"] >= seen_at:
            continue
        db.insert("market_odds", dict(event_id=event_id, provider=provider, bookmaker=bookmaker, market=p["market"],
                                      selection=p["selection"], line=p["line"], odds=float(p["odds"]),
                                      source_ts=p.get("source_ts") or source_ts, captured_at=now, last_seen_at=seen_at,
                                      origin=origin, response_id=response_id))
        out["new"] += 1
    return out


def latest_market(db: Database, event_id: int) -> list[dict]:
    """Newest price per provider, bookmaker and selection. Never simulated prices, never prices seen after the kick-off."""
    return db.query("SELECT o.* FROM market_odds o JOIN events e ON e.id=o.event_id WHERE o.event_id=? AND "
                    "o.validation_status='valid' AND o.origin<>'simulated' AND julianday(o.last_seen_at) < julianday(e.start_time) "
                    "AND o.id = (SELECT i.id FROM market_odds i WHERE i.event_id=o.event_id AND i.provider=o.provider AND "
                    "i.origin<>'simulated' AND "
                    "i.bookmaker=o.bookmaker AND i.market=o.market AND i.selection=o.selection AND "
                    "IFNULL(i.line,-999)=IFNULL(o.line,-999) ORDER BY i.id DESC LIMIT 1)", (event_id,))


def consensus(db: Database, event_id: int, *, max_age_h: float | None = None, now: datetime | None = None,
              min_books: int = MIN_CONSENSUS_BOOKS, near: datetime | None = None, max_gap_h: float = 6.0) -> dict | None:
    """Mean of the de-vigged prices of the bookmakers that quote a complete market (the definition used in the
    soft-book study). None when no market has `min_books` bookmakers. `as_of` is the OLDEST price used. A bookmaker counts
    for a market only with all its selections from ONE source, seen within ALIGN_MINUTES, and with a sum of at least 1.
    `near`: only prices seen at most `max_gap_h` hours before or after that moment (the paper rules ask for the market at the
    time of AdmiralBet's price; an older price of one more bookmaker must not decide about it)."""
    now = now or datetime.now(timezone.utc)
    by: dict[tuple, dict[str, dict]] = {}
    for r in latest_market(db, event_id):
        if r["bookmaker"] in NOT_A_BOOK or r["market"] not in COMPLETE:
            continue
        if max_age_h is not None and now - dt(r["last_seen_at"]) > timedelta(hours=max_age_h):
            continue
        if near is not None and abs(dt(r["last_seen_at"]) - near) > timedelta(hours=max_gap_h):
            continue
        by.setdefault((r["market"], r["line"]), {}).setdefault((r["bookmaker"], r["provider"]), {})[r["selection"]] = r
    out, books, seen = {}, set(), []
    for (market, line), per in by.items():
        need = COMPLETE[market]
        rows: dict[str, dict] = {}
        for (b, _), s in per.items():
            if not all(k in s for k in need) or sum(1 / s[k]["odds"] for k in need) < 1.0 - 1e-9:
                continue
            times = [dt(s[k]["last_seen_at"]) for k in need]
            if max(times) - min(times) > timedelta(minutes=ALIGN_MINUTES):
                continue
            if b not in rows or min(times) > min(dt(rows[b][k]["last_seen_at"]) for k in need):
                rows[b] = s                                    # the same bookmaker from two sources: the newer offer
        if len(rows) < min_books:
            continue
        fair = {b: fair_probabilities([s[k]["odds"] for k in need]) for b, s in rows.items()}
        for i, k in enumerate(need):
            v = [f[i] for f in fair.values()]
            out[(market, k, line)] = {"prob": sum(v) / len(v), "n_books": len(v), "spread": max(v) - min(v)}
        books |= set(rows)
        seen += [s[k]["last_seen_at"] for s in rows.values() for k in need]
    if not out:
        return None
    as_of = min(seen, key=dt)
    return {"consensus": out, "books": sorted(books), "as_of": as_of, "source": "odds archive",
            "age_hours": round((now - dt(as_of)).total_seconds() / 3600, 1)}


def goal_prices(db: Database, event_id: int, c: dict | None) -> dict:
    """The consensus, and for 1X2 and over/under 2.5 without enough single bookmakers the de-vigged published market
    average. That average is what the goal-market study was computed from. Used only for derived goal markets and for the
    dependence inside one match; the value engine and the paper rules keep asking for single bookmakers (n_books = 0 here)."""
    out = dict((c or {}).get("consensus") or {})
    avg: dict[tuple, dict] = {}
    for r in latest_market(db, event_id):
        if r["bookmaker"] == "market_average" and (r["market"], r["line"]) in (("1X2", None), ("OU", 2.5)):
            avg.setdefault((r["market"], r["line"]), {})[r["selection"]] = r["odds"]
    for (market, line), o in avg.items():
        need = COMPLETE[market]
        if set(o) == set(need) and (market, need[0], line) not in out:
            for s, p in zip(need, fair_probabilities([o[s] for s in need])):
                out[(market, s, line)] = {"prob": float(p), "n_books": 0, "spread": 0.0, "basis": "published market average"}
    return out


def complete_market(db: Database, event_id: int, c: dict | None) -> dict:
    """Which reference data of a match is complete: every outcome priced by at least MIN_CONSENSUS_BOOKS single bookmakers
    ("books"), or only by the published market average ("average"), or not at all (None)."""
    have = goal_prices(db, event_id, c)

    def state(market, line):
        rows = [have.get((market, s, line)) for s in COMPLETE[market]]
        return None if not all(rows) else "books" if all(r["n_books"] >= MIN_CONSENSUS_BOOKS for r in rows) else "average"
    r = {"1X2": state("1X2", None), "OU 2.5": state("OU", 2.5)}
    return {**r, "all": all(r.values())}


# ------------------------------------------------------------------------------------------------ line history
def line_history(db: Database, event_id: int, gap_minutes: float = 90.0) -> dict:
    """Everything known about one match's prices: each AdmiralBet change with its origin, the margin and the de-vigged
    probabilities at opening, now and closing, and the latest prices of other bookmakers."""
    ev = db.one("SELECT * FROM events WHERE id=?", (event_id,))
    if not ev:
        raise KeyError(event_id)
    start = dt(ev["start_time"])
    rows = db.query("SELECT id, market, selection, line, odds, captured_at, last_seen_at, withdrawn_at, source, bookmaker, "
                    "provider, source_ts, collected_at, validation_status, origin, response_id FROM odds_snapshots WHERE event_id=? "
                    "ORDER BY captured_at, id", (event_id,))
    series: dict[tuple, dict[str, list]] = {}
    for r in rows:
        series.setdefault((r["market"], r["line"]), {}).setdefault(r["selection"], []).append(r)
    markets = []
    for (market, line), sel in sorted(series.items(), key=lambda kv: (kv[0][0], kv[0][1] or 0)):
        lines = []
        for s, xs in sel.items():
            pre = [x for x in xs if dt(x["captured_at"]) < start]
            if not pre:
                continue
            last = pre[-1]
            closing = min(dt(last["last_seen_at"] or last["captured_at"]), start) >= start - timedelta(minutes=gap_minutes)
            lines.append({"selection": s, "opening": pre[0]["odds"], "opening_at": pre[0]["captured_at"],
                          "current": None if last["withdrawn_at"] else last["odds"], "last": last["odds"],
                          "last_seen_at": last["last_seen_at"] or last["captured_at"],
                          "withdrawn_at": last["withdrawn_at"], "changes": len(pre) - 1,
                          "low": min(x["odds"] for x in pre), "high": max(x["odds"] for x in pre),
                          "movement_pct": round((last["odds"] / pre[0]["odds"] - 1) * 100, 2),
                          "closing": last["odds"] if closing else None,
                          "points": [{k: x[k] for k in ("odds", "captured_at", "last_seen_at", "source_ts", "provider",
                                                        "bookmaker", "validation_status", "withdrawn_at", "origin", "response_id")}
                                     for x in pre]})
        need = COMPLETE.get(market)
        by = {x["selection"]: x for x in lines}
        stages = {}
        if need and all(k in by for k in need):
            for name in ("opening", "last", "closing"):
                o = [by[k][name] for k in need]
                if all(o):
                    stages[name] = {"margin": round(overround(o), 5),
                                    "fair": {k: round(p, 5) for k, p in zip(need, fair_probabilities(o))}}
        markets.append({"market": market, "line": line, "selections": lines, "stages": stages})
    other = [{k: r[k] for k in ("bookmaker", "provider", "market", "selection", "line", "odds", "last_seen_at",
                                "captured_at", "source_ts", "origin", "response_id")} for r in latest_market(db, event_id)]
    cons = consensus(db, event_id)
    return {"event_id": event_id, "label": f"{ev['home']} - {ev['away']}", "start_time": ev["start_time"],
            "bookmaker": "admiralbet.rs", "markets": markets, "other_bookmakers": other,
            "consensus": consensus_json(cons), "closing_rule_minutes": gap_minutes,
            "links": db.query("SELECT provider, provider_event_id, method, linked_at FROM event_links WHERE event_id=?",
                              (event_id,)),
            "note": "Other bookmakers' prices are a reference and are never shown or used as AdmiralBet prices."}


def consensus_json(c: dict | None) -> dict | None:
    if not c:
        return None
    return {**{k: v for k, v in c.items() if k != "consensus"},
            "prices": [{"market": m, "selection": s, "line": ln, "prob": round(v["prob"], 5), "n_books": v["n_books"],
                        "spread": round(v["spread"], 5), "fair_odds": round(1 / v["prob"], 3)}
                       for (m, s, ln), v in sorted(c["consensus"].items(), key=lambda kv: (kv[0][0], kv[0][2] or 0, kv[0][1]))]}
