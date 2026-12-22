"""Persisting offers (events + timestamped odds snapshots) and reading them back."""
from __future__ import annotations

from datetime import datetime, timezone

from ..db import Database, utcnow
from ..domain import EventOffer, OfferedOdd


def store_offers(db: Database, offers: list[EventOffer], captured_at: str | None = None) -> dict:
    captured_at = captured_at or utcnow()
    n_events = n_odds = n_seen = 0
    for ev in offers:
        eid = db.upsert_event(ev.sport, ev.league, ev.start_time.astimezone(timezone.utc).isoformat(),
                              ev.home, ev.away, ev.source, ev.source_event_id)
        if ev.extra:
            for k, v in ev.extra.items():
                db.execute("INSERT OR REPLACE INTO event_extra(event_id, key, value) VALUES (?,?,?)", (eid, k, str(v)))
        n_events += 1
        for o in ev.odds:
            last = db.one("SELECT id, odds, last_seen_at, captured_at, withdrawn_at FROM odds_snapshots WHERE event_id=? AND "
                          "market=? AND selection=? AND IFNULL(line,-999)=IFNULL(?,-999) "
                          "ORDER BY captured_at DESC, id DESC LIMIT 1", (eid, o.market, o.selection, o.line))
            if last and not last["withdrawn_at"] and abs(last["odds"] - o.odds) < 1e-9:
                # unchanged price: no new snapshot, but record that the price was still on offer at this time
                # (price age and the closing line are measured from when a price was last SEEN, not changed)
                seen = last["last_seen_at"] or last["captured_at"]
                if captured_at > seen:
                    db.execute("UPDATE odds_snapshots SET last_seen_at=? WHERE id=?", (captured_at, last["id"]))
                n_seen += 1
                continue
            db.add_odds_snapshot(eid, ev.source, o.market, o.selection, o.line, o.odds, captured_at)
            n_odds += 1
    return {"events": n_events, "new_odds_snapshots": n_odds, "unchanged_prices_seen": n_seen,
            "captured_at": captured_at}


def upcoming_events(db: Database, hours_ahead: int = 72, sport: str | None = None) -> list[dict]:
    now = datetime.now(timezone.utc).isoformat()
    sql = ("SELECT * FROM events WHERE status='scheduled' AND start_time > ? AND "
           "start_time <= strftime('%Y-%m-%dT%H:%M:%S', 'now', ?)")
    params: list = [now, f"+{int(hours_ahead)} hours"]
    if sport:
        sql += " AND sport=?"
        params.append(sport)
    events = db.query(sql + " ORDER BY start_time", tuple(params))
    for e in events:
        e["label"] = f"{e['home']} - {e['away']}"
        e["extra"] = {r["key"]: r["value"] for r in db.query("SELECT key, value FROM event_extra WHERE event_id=?",
                                                              (e["id"],))}
    return events


def latest_odds(db: Database, event_id: int) -> list[OfferedOdd]:
    """The last known AdmiralBet price of every selection. A selection the provider reported as withdrawn from the
    offer has no current price."""
    rows = db.query(
        "SELECT o.market, o.selection, o.line, o.odds FROM odds_snapshots o WHERE o.event_id=? AND "
        "o.withdrawn_at IS NULL AND o.id = ("
        "SELECT id FROM odds_snapshots WHERE event_id=o.event_id AND market=o.market AND selection=o.selection "
        "AND IFNULL(line,-999)=IFNULL(o.line,-999) ORDER BY captured_at DESC, id DESC LIMIT 1)", (event_id,))
    return [OfferedOdd(r["market"], r["selection"], r["line"], r["odds"]) for r in rows]
