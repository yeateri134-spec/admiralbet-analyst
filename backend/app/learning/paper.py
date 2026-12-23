"""Paper betting: every final recommendation becomes a simulated bet that is recorded
*before* the event, can never be edited, and is settled from real results.

Why a separate ledger (predictions are already stored)?
* `predictions` rows are updated while odds change; a paper bet freezes the decision at the
  moment it was made: odds taken, model probability, EV, model version, timestamp.
* Records form a hash chain (sha256 of the previous hash + the frozen fields). `verify_chain`
  recomputes it, so back-filled or edited bets are detectable. Database triggers refuse updates
  of frozen fields and deletes.
* Settlement is a second hash chain (`paper_settlements`), written once per bet: result, closing
  line, CLV, P&L. A settled bet can never be re-settled (trigger), and `verify_chain` checks that the
  settlement columns of `paper_bets` still match the settlement chain.
* At most ONE paper bet per event and strategy (selections of the same match are correlated), recorded at
  least 10 minutes before the start.
* Strategies never share statistics or validation: `model_value` (the app's qualified selections, the only one that
  can ever lift the EXPERIMENTAL label) and `consensus_price` (learning/consensus_strategy.py).
* Two staking tracks: flat 1 unit (the honest yardstick) and fractional Kelly on a notional
  100-unit bank, computed on the CONSERVATIVE probability (lower bound of the model weight). The
  Kelly track is EXPERIMENTAL until the strategy passes the validation criteria below.

Paper results are never mixed with backtest results or with the user's real bets.
Nothing here places a bet anywhere. It is a measurement tool.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections import Counter
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from scipy.stats import t as student

from ..backtesting.metrics import (MIN_BETS_FOR_CLAIMS, block_bootstrap_ci, block_bootstrap_means, bootstrap_ci,
                                   max_drawdown)
from ..db import Database, utcnow
from .closing import DEFAULT_MAX_GAP_MINUTES, closing_line, kickoff_for_closing

GENESIS = "0" * 64
FROZEN = ("created_at", "event_id", "sport", "league", "event_label", "start_time", "market", "selection",
          "line", "odds_taken", "model_version", "model_prob", "adjusted_prob", "fair_market_prob", "ev",
          "confidence", "data_quality", "stake_flat", "kelly_fraction", "source", "prev_hash")
FROZEN_V2 = FROZEN + ("hash_version", "conservative_prob", "devig_method", "fair_odds")
FROZEN_V3 = FROZEN_V2 + ("strategy", "context_json")
HASH_VERSION = 3
MODEL_VALUE, CONSENSUS_PRICE, PREDICTED_CLOSE = "model_value", "consensus_price", "predicted_close"
STRATEGIES = {MODEL_VALUE: "Model value (qualified selections)",
              CONSENSUS_PRICE: "AdmiralBet price above the market consensus",
              PREDICTED_CLOSE: "AdmiralBet price above the expected closing price"}
SETTLEMENT_FIELDS = ("paper_bet_id", "settled_at", "status", "result_source", "closing_odds", "closing_fair_prob",
                     "closing_captured_at", "closing_source", "clv", "pnl_flat", "prev_hash")
MIN_FOR_STATS = 30
MIN_START_MINUTES = 10
EXPERIMENTAL_STAKE = "EXPERIMENTAL \u00b7 model not validated: stake suggestions are a simulation, not advice"

# Minimum criteria before a paper strategy may be called anything but NOT VALIDATED (master directive).
VALIDATION_MIN_BETS = 500
# The criteria are looked at only at these numbers of settled bets, always on the first N of them. Looking after every bet lets a
# worthless rule pass at some moment (measured in V052_FORENSIC_AUDIT.md: 14% instead of 2.7%).
VALIDATION_CHECKPOINTS = (500, 1000, 2000, 4000)
# One-sided error of one look at one strategy: 2.5% for everything, divided by 4 checkpoints and 3 strategies.
VALIDATION_ALPHA = 0.025 / (len(VALIDATION_CHECKPOINTS) * len(STRATEGIES))
VALIDATION_MIN_CLV_COVERAGE = 0.8      # share of settled bets that have a valid closing line
VALIDATION_MAX_LEAGUE_SHARE = 0.5      # no single league may carry more than half of the bets


def _norm(v):
    return round(v, 10) if isinstance(v, float) else v


def _canonical(row: dict, fields) -> str:
    return json.dumps({k: _norm(row.get(k)) for k in fields}, sort_keys=True, separators=(",", ":"))


def record_hash(row: dict) -> str:
    v = int(row.get("hash_version") or 1)
    fields = FROZEN_V3 if v >= 3 else FROZEN_V2 if v == 2 else FROZEN
    return hashlib.sha256(_canonical(row, fields).encode()).hexdigest()


def settlement_hash(row: dict) -> str:
    return hashlib.sha256(_canonical(row, SETTLEMENT_FIELDS).encode()).hexdigest()


def kelly_fraction(p: float, odds: float, fraction: float, cap: float) -> float:
    b = odds - 1.0
    if b <= 0 or p is None:
        return 0.0
    f = (p * b - (1 - p)) / b
    return float(min(max(f, 0.0) * fraction, cap))


def _dt(s: str) -> datetime:
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def insert_bet(db: Database, row: dict, now: datetime) -> int | None:
    """Appends one frozen, hash-chained paper bet. None when this strategy already has a bet on the match or the
    ledger refuses it (too close to the start). `row` has every frozen field except the chain fields. The same real match
    stored under two ids counts as one match, and a price that exists only as test data is never a paper bet."""
    from ..data_collection.odds_quality import same_match
    if (_dt(row["start_time"]) - now).total_seconds() < MIN_START_MINUTES * 60:
        return None
    ids = sorted(same_match(db, row["event_id"]))
    own = db.one("SELECT COUNT(*) n, SUM(origin='simulated') sim FROM odds_snapshots WHERE event_id=? AND market=? AND selection=? AND "
                 "IFNULL(line,-999)=IFNULL(?,-999)", (row["event_id"], row["market"], row["selection"], row["line"]))
    if own["n"] and own["n"] == own["sim"]:
        return None
    try:
        with db.tx() as conn:
            if conn.execute(f"SELECT 1 FROM paper_bets WHERE strategy=? AND event_id IN ({','.join('?' for _ in ids)})",
                            (row["strategy"], *ids)).fetchone():
                return None
            last = conn.execute("SELECT hash FROM paper_bets ORDER BY id DESC LIMIT 1").fetchone()
            row = {**row, "created_at": now.replace(microsecond=0).isoformat(), "stake_flat": 1.0,
                   "prev_hash": last[0] if last else GENESIS, "hash_version": HASH_VERSION}
            row["hash"] = record_hash(row)
            return conn.execute(f"INSERT INTO paper_bets ({','.join(row)}) VALUES ({','.join('?' for _ in row)})",
                                tuple(row.values())).lastrowid
    except sqlite3.IntegrityError:
        return None          # refused by a ledger trigger (duplicate event or too close to the start)


def record_qualified(db: Database, candidates, settings: dict, now: datetime | None = None) -> int:
    """Record final recommendations as paper bets: the best qualified selection per event, once per event,
    only before the start. Returns the number of new paper bets."""
    from ..value_detection.engine import best_per_event
    now = now or datetime.now(timezone.utc)
    new = 0
    frac = float(settings.get("risk.kelly_fraction", 0.25))
    cap = float(settings.get("risk.max_stake_pct", 2.0)) / 100.0
    for c in best_per_event([c for c in candidates if c.qualified]):
        price = (getattr(c, "details", None) or {}).get("price")            # data status, time and origin of the price taken
        p_stake = c.conservative_prob if c.conservative_prob is not None else None
        row = {"event_id": c.event_id, "sport": c.sport, "league": c.league,
               "event_label": c.event_label, "start_time": c.start_time, "market": c.market,
               "selection": c.selection, "line": c.line, "odds_taken": float(c.odds),
               "model_version": c.model_version, "model_prob": float(c.model_prob),
               "adjusted_prob": float(c.adjusted_prob),
               "fair_market_prob": None if c.fair_market_prob is None else float(c.fair_market_prob),
               "ev": float(c.ev), "confidence": float(c.confidence), "data_quality": float(c.data_quality),
               "kelly_fraction": kelly_fraction(p_stake, c.odds, frac, cap), "source": "auto_qualified",
               "conservative_prob": None if p_stake is None else float(p_stake), "devig_method": c.devig_method,
               "fair_odds": None if c.fair_odds is None else float(c.fair_odds), "strategy": MODEL_VALUE,
               "context_json": json.dumps({"price": price}, sort_keys=True) if price else None}
        new += insert_bet(db, row, now) is not None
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
    sets = db.query("SELECT * FROM paper_settlements ORDER BY id")
    sprev = GENESIS
    by_bet = {}
    for s in sets:
        if s["prev_hash"] != sprev:
            return {"ok": False, "n": len(rows), "broken_at_settlement": s["id"],
                    "reason": "settlement prev_hash does not link"}
        if settlement_hash(s) != s["hash"]:
            return {"ok": False, "n": len(rows), "broken_at_settlement": s["id"],
                    "reason": "settlement content changed"}
        sprev = s["hash"]
        by_bet[s["paper_bet_id"]] = s
    for r in rows:
        s = by_bet.get(r["id"])
        if r["status"] == "open":
            if s:
                return {"ok": False, "n": len(rows), "broken_at_id": r["id"],
                        "reason": "bet shows open but has a settlement record"}
            continue
        if not s:
            # bets settled before the settlement chain existed (schema < 5) are reported, not hidden
            continue
        for k in ("status", "clv", "pnl_flat", "closing_odds", "closing_fair_prob"):
            a, b = r[k], s[k]
            if (a is None) != (b is None) or (a is not None and a != b and not
                                              (isinstance(a, float) and abs(a - b) < 1e-9)):
                return {"ok": False, "n": len(rows), "broken_at_id": r["id"],
                        "reason": f"settlement field {k} differs from the settlement chain"}
    legacy = sum(1 for r in rows if r["status"] != "open" and r["id"] not in by_bet)
    return {"ok": True, "n": len(rows), "head": prev, "settlements": len(sets), "settlement_head": sprev,
            "settled_without_chain": legacy}


# ------------------------------------------------------------------ settlement
def settle_paper(db: Database, settings: dict | None = None) -> int:
    """Settle open paper bets whose prediction has a real result. Each settlement is written once to the
    hash-chained `paper_settlements` table."""
    from .settlement import outcome_won
    settings = settings or db.get_settings()
    gap = float(settings.get("settlement.max_closing_gap_minutes", DEFAULT_MAX_GAP_MINUTES))
    method = settings.get("filter.devig_method", "power")
    n = 0
    for b in db.query("SELECT * FROM paper_bets WHERE status='open' ORDER BY id"):
        p = db.one("SELECT result FROM predictions WHERE event_id=? AND market=? AND selection=? AND "
                   "IFNULL(line,-999)=IFNULL(?,-999) AND result IS NOT NULL ORDER BY id DESC LIMIT 1",
                   (b["event_id"], b["market"], b["selection"], b["line"]))
        origin = "predictions (real result via event mapping)"
        if not p:
            # a strategy without a model has no tracked prediction: the same real result, from the match itself
            e = db.one("SELECT home_score, away_score FROM events WHERE id=? AND status='finished' AND home_score "
                       "IS NOT NULL AND away_score IS NOT NULL", (b["event_id"],))
            if not e:
                continue
            won = outcome_won(b["market"], b["selection"], b["line"], e["home_score"], e["away_score"])
            p = {"result": "push" if won is None else "won" if won else "lost"}
            origin = "events (final score of the match)"
        status = {"won": "won", "lost": "lost"}.get(p["result"], "void")
        ev = db.one("SELECT start_time FROM events WHERE id=?", (b["event_id"],))
        kick = kickoff_for_closing(b["start_time"], ev and ev["start_time"], gap)
        cl = closing_line(db, b["event_id"], b["market"], b["selection"], b["line"], kick, gap, method) if kick else \
            {"odds": None, "fair_prob": None, "captured_at": None, "source": None, "valid": False}
        clv = None if cl["fair_prob"] is None else b["odds_taken"] * cl["fair_prob"] - 1.0
        pnl = (b["odds_taken"] - 1) if status == "won" else (-1.0 if status == "lost" else 0.0)
        now = utcnow()
        with db.tx() as conn:
            last = conn.execute("SELECT hash FROM paper_settlements ORDER BY id DESC LIMIT 1").fetchone()
            srow = {"paper_bet_id": b["id"], "settled_at": now, "status": status,
                    "result_source": origin,
                    "closing_odds": cl["odds"] if cl["valid"] else None,
                    "closing_fair_prob": cl["fair_prob"], "closing_captured_at": cl["captured_at"] if cl["valid"] else None,
                    "closing_source": cl["source"] if cl["valid"] else None, "clv": clv, "pnl_flat": pnl,
                    "prev_hash": last[0] if last else GENESIS}
            srow["hash"] = settlement_hash(srow)
            conn.execute(f"INSERT INTO paper_settlements ({','.join(srow)}) VALUES ({','.join('?' for _ in srow)})",
                         tuple(srow.values()))
            conn.execute("UPDATE paper_bets SET status=?, settled_at=?, closing_odds=?, closing_fair_prob=?, clv=?, "
                         "pnl_flat=?, closing_captured_at=? WHERE id=? AND status='open'",
                         (status, now, srow["closing_odds"], cl["fair_prob"], clv, pnl, srow["closing_captured_at"],
                          b["id"]))
        n += 1
    return n


# ------------------------------------------------------------------ statistics
def _week(s: str) -> str:
    return str(pd.Timestamp(s[:10]).to_period("W"))


def _lower(x: np.ndarray, blocks: list[str]) -> tuple[float, float]:
    """Interval of the mean at the level of one look: a weekly block bootstrap, and a t interval on weekly clusters where that
    is wider (few weeks make the bootstrap too narrow)."""
    if len(x) < 2:
        return float("nan"), float("nan")
    m = block_bootstrap_means(x, blocks, n_boot=20000)
    lo, hi = np.percentile(m, [100 * VALIDATION_ALPHA, 100 * (1 - VALIDATION_ALPHA)])
    g = pd.Series(x).groupby(np.asarray(blocks)).agg(["sum", "count"])
    W = len(g)
    if W > 1:
        r = g["sum"].to_numpy() - x.mean() * g["count"].to_numpy()
        w = float(student.ppf(1 - VALIDATION_ALPHA, W - 1) * np.sqrt(W / (W - 1) * (r ** 2).sum()) / len(x))
        lo, hi = min(lo, x.mean() - w), max(hi, x.mean() + w)
    return float(lo), float(hi)


def checkpoint_sample(settled: list[dict]) -> tuple[list[dict], int | None, int | None]:
    """(bets that count now in the order of their matches, checkpoint reached, next checkpoint). The first N bets are the first N
    that were settled: that order is written once and cannot change later."""
    n = len(settled)
    reached = max((c for c in VALIDATION_CHECKPOINTS if c <= n), default=None)
    nxt = min((c for c in VALIDATION_CHECKPOINTS if c > n), default=None)
    if reached is None:
        return settled, None, nxt
    first = sorted(settled, key=lambda r: (r.get("settled_at") or r["start_time"], r.get("id") or 0))[:reached]
    return sorted(first, key=lambda r: (r["start_time"], r.get("id") or 0)), reached, nxt


def missing_bets(db: Database, strategy: str) -> int:
    """Paper bets of this strategy that a restored backup did not have and that are still missing (core.backup)."""
    gone = {h for r in db.query("SELECT payload_json FROM audit_log WHERE action='backup.gap'")
            for h, s in json.loads(r["payload_json"])["bets"] if s == strategy}
    return len(gone - {r["hash"] for r in db.query("SELECT hash FROM paper_bets")}) if gone else 0


def validation_status(settled: list[dict], missing: int = 0) -> dict:
    """Minimum criteria of the master directive, at the last checkpoint reached. Returns NOT VALIDATED with every failed
    criterion, or PASSED MINIMUM CRITERIA (which is not a guarantee of future profit)."""
    total = len(settled)
    settled, reached, nxt = checkpoint_sample(settled)
    look = {"checkpoint": reached, "next_checkpoint": nxt, "checkpoints": list(VALIDATION_CHECKPOINTS), "settled_total": total,
            "level": 1 - 2 * VALIDATION_ALPHA}
    n = len(settled)
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str):
        checks.append({"criterion": name, "passed": bool(ok), "detail": detail})

    check("sample", n >= VALIDATION_MIN_BETS, f"{n} resolved paper bets (need >= {VALIDATION_MIN_BETS})")
    check("complete_record", missing == 0, "no recorded bet is missing" if not missing else
          f"{missing} bet(s) are missing since an older backup was restored; the safety copy made before that restore has them")
    if n == 0:
        return {"status": "NOT VALIDATED", "checks": checks, **look,
                "failed": [c["criterion"] for c in checks if not c["passed"]]}
    odds = np.array([r["odds_taken"] for r in settled], float)
    won = np.array([r["status"] == "won" for r in settled])
    pnl = np.where(won, odds - 1, -1.0)
    weeks = [_week(r["start_time"]) for r in settled]
    lv = f"{1 - 2 * VALIDATION_ALPHA:.1%}"
    lo, hi = _lower(pnl, weeks)
    clv = np.array([r["clv"] for r in settled if r["clv"] is not None], float)
    cov = len(clv) / n
    clv_lo = _lower(clv, [weeks[i] for i, r in enumerate(settled) if r["clv"] is not None])[0]
    check("clv_coverage", cov >= VALIDATION_MIN_CLV_COVERAGE,
          f"{cov:.0%} of bets have a valid closing line (need >= {VALIDATION_MIN_CLV_COVERAGE:.0%})")
    check("clv_positive", len(clv) > 1 and clv.mean() > 0, f"mean CLV {clv.mean():+.2%}" if len(clv) > 1 else "no CLV data")
    check("clv_ci_above_zero", len(clv) > 1 and clv_lo > 0,
          f"CLV {lv} interval starts at {clv_lo:+.2%}" if len(clv) > 1 else "no CLV data")
    check("yield_positive", pnl.mean() > 0, f"flat yield {pnl.mean():+.2%}")
    check("yield_ci_above_zero", n > 1 and lo > 0, f"yield {lv} interval (weekly blocks) [{lo:+.2%}, {hi:+.2%}]")
    leagues = Counter((r["league"] or "?") for r in settled)
    top_league, top_n = leagues.most_common(1)[0]
    check("not_concentrated_league", top_n / n <= VALIDATION_MAX_LEAGUE_SHARE,
          f"largest league {top_league}: {top_n / n:.0%} of bets (max {VALIDATION_MAX_LEAGUE_SHARE:.0%})")
    by_league: dict[str, float] = {}
    for r, x in zip(settled, pnl):
        by_league[r["league"] or "?"] = by_league.get(r["league"] or "?", 0.0) + float(x)
    best = max(by_league, key=by_league.get)
    rest = np.array([x for r, x in zip(settled, pnl) if (r["league"] or "?") != best])
    check("yield_without_best_league", len(rest) > 0 and rest.mean() > 0,
          f"yield without the most profitable league ({best}): {rest.mean():+.2%}" if len(rest) else
          "all bets in one league")
    half = n // 2
    a, b = pnl[:half], pnl[half:]
    check("stable_over_time", half > 0 and a.mean() > 0 and b.mean() > 0,
          f"first half {a.mean():+.2%}, second half {b.mean():+.2%} (chronological)" if half else "too few bets")
    fair = np.array([r["fair_market_prob"] if r["fair_market_prob"] is not None else np.nan for r in settled], float)
    bench = float(np.nanmean(fair * odds - 1)) if np.isfinite(fair).any() else float("nan")
    check("beats_market_benchmark", np.isfinite(bench) and pnl.mean() > bench and len(clv) > 1 and clv.mean() > 0,
          f"yield {pnl.mean():+.2%} vs market-implied expectation {bench:+.2%}; CLV is the forward benchmark")
    failed = [c["criterion"] for c in checks if not c["passed"]]
    return {"status": "NOT VALIDATED" if failed else "PASSED MINIMUM CRITERIA",
            "note": ("Passing the minimum criteria is not a guarantee of future profit." if not failed else
                     "Until every criterion passes, recommendations are research output and stake suggestions "
                     "are experimental."),
            "checks": checks, "failed": failed, **look}


def strategy_validated(db: Database) -> bool:
    """True only when the paper record of the app's own recommendations (model_value) passes every minimum criterion
    (cheap when the sample is too small). Results of another strategy never count."""
    settled = db.query("SELECT * FROM paper_bets WHERE strategy=? AND status IN ('won','lost') ORDER BY start_time, id",
                       (MODEL_VALUE,))
    if len(settled) < VALIDATION_MIN_BETS:
        return False
    return validation_status(settled, missing_bets(db, MODEL_VALUE))["status"] != "NOT VALIDATED"


AWAITING = "AWAITING VERIFIED RESULT"
AWAITING_AFTER_H = 4.0          # an open bet this long after the start has no verified result yet


def shown_status(row: dict, now: datetime | None = None) -> str:
    """Status for display. The stored status stays 'open' until a real result settles the bet once."""
    if row["status"] != "open":
        return row["status"]
    late = (now or datetime.now(timezone.utc)) - _dt(row["start_time"])
    return AWAITING if late.total_seconds() > AWAITING_AFTER_H * 3600 else "open"


def paper_stats(db: Database, start_bank: float = 100.0, strategy: str = MODEL_VALUE) -> dict:
    rows = db.query("SELECT * FROM paper_bets WHERE strategy=? ORDER BY start_time, id", (strategy,))
    settled = [r for r in rows if r["status"] in ("won", "lost")]
    out = {"track": "PAPER (simulated bets, never placed)", "strategy": strategy, "strategy_name": STRATEGIES[strategy],
           "n_awaiting_result": sum(shown_status(r) == AWAITING for r in rows),
           "n_total": len(rows), "n_open": sum(r["status"] == "open" for r in rows), "n_settled": len(settled),
           "n_void": sum(r["status"] == "void" for r in rows), "chain": verify_chain(db),
           "min_for_stats": MIN_FOR_STATS, "min_for_claims": MIN_BETS_FOR_CLAIMS,
           "validation": validation_status(settled, missing := missing_bets(db, strategy)), "n_missing": missing, "stake_label": EXPERIMENTAL_STAKE}
    if out["validation"]["status"] != "NOT VALIDATED":
        out["stake_label"] = "Stake suggestions follow the risk settings; past paper results do not guarantee profit."
    if len(settled) < MIN_FOR_STATS:
        out["verdict"] = f"Insufficient Data ({len(settled)} settled paper bets < {MIN_FOR_STATS})."
        out["equity"] = []
        return out
    odds = np.array([r["odds_taken"] for r in settled])
    won = np.array([r["status"] == "won" for r in settled])
    p = np.array([r["adjusted_prob"] for r in settled])
    pnl = np.where(won, odds - 1, -1.0)
    weeks = [_week(r["start_time"]) for r in settled]
    lo, hi = block_bootstrap_ci(pnl, weeks)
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
                 "yield_ci_method": "weekly block bootstrap",
                 "win_rate": float(won.mean()), "expected_win_rate": float(p.mean()), "avg_odds": float(odds.mean()),
                 "expected_profit_units": expected_profit, **max_drawdown(pnl, start_bank)},
        "kelly": {"start_bank": start_bank, "end_bank": float(bank),
                  "max_drawdown_pct": float(_mdd_pct([start_bank] + eq_k)), "label": out["stake_label"]},
        "clv": {"n": int(len(clv)), "mean": float(clv.mean()) if len(clv) else None,
                "ci95": list(bootstrap_ci(clv)) if len(clv) > 1 else None,
                "positive_share": float((clv > 0).mean()) if len(clv) else None,
                "definition": "odds taken x de-vigged closing probability - 1 (closing price seen within the "
                              "configured gap before the start)"},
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
        out["verdict"] = "Yield 95% CI is above zero. See the validation criteria before trusting it."
    elif hi < 0:
        out["verdict"] = "Yield 95% CI is below zero: the strategy is losing beyond chance."
    else:
        out["verdict"] = "No statistically significant edge: the 95% CI of the yield includes zero."
    return out


def _mdd_pct(path: list[float]) -> float:
    a = np.asarray(path, dtype=float)
    peak = np.maximum.accumulate(a)
    return float(((peak - a) / peak).max()) if len(a) else 0.0
