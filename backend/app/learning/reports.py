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


def performance(db: Database) -> dict:
    total = db.one("SELECT COUNT(*) n FROM predictions")["n"]
    q_total = db.one("SELECT COUNT(*) n FROM predictions WHERE qualified=1")["n"]
    settled = db.query("SELECT * FROM predictions WHERE qualified=1 AND won IS NOT NULL ORDER BY start_time")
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
    allp = db.query("SELECT model_prob, adjusted_prob, won FROM predictions WHERE won IS NOT NULL")
    if len(allp) >= MIN_DISPLAY_N:
        pm = np.array([r["model_prob"] for r in allp])
        y = np.array([r["won"] for r in allp], dtype=float)
        out["model_calibration_all_selections"] = {**calibration_report(pm, y), "brier": brier_binary(pm, y),
                                                   "log_loss": log_loss_binary(pm, y)}
    else:
        out["model_calibration_all_selections"] = INSUFFICIENT
    out["recent_results"] = db.query(
        "SELECT event_label, market, selection, line, odds, adjusted_prob, result, closing_odds, start_time "
        "FROM predictions WHERE qualified=1 AND result IS NOT NULL ORDER BY start_time DESC LIMIT 20")
    out["error_patterns"] = error_patterns(db)
    out["tickets"] = db.query("SELECT category, COUNT(*) n, SUM(result='won') won, SUM(result='lost') lost "
                              "FROM tickets WHERE result IS NOT NULL GROUP BY category")
    return out


def error_patterns(db: Database, min_n: int = 20, z_threshold: float = 2.0) -> list[dict]:
    """Buckets where realised hit rate is significantly below the predicted probability."""
    rows = db.query("SELECT * FROM predictions WHERE won IS NOT NULL")
    dims = {"market": lambda r: r["market"] + ("" if r["line"] is None else f" {r['line']}"),
            "sport": lambda r: r["sport"], "league": lambda r: r["league"] or "?",
            "odds_band": lambda r: _bucket_odds(r["odds"]), "confidence_band": lambda r: _bucket_conf(r["confidence"])}
    found = []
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
            if abs(z) >= z_threshold:
                found.append({"dimension": dim, "bucket": key, "n": len(g), "predicted_rate": float(p.mean()),
                              "actual_rate": float(y.mean()), "z": round(z, 2),
                              "finding": ("Model OVERestimates" if z < 0 else "Model UNDERestimates")
                                         + f" {dim}={key}: predicted {p.mean():.1%}, actual {y.mean():.1%} (n={len(g)})."
                                         + " Review before trusting this segment; do not retrain on this alone."})
    return sorted(found, key=lambda f: f["z"])
