"""Odds monitoring: opening vs current odds, line movement, value changes.

A price move is reported as a market signal, NOT as proof that an outcome became
more or less likely. When a previously qualified bet's EV (recomputed with the
stored adjusted probability and the new price) drops below the threshold, an
alert says the value has disappeared.
"""
from __future__ import annotations

from ..db import Database

SIGNIFICANT_MOVE_PCT = 5.0


def odds_history(db: Database, event_id: int) -> list[dict]:
    rows = db.query("SELECT market, selection, line, odds, captured_at, source FROM odds_snapshots "
                    "WHERE event_id=? AND origin<>'simulated' ORDER BY captured_at, id", (event_id,))
    series: dict[tuple, dict] = {}
    for r in rows:
        k = (r["market"], r["selection"], r["line"])
        s = series.setdefault(k, {"market": r["market"], "selection": r["selection"], "line": r["line"],
                                  "points": []})
        s["points"].append({"t": r["captured_at"], "odds": r["odds"]})
    out = []
    for s in series.values():
        first, last = s["points"][0]["odds"], s["points"][-1]["odds"]
        s["opening"], s["current"] = first, last
        s["change_pct"] = round((last / first - 1) * 100, 2)
        s["implied_change_pp"] = round((1 / last - 1 / first) * 100, 2)
        out.append(s)
    return out


def first_seen_map(db: Database, event_id: int) -> dict[tuple, float]:
    rows = db.query("SELECT market, selection, line, odds FROM odds_snapshots o WHERE event_id=? AND origin<>'simulated' AND captured_at = "
                    "(SELECT MIN(captured_at) FROM odds_snapshots WHERE origin<>'simulated' AND event_id=o.event_id AND market=o.market "
                    "AND selection=o.selection AND IFNULL(line,-999)=IFNULL(o.line,-999))", (event_id,))
    return {(r["market"], r["selection"], r["line"]): r["odds"] for r in rows}


def detect_moves(db: Database, threshold_pct: float = SIGNIFICANT_MOVE_PCT) -> list[dict]:
    """Significant moves between the two most recent snapshots and since opening, upcoming events only."""
    events = db.query("SELECT id, home, away, start_time FROM events WHERE start_time >= strftime('%Y-%m-%dT%H:%M:%S','now') "
                      "AND status='scheduled'")
    moves = []
    for e in events:
        for s in odds_history(db, e["id"]):
            pts = s["points"]
            if len(pts) < 2:
                continue
            last_step = (pts[-1]["odds"] / pts[-2]["odds"] - 1) * 100
            if abs(last_step) >= threshold_pct or abs(s["change_pct"]) >= threshold_pct:
                moves.append({"event_id": e["id"], "event": f"{e['home']} - {e['away']}", "market": s["market"],
                              "selection": s["selection"], "line": s["line"], "opening": s["opening"],
                              "previous": pts[-2]["odds"], "current": s["current"],
                              "last_step_pct": round(last_step, 2), "since_open_pct": s["change_pct"]})
    return moves


def _withdrawn(db: Database, p: dict) -> dict:
    """A price that is no longer on offer has no value, whatever it was."""
    from ..notifications import notify
    msg = (f"{p['event_label']} {p['market']} {p['selection']}{'' if p['line'] is None else ' ' + str(p['line'])}: no longer on offer at "
           f"AdmiralBet (was {p['odds']}).")
    notify(db, "value_gone", "warning", "Selection withdrawn from the offer", msg, dedup_key=f"withdrawn:{p['id']}",
           event_id=p["event_id"], link="/value-bets")
    return {"prediction_id": p["id"], "event_id": p["event_id"], "status": "value_gone", "message": msg, "old_odds": p["odds"],
            "new_odds": None, "old_ev": p["ev"], "new_ev": None}


def check_value_changes(db: Database, min_ev: float) -> list[dict]:
    """Re-price the latest qualified predictions with current odds and alert if value vanished/changed."""
    preds = db.query(
        "SELECT p.* FROM predictions p JOIN (SELECT event_id, market, selection, IFNULL(line,-999) l, MAX(id) mid "
        "FROM predictions WHERE qualified=1 GROUP BY event_id, market, selection, IFNULL(line,-999)) q ON p.id=q.mid "
        "WHERE p.result IS NULL AND p.start_time >= strftime('%Y-%m-%dT%H:%M:%S','now')")
    changes = []
    for p in preds:
        cur = db.one("SELECT odds, withdrawn_at FROM odds_snapshots WHERE event_id=? AND market=? AND selection=? AND "
                     "IFNULL(line,-999)=IFNULL(?,-999) AND origin<>'simulated' ORDER BY captured_at DESC, id DESC LIMIT 1",
                     (p["event_id"], p["market"], p["selection"], p["line"]))
        if cur and cur["withdrawn_at"]:
            changes.append(_withdrawn(db, p))
            continue
        if not cur or abs(cur["odds"] - p["odds"]) < 1e-9:
            continue
        new_ev = p["adjusted_prob"] * cur["odds"] - 1
        status = "value_gone" if new_ev < min_ev else "value_changed"
        msg = (f"{p['event_label']} {p['market']} {p['selection']}{'' if p['line'] is None else ' ' + str(p['line'])}: "
               f"odds {p['odds']} -> {cur['odds']}, EV {p['ev']:+.1%} -> {new_ev:+.1%}"
               + (" - VALUE NO LONGER MEETS THRESHOLD." if status == "value_gone" else "."))
        changes.append({"prediction_id": p["id"], "event_id": p["event_id"], "status": status, "message": msg,
                        "old_odds": p["odds"], "new_odds": cur["odds"], "old_ev": p["ev"], "new_ev": new_ev})
        from ..notifications import notify
        notify(db, status, "warning" if status == "value_gone" else "info",
               "Value no longer meets the threshold" if status == "value_gone" else "Price changed", msg,
               dedup_key=f"value:{p['id']}:{cur['odds']}", event_id=p["event_id"], link="/value-bets")
    return changes
