"""Paper betting: every qualified recommendation becomes a simulated bet that is recorded
*before* the event, can never be edited, and is settled from real results.

Why a separate ledger (predictions are already stored)?
* `predictions` rows are updated while odds change; a paper bet freezes the decision at the
  moment it was made: odds taken, model probability, EV, model version, timestamp.
* Records form a hash chain (sha256 of the previous hash + the frozen fields). `verify_chain`
  recomputes it, so back-filled or edited bets are detectable. Only settlement fields
  (result, closing odds, CLV, P&L) are written later; they are not part of the hash.
* Two staking tracks: flat 1 unit (the honest yardstick) and fractional Kelly on a notional
  100-unit bank (what the risk settings would have done).

Nothing here places a bet anywhere. It is a measurement tool.
"""
from __future__ import annotations

import hashlib
import json
import math

import numpy as np

from ..backtesting.metrics import MIN_BETS_FOR_CLAIMS, bootstrap_ci, max_drawdown
from ..db import Database, utcnow
from ..domain import COMPLETE_MARKETS
from ..value_detection.devig import fair_probabilities

GENESIS = "0" * 64
FROZEN = ("created_at", "event_id", "sport", "league", "event_label", "start_time", "market", "selection",
          "line", "odds_taken", "model_version", "model_prob", "adjusted_prob", "fair_market_prob", "ev",
          "confidence", "data_quality", "stake_flat", "kelly_fraction", "source", "prev_hash")
MIN_FOR_STATS = 30


def _canonical(row: dict) -> str:
    def norm(v):
        if isinstance(v, float):
            return round(v, 10)
        return v
    return json.dumps({k: norm(row.get(k)) for k in FROZEN}, sort_keys=True, separators=(",", ":"))


def record_hash(row: dict) -> str:
    return hashlib.sha256(_canonical(row).encode()).hexdigest()


def kelly_fraction(p: float, odds: float, fraction: float, cap: float) -> float:
    b = odds - 1.0
    if b <= 0:
        return 0.0
    f = (p * b - (1 - p)) / b
    return float(min(max(f, 0.0) * fraction, cap))


def record_qualified(db: Database, candidates, settings: dict) -> int:
    """Record every qualified candidate once (first time it qualifies). Returns the number of new paper bets."""
    new = 0
    frac = float(settings.get("risk.kelly_fraction", 0.25))
    cap = float(settings.get("risk.max_stake_pct", 2.0)) / 100.0
    for c in candidates:
        if not c.qualified:
            continue
        with db.tx() as conn:
            dup = conn.execute("SELECT 1 FROM paper_bets WHERE event_id=? AND market=? AND selection=? AND "
                               "IFNULL(line,-999)=IFNULL(?,-999)", (c.event_id, c.market, c.selection, c.line)).fetchone()
            if dup:
                continue
            last = conn.execute("SELECT hash FROM paper_bets ORDER BY id DESC LIMIT 1").fetchone()
            row = {"created_at": utcnow(), "event_id": c.event_id, "sport": c.sport, "league": c.league,
                   "event_label": c.event_label, "start_time": c.start_time, "market": c.market,
                   "selection": c.selection, "line": c.line, "odds_taken": float(c.odds),
                   "model_version": c.model_version, "model_prob": float(c.model_prob),
                   "adjusted_prob": float(c.adjusted_prob),
                   "fair_market_prob": None if c.fair_market_prob is None else float(c.fair_market_prob),
                   "ev": float(c.ev), "confidence": float(c.confidence), "data_quality": float(c.data_quality),
                   "stake_flat": 1.0, "kelly_fraction": kelly_fraction(c.adjusted_prob, c.odds, frac, cap),
                   "source": "auto_qualified", "prev_hash": last[0] if last else GENESIS}
            row["hash"] = record_hash(row)
            cols = ",".join(row)
            conn.execute(f"INSERT INTO paper_bets ({cols}) VALUES ({','.join('?' for _ in row)})", tuple(row.values()))
            new += 1
    return new


def verify_chain(db: Database) -> dict:
    rows = db.query("SELECT * FROM paper_bets ORDER BY id")
    prev = GENESIS
    for r in rows:
        if r["prev_hash"] != prev:
            return {"ok": False, "n": len(rows), "broken_at_id": r["id"], "reason": "prev_hash does not link"}
        if record_hash(r) != r["hash"]:
            return {"ok": False, "n": len(rows), "broken_at_id": r["id"], "reason": "record content changed"}
        prev = r["hash"]
    return {"ok": True, "n": len(rows), "head": prev}


# ------------------------------------------------------------------ settlement
def closing_fair_prob(db: Database, event_id: int, market: str, selection: str, line, start_time: str):
    """(closing odds of the selection, de-vigged closing probability or None) from the last
    AdmiralBet snapshot before kick-off."""
    rows = db.query("SELECT selection, odds FROM odds_snapshots o WHERE event_id=? AND market=? AND "
                    "IFNULL(line,-999)=IFNULL(?,-999) AND captured_at <= ? AND id = ("
                    " SELECT id FROM odds_snapshots i WHERE i.event_id=o.event_id AND i.market=o.market AND "
                    " i.selection=o.selection AND IFNULL(i.line,-999)=IFNULL(o.line,-999) AND i.captured_at <= ? "
                    " ORDER BY captured_at DESC, id DESC LIMIT 1)", (event_id, market, line, start_time, start_time))
    by_sel = {r["selection"]: r["odds"] for r in rows}
    close = by_sel.get(selection)
    if close is None:
        return None, None
    needed = {"1X2": 3, "OU": 2, "BTTS": 2, "ML": 2, "TOTAL": 2, "SPREAD": 2}.get(market)
    if market in COMPLETE_MARKETS and needed and len(by_sel) == needed:
        sels = sorted(by_sel)
        fair = dict(zip(sels, fair_probabilities([by_sel[s] for s in sels])))
        return close, fair[selection]
    return close, None


def settle_paper(db: Database) -> int:
    """Settle open paper bets whose prediction has a result (predictions are settled from real results)."""
    n = 0
    for b in db.query("SELECT * FROM paper_bets WHERE status='open'"):
        p = db.one("SELECT result FROM predictions WHERE event_id=? AND market=? AND selection=? AND "
                   "IFNULL(line,-999)=IFNULL(?,-999) AND result IS NOT NULL ORDER BY id DESC LIMIT 1",
                   (b["event_id"], b["market"], b["selection"], b["line"]))
        if not p:
            continue
        status = {"won": "won", "lost": "lost"}.get(p["result"], "void")
        close, fair = closing_fair_prob(db, b["event_id"], b["market"], b["selection"], b["line"], b["start_time"])
        clv = (b["odds_taken"] * fair - 1) if fair else ((b["odds_taken"] / close - 1) if close else None)
        pnl = (b["odds_taken"] - 1) if status == "won" else (-1.0 if status == "lost" else 0.0)
        db.execute("UPDATE paper_bets SET status=?, settled_at=?, closing_odds=?, closing_fair_prob=?, clv=?, "
                   "pnl_flat=? WHERE id=?", (status, utcnow(), close, fair, clv, pnl, b["id"]))
        n += 1
    return n


# ------------------------------------------------------------------ statistics
def paper_stats(db: Database, start_bank: float = 100.0) -> dict:
    rows = db.query("SELECT * FROM paper_bets ORDER BY start_time, id")
    settled = [r for r in rows if r["status"] in ("won", "lost")]
    out = {"n_total": len(rows), "n_open": sum(r["status"] == "open" for r in rows), "n_settled": len(settled),
           "n_void": sum(r["status"] == "void" for r in rows), "chain": verify_chain(db),
           "min_for_stats": MIN_FOR_STATS, "min_for_claims": MIN_BETS_FOR_CLAIMS}
    if len(settled) < MIN_FOR_STATS:
        out["verdict"] = f"Insufficient Data ({len(settled)} settled paper bets < {MIN_FOR_STATS})."
        out["equity"] = []
        return out
    odds = np.array([r["odds_taken"] for r in settled])
    won = np.array([r["status"] == "won" for r in settled])
    p = np.array([r["adjusted_prob"] for r in settled])
    pnl = np.where(won, odds - 1, -1.0)
    lo, hi = bootstrap_ci(pnl)
    clv = np.array([r["clv"] for r in settled if r["clv"] is not None])
    # Kelly track on a notional bank, bets in kick-off order
    bank, eq_k = start_bank, []
    for r, w in zip(settled, won):
        stake = bank * r["kelly_fraction"]
        bank += stake * (r["odds_taken"] - 1) if w else -stake
        eq_k.append(bank)
    expected_profit = float((p * odds - 1).sum())
    # z-score of wins vs model expectation (are the probabilities right?)
    var = float((p * (1 - p)).sum())
    out.update({
        "flat": {"profit_units": float(pnl.sum()), "yield": float(pnl.mean()), "yield_ci95": [lo, hi],
                 "win_rate": float(won.mean()), "expected_win_rate": float(p.mean()), "avg_odds": float(odds.mean()),
                 "expected_profit_units": expected_profit, **max_drawdown(pnl, start_bank)},
        "kelly": {"start_bank": start_bank, "end_bank": float(bank),
                  "max_drawdown_pct": float(_mdd_pct([start_bank] + eq_k))},
        "clv": {"n": int(len(clv)), "mean": float(clv.mean()) if len(clv) else None,
                "ci95": list(bootstrap_ci(clv)) if len(clv) > 1 else None,
                "positive_share": float((clv > 0).mean()) if len(clv) else None},
        "calibration": {"brier": float(np.mean((p - won) ** 2)),
                        "wins_minus_expected": float(won.sum() - p.sum()),
                        "z": float((won.sum() - p.sum()) / math.sqrt(var)) if var > 0 else None},
        "equity": [{"i": i + 1, "flat": float(v), "kelly": float(k), "label": f"{r['start_time'][:10]} {r['event_label']}"}
                   for i, (v, k, r) in enumerate(zip(np.cumsum(pnl), eq_k, settled))],
    })
    if len(settled) < MIN_BETS_FOR_CLAIMS:
        out["verdict"] = (f"INSUFFICIENT SAMPLE ({len(settled)} settled < {MIN_BETS_FOR_CLAIMS}). "
                          "Results are not evidence of an edge in either direction.")
    elif lo > 0:
        out["verdict"] = "Yield 95% CI is above zero. Check that CLV is also positive before trusting it."
    elif hi < 0:
        out["verdict"] = "Yield 95% CI is below zero: the strategy is losing beyond chance."
    else:
        out["verdict"] = "No statistically significant edge: the 95% CI of the yield includes zero."
    return out


def _mdd_pct(path: list[float]) -> float:
    a = np.asarray(path, dtype=float)
    peak = np.maximum.accumulate(a)
    return float(((peak - a) / peak).max()) if len(a) else 0.0
