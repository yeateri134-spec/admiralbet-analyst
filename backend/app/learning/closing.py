"""The closing line: the last AdmiralBet price before the start, and CLV.

One definition, used by the paper ledger, the settlement of tracked predictions and the reports:

    CLV = odds taken x fair closing probability - 1

where the fair closing probability is the de-vigged closing price of the complete market (double chance:
derived from the closing 1X2). A closing price counts only if AdmiralBet was still showing it within
`settlement.max_closing_gap_minutes` of the start (prices are re-confirmed by every refresh through
odds_snapshots.last_seen_at). Otherwise there is no closing line and CLV is None: a stale price from the
day before is not a closing line. Simulated prices never are.

When the kick-off was moved after a bet was recorded, `kickoff_for_closing` decides which time counts: the earlier of the
two known times, so that a price seen after the real start can never be a closing price. If the match was moved to much
later, the last price before the old time is not a closing price either, and there is no closing line.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ..db import Database
from ..value_detection.fair import fair_prices

DEFAULT_MAX_GAP_MINUTES = 90


def _dt(s: str) -> datetime:
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def kickoff_for_closing(recorded: str, current: str | None, max_gap_minutes: float = DEFAULT_MAX_GAP_MINUTES) -> str | None:
    """The kick-off time to use for the closing line of a bet recorded with one start time while the match now has another."""
    if not current:
        return recorded
    a, b = _dt(recorded), _dt(current)
    if b - a > timedelta(minutes=float(max_gap_minutes)):
        return None
    return min(a, b).astimezone(timezone.utc).isoformat()


def closing_line(db: Database, event_id: int, market: str, selection: str, line, start_time: str,
                 max_gap_minutes: float = DEFAULT_MAX_GAP_MINUTES, method: str = "power") -> dict:
    start = _dt(start_time)
    markets = ("DC", "1X2") if market == "DC" else (market,)
    rows = db.query(
        "SELECT o.market, o.selection, o.line, o.odds, o.captured_at, COALESCE(o.last_seen_at, o.captured_at) seen, "
        "o.source FROM odds_snapshots o WHERE o.event_id=? AND o.market IN (%s) AND o.origin<>'simulated' AND o.id = ("
        " SELECT i.id FROM odds_snapshots i WHERE i.event_id=o.event_id AND i.origin<>'simulated' AND i.market=o.market AND "
        " i.selection=o.selection AND IFNULL(i.line,-999)=IFNULL(o.line,-999) AND i.captured_at <= ? "
        " ORDER BY i.captured_at DESC, i.id DESC LIMIT 1)" % ",".join("?" for _ in markets),
        (event_id, *markets, start_time))
    floor = start - timedelta(minutes=float(max_gap_minutes))
    groups: dict[tuple, dict[str, float]] = {}
    target = None
    for r in rows:
        valid = min(_dt(r["seen"]), start) >= floor
        same_line = (r["line"] is None and line is None) or \
                    (r["line"] is not None and line is not None and abs(r["line"] - float(line)) < 1e-9)
        if r["market"] == market and r["selection"] == selection and same_line:
            target = {**r, "valid": valid}
        if valid and same_line:
            groups.setdefault((r["market"], r["line"]), {})[r["selection"]] = r["odds"]
    out = {"odds": None, "fair_prob": None, "captured_at": None, "last_seen_at": None, "source": None,
           "valid": False, "devig_method": None, "reason": None}
    if target is None:
        out["reason"] = "no AdmiralBet price for this selection before the start"
        return out
    out.update(odds=target["odds"], captured_at=target["captured_at"], last_seen_at=target["seen"],
               source=target["source"], valid=target["valid"])
    if not target["valid"]:
        out["reason"] = (f"last price seen {target['seen']}, more than {max_gap_minutes:g} min before the start: "
                         "not a closing line")
        return out
    fp = fair_prices(groups, method).get((market, selection, line))
    if fp is None:
        out["reason"] = "closing market incomplete: no fair closing probability (CLV not computed)"
    else:
        out.update(fair_prob=fp.prob, devig_method=fp.method)
    return out


def clv(odds_taken: float, closing: dict) -> float | None:
    return None if not closing.get("fair_prob") else float(odds_taken) * closing["fair_prob"] - 1.0
