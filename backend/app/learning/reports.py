"""Tracking of the system's own pre-match predictions (TRACKED: the last pre-match state of every evaluated
selection, flat 1 unit, never money) and error-pattern detection. Not mixed with paper bets (learning.paper),
user bets (risk_management) or backtests."""
from __future__ import annotations

import math

import numpy as np

from ..backtesting.metrics import (MIN_BETS_FOR_CLAIMS, betting_summary, brier_binary, calibration_report,
                                   log_loss_binary)
from ..db import Database
from .closing import DEFAULT_MAX_GAP_MINUTES, closing_line

MIN_DISPLAY_N = 30
INSUFFICIENT = "Insufficient Data"


def _bucket_odds(o: float) -> str:
    for lo, hi in ((1.0, 1.5), (1.5, 2.0), (2.0, 2.5), (2.5, 3.5), (3.5, 100)):
        if lo <= o < hi:
            return f"{lo:.1f}-{hi:.1f}" if hi < 100 else f"{lo:.1f}+"
    return "?"


def _bucket_conf(c: float) -> str:
    return "<60" if c < 60 else "60-70" if c < 70 else "70-80" if c < 80 else "80+"


# What counts in a record or a calibration: no selection on a test price, and a match stored twice counts once (the row that
# was analysed last before the start, odds_quality.mark_duplicates).
COUNTS = """IFNULL(json_extract(details_json, '$.price.status'), '') <> 'SIMULATED' AND NOT EXISTS (
    SELECT 1 FROM events a JOIN events b ON b.id=a.duplicate_of OR b.duplicate_of=a.duplicate_of JOIN predictions q ON q.event_id=b.id
    WHERE a.id=predictions.event_id AND a.duplicate_of IS NOT NULL AND q.market=predictions.market AND q.selection=predictions.selection
    AND IFNULL(q.line,-999)=IFNULL(predictions.line,-999) AND (b.duplicate_of IS NULL OR b.id<a.id))"""


def performance(db: Database) -> dict:
    total = db.one(f"SELECT COUNT(*) n FROM predictions WHERE {COUNTS}")["n"]
    q_total = db.one(f"SELECT COUNT(*) n FROM predictions WHERE qualified=1 AND {COUNTS}")["n"]
    settled = db.query(f"SELECT * FROM predictions WHERE qualified=1 AND won IS NOT NULL AND {COUNTS} ORDER BY start_time")
    out: dict = {"track": "TRACKED (last pre-match state of the system's selections; flat 1 unit; not money)",
                 "total_predictions": total, "qualified_predictions": q_total, "settled_qualified": len(settled)}
    if len(settled) < MIN_DISPLAY_N:
        out.update({"status": INSUFFICIENT, "win_rate": INSUFFICIENT, "roi": INSUFFICIENT, "yield": INSUFFICIENT,
                    "note": f"Need at least {MIN_DISPLAY_N} settled qualified predictions before showing rates "
                            f"(and {MIN_BETS_FOR_CLAIMS}+ before any claim about profitability)."})
    else:
        gap = float(db.get_settings().get("settlement.max_closing_gap_minutes", DEFAULT_MAX_GAP_MINUTES))
        bets = []
        for p in settled:
            cl = closing_line(db, p["event_id"], p["market"], p["selection"], p["line"], p["start_time"], gap)
            bets.append({"stake": 1.0, "odds": p["odds"], "won": bool(p["won"]), "p": p["adjusted_prob"],
                         "clv": None if cl["fair_prob"] is None else p["odds"] * cl["fair_prob"] - 1.0})
        s = betting_summary(bets)
        p = np.array([b["p"] for b in bets])
        y = np.array([b["won"] for b in bets], dtype=float)
        out.update({"status": "ok", "summary": s, "win_rate": s["win_rate"], "roi": s["roi_on_start_bank"],
                    "yield": s["yield"], "brier": brier_binary(p, y), "log_loss": log_loss_binary(p, y),
                    "calibration": calibration_report(p, y, bins=5)})
    # model calibration over ALL settled predictions (every evaluated selection), not only bets
    allp = db.query(f"SELECT model_prob, adjusted_prob, won FROM predictions WHERE won IS NOT NULL AND {COUNTS}")
    if len(allp) >= MIN_DISPLAY_N:
        pm = np.array([r["model_prob"] for r in allp])
        y = np.array([r["won"] for r in allp], dtype=float)
        out["model_calibration_all_selections"] = {**calibration_report(pm, y), "brier": brier_binary(pm, y),
                                                   "log_loss": log_loss_binary(pm, y)}
    else:
        out["model_calibration_all_selections"] = INSUFFICIENT
    out["recent_results"] = db.query(
        "SELECT event_label, market, selection, line, odds, adjusted_prob, result, closing_odds, start_time "
        f"FROM predictions WHERE qualified=1 AND result IS NOT NULL AND {COUNTS} ORDER BY start_time DESC LIMIT 20")
    ep = error_patterns(db, with_tests=True)
    out["error_patterns"] = ep["findings"]
    out["error_patterns_tests"] = {k: ep[k] for k in ("n_tested", "fdr", "method")}
    out["tickets"] = db.query("SELECT category, COUNT(*) n, SUM(result='won') won, SUM(result='lost') lost "
                              "FROM tickets WHERE result IS NOT NULL GROUP BY category")
    return out


def benjamini_hochberg(p: list[float]) -> list[float]:
    """Benjamini-Hochberg q-values (false discovery rate) for a list of p-values."""
    m = len(p)
    order = sorted(range(m), key=lambda i: p[i])
    q = [0.0] * m
    prev = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        prev = min(prev, p[i] * m / rank)
        q[i] = prev
    return q


def error_patterns(db: Database, min_n: int = 20, fdr: float = 0.05, with_tests: bool = False):
    """Buckets (market, sport, league, odds band, confidence band) where the realised hit rate differs from the
    predicted probability. Every bucket with at least min_n settled predictions is tested (two-sided z-test of
    wins vs the sum of predicted probabilities), and the p-values of ALL tested buckets are corrected together
    with Benjamini-Hochberg (audit M4): a bucket is reported only if its q-value <= fdr. Without the correction,
    ~5% of buckets would be flagged by chance alone.

    Returns the findings; with_tests=True returns {"findings", "n_tested", "fdr", "method"}."""
    from scipy.stats import norm
    rows = db.query(f"SELECT * FROM predictions WHERE won IS NOT NULL AND {COUNTS}")
    dims = {"market": lambda r: r["market"] + ("" if r["line"] is None else f" {r['line']}"),
            "sport": lambda r: r["sport"], "league": lambda r: r["league"] or "?",
            "odds_band": lambda r: _bucket_odds(r["odds"]), "confidence_band": lambda r: _bucket_conf(r["confidence"])}
    tested = []
    for dim, fn in dims.items():
        groups: dict[str, list] = {}
        for r in rows:
            groups.setdefault(fn(r), []).append(r)
        for key, g in groups.items():
            if len(g) < min_n:
                continue
            p = np.array([r["model_prob"] for r in g])
            y = np.array([r["won"] for r in g], dtype=float)
            sd = math.sqrt(float(np.sum(p * (1 - p))))
            z = (y.sum() - p.sum()) / sd if sd > 0 else 0.0
            tested.append({"dimension": dim, "bucket": key, "n": len(g), "predicted_rate": float(p.mean()),
                           "actual_rate": float(y.mean()), "z": round(z, 2), "p_value": float(2 * norm.sf(abs(z)))})
    q = benjamini_hochberg([t["p_value"] for t in tested]) if tested else []
    found = []
    for t, qv in zip(tested, q):
        t["q_value"] = float(qv)
        if qv <= fdr:
            found.append({**t, "finding": ("Model OVERestimates" if t["z"] < 0 else "Model UNDERestimates")
                          + f" {t['dimension']}={t['bucket']}: predicted {t['predicted_rate']:.1%}, actual "
                            f"{t['actual_rate']:.1%} (n={t['n']}, q={qv:.3f} after correcting for {len(tested)} "
                            "segments). Review before trusting this segment; do not retrain on this alone."})
    found.sort(key=lambda f: f["z"])
    if with_tests:
        return {"findings": found, "n_tested": len(tested), "fdr": fdr,
                "method": "two-sided z-test per segment, Benjamini-Hochberg across all tested segments"}
    return found
