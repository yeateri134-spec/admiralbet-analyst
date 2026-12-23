"""Data coverage checks that decide whether results can be measured honestly (quant audit phase 2).

* closing_coverage: the closing line (and therefore CLV) is only valid when a price was SEEN within
  `settlement.max_closing_gap_minutes` before the start (see learning/closing.py). With manually imported odds
  that only happens if someone imports the price again shortly before kick-off. This lists the upcoming events
  where it matters (an open paper bet or a qualified selection) and says whether the closing window is covered.
* source_comparison: AdmiralBet's de-vigged price next to the reference consensus of other bookmakers for one
  event, with a flag where they disagree. A disagreement is a reason to check the copied price or the event
  mapping. It is not a value signal and never qualifies a bet.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ..db import Database
from ..domain import MARKETS, selection_label
from ..providers.provenance import for_event
from ..value_detection.fair import fair_prices
from . import archive, odds_quality

CONFLICT_PP = 0.05          # |AdmiralBet fair - reference consensus| above 5 percentage points -> conflict


def _dt(s: str) -> datetime:
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def closing_coverage(db: Database, gap_minutes: float, hours_ahead: float = 48, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    hi = (now + timedelta(hours=hours_ahead)).isoformat()
    events = db.query(
        "SELECT e.id, e.sport, e.league, e.home, e.away, e.start_time, "
        " EXISTS(SELECT 1 FROM paper_bets p WHERE p.event_id=e.id AND p.status='open') AS has_paper, "
        " (SELECT COUNT(*) FROM predictions q WHERE q.event_id=e.id AND q.qualified=1 AND q.result IS NULL) AS n_qual, "
        " (SELECT MAX(COALESCE(o.last_seen_at, o.captured_at)) FROM odds_snapshots o WHERE o.event_id=e.id AND o.origin<>'simulated') "
        "AS last_seen "
        "FROM events e WHERE e.status='scheduled' AND e.start_time > ? AND e.start_time <= ? ORDER BY e.start_time",
        (now.isoformat(), hi))
    items = []
    for e in events:
        if not e["has_paper"] and not e["n_qual"]:
            continue
        start = _dt(e["start_time"])
        opens = start - timedelta(minutes=gap_minutes)
        last = _dt(e["last_seen"]) if e["last_seen"] else None
        if last is not None and last >= opens:
            status, note = "captured", ("a price was seen inside the closing window; importing again closer to the "
                                        "start makes the closing line more accurate")
        elif now >= opens:
            status, note = "needed_now", "import the current AdmiralBet prices now, before the start"
        else:
            status, note = "upcoming", f"import the prices again between {opens.isoformat()[:16]} UTC and the start"
        items.append({"event_id": e["id"], "label": f"{e['home']} - {e['away']}", "sport": e["sport"],
                      "league": e["league"], "start_time": e["start_time"], "window_opens": opens.isoformat(),
                      "last_price_seen": e["last_seen"], "open_paper_bet": bool(e["has_paper"]),
                      "qualified_selections": int(e["n_qual"]), "status": status, "note": note})
    settled = db.query("SELECT clv FROM paper_bets WHERE status IN ('won','lost')")
    with_clv = sum(1 for r in settled if r["clv"] is not None)
    return {"gap_minutes": gap_minutes, "hours_ahead": hours_ahead, "items": items,
            "needed_now": sum(1 for i in items if i["status"] == "needed_now"),
            "settled_paper": {"n": len(settled), "with_valid_closing": with_clv,
                              "coverage": (with_clv / len(settled)) if settled else None},
            "why": "CLV is measured only against a price seen at most "
                   f"{gap_minutes:g} minutes before the start. Without it the paper strategy cannot pass validation."}


def source_comparison(db: Database, event_id: int, method: str = "power", conflict_pp: float = CONFLICT_PP) -> dict:
    ev = db.one("SELECT * FROM events WHERE id=?", (event_id,))
    q = odds_quality.assess(db, ev) if ev else None
    imports = {r["id"]: r["import_id"] for r in db.query("SELECT id, import_id FROM odds_snapshots WHERE event_id=?", (event_id,))}
    snaps = [{"market": p.market, "selection": p.selection, "line": p.line, "odds": p.odds, "source": p.source, "captured_at": p.captured_at,
              "last_seen": p.seen_at, "import_id": imports.get(p.snapshot_id), "price_status": p.status}
             for p in (q.prices.values() if q else [])]
    groups: dict[tuple, dict[str, float]] = {}
    for s in snaps:                                          # only prices that belong together have a margin to remove
        mq = q.markets[(s["market"], s["line"])]
        if mq.comparable or s["market"] == "DC":
            groups.setdefault((s["market"], s["line"]), {})[s["selection"]] = s["odds"]
    fair = fair_prices(groups, method)
    ref_rows = for_event(db, event_id, kind="reference_odds")
    ref = ref_rows[0] if ref_rows else None
    cons = {}
    if ref:
        for m, sel, ln, prob, n_books, spread in ref["payload"].get("consensus", []):
            cons[(m, sel, ln)] = {"prob": prob, "n_books": n_books, "spread": spread}
    else:                                                    # the free source fills the odds archive, not this data point
        c = archive.consensus(db, event_id)
        cons = archive.goal_prices(db, event_id, c)
        if cons:
            ref = {"source": "odds archive", "collected_at": c["as_of"] if c else None, "source_ts": None}
    rows = []
    order = {m: i for i, m in enumerate(MARKETS)}

    def _key(r):
        sels = MARKETS.get(r["market"], {}).get("selections", [])
        return (order.get(r["market"], 99), r["line"] if r["line"] is not None else -1,
                sels.index(r["selection"]) if r["selection"] in sels else 99)

    for s in sorted(snaps, key=_key):
        k = (s["market"], s["selection"], s["line"])
        fp = fair.get(k)
        c = cons.get(k)
        diff = (fp.prob - c["prob"]) if (fp and c) else None
        status = ("no fair price (incomplete market)" if fp is None else "no reference" if c is None else
                  "conflict" if abs(diff) > conflict_pp else "agree")
        rows.append({"market": s["market"], "selection": s["selection"], "line": s["line"],
                     "label": selection_label(*k), "admiralbet_odds": s["odds"], "source": s["source"],
                     "captured_at": s["captured_at"], "last_seen_at": s["last_seen"], "import_id": s["import_id"], "price_status": s["price_status"],
                     "admiralbet_fair_prob": fp.prob if fp else None, "devig_method": fp.method if fp else None,
                     "reference_prob": c["prob"] if c else None, "reference_books": c["n_books"] if c else None, "reference_basis": (c.get("basis") or "bookmakers") if c else None,
                     "difference_pp": diff, "status": status})
    return {"event_id": event_id, "rows": rows, "conflict_threshold_pp": conflict_pp,
            "reference": ({"source": ref["source"], "collected_at": ref["collected_at"], "source_ts": ref["source_ts"]}
                          if ref else None),
            "conflicts": sum(1 for r in rows if r["status"] == "conflict"),
            "note": "The reference is a consensus of other bookmakers, not AdmiralBet. A conflict means the copied price "
                    "or the event mapping should be checked; it is not a value signal and never qualifies a bet."}
