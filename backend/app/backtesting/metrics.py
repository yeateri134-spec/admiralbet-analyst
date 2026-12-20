"""Evaluation metrics for probabilistic forecasts and betting results."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from ..probability_engine.calibration import expected_calibration_error, reliability_table

EPS = 1e-12
MIN_BETS_FOR_CLAIMS = 500


def log_loss_multi(P: np.ndarray, y: np.ndarray) -> float:
    """P: (n,k) probabilities, y: (n,) integer labels."""
    P = np.clip(np.asarray(P, dtype=float), EPS, 1)
    return float(-np.mean(np.log(P[np.arange(len(y)), np.asarray(y, dtype=int)])))


def brier_multi(P: np.ndarray, y: np.ndarray) -> float:
    P = np.asarray(P, dtype=float)
    Y = np.zeros_like(P)
    Y[np.arange(len(y)), np.asarray(y, dtype=int)] = 1
    return float(np.mean(np.sum((P - Y) ** 2, axis=1)))


def log_loss_binary(p: np.ndarray, y: np.ndarray) -> float:
    p = np.clip(np.asarray(p, dtype=float), EPS, 1 - EPS)
    y = np.asarray(y, dtype=float)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def brier_binary(p: np.ndarray, y: np.ndarray) -> float:
    return float(np.mean((np.asarray(p, dtype=float) - np.asarray(y, dtype=float)) ** 2))


def max_drawdown(pnl: np.ndarray, start_bank: float) -> dict:
    bank = start_bank + np.cumsum(np.asarray(pnl, dtype=float))
    curve = np.concatenate([[start_bank], bank])
    peak = np.maximum.accumulate(curve)
    dd = peak - curve
    i = int(np.argmax(dd))
    return {"max_drawdown_units": float(dd.max()), "max_drawdown_pct": float((dd / peak)[i]) if peak[i] > 0 else 0.0}


def bootstrap_ci(x: np.ndarray, n_boot: int = 2000, seed: int = 0, stat=np.mean) -> tuple[float, float]:
    x = np.asarray(x, dtype=float)
    if len(x) < 2:
        return (float("nan"), float("nan"))
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(x), (n_boot, len(x)))
    s = stat(x[idx], axis=1)
    return float(np.percentile(s, 2.5)), float(np.percentile(s, 97.5))


def block_bootstrap_ci(x, blocks, n_boot: int = 2000, seed: int = 0) -> tuple[float, float]:
    """95% interval of the mean when observations come in dependent blocks (bets of the same week share
    information: the same rounds, the same model version). Resamples whole blocks, not single bets."""
    x = np.asarray(x, dtype=float)
    blocks = np.asarray(blocks)
    if len(x) < 2:
        return (float("nan"), float("nan"))
    groups = [np.flatnonzero(blocks == g) for g in np.unique(blocks)]
    if len(groups) < 2:
        return bootstrap_ci(x, n_boot=n_boot, seed=seed)
    rng = np.random.default_rng(seed)
    means = np.empty(n_boot)
    for i in range(n_boot):
        pick = rng.integers(0, len(groups), len(groups))
        means[i] = x[np.concatenate([groups[g] for g in pick])].mean()
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def betting_summary(bets: list[dict], start_bank: float = 100.0) -> dict:
    """bets: dicts with stake, odds, won (bool), clv (optional), p (optional)."""
    if not bets:
        return {"n_bets": 0, "verdict": "No bets placed by the strategy in this period."}
    stake = np.array([b["stake"] for b in bets], dtype=float)
    odds = np.array([b["odds"] for b in bets], dtype=float)
    won = np.array([b["won"] for b in bets], dtype=bool)
    pnl = np.where(won, stake * (odds - 1), -stake)
    per_unit = pnl / stake
    profit = float(pnl.sum())
    turnover = float(stake.sum())
    lo, hi = bootstrap_ci(per_unit)
    clv = np.array([b["clv"] for b in bets if b.get("clv") is not None and not math.isnan(b["clv"])])
    clv_lo, clv_hi = bootstrap_ci(clv) if len(clv) > 1 else (float("nan"), float("nan"))
    out = {
        "n_bets": len(bets), "wins": int(won.sum()), "win_rate": float(won.mean()),
        "avg_odds": float(odds.mean()), "profit_units": profit, "turnover_units": turnover,
        "yield": profit / turnover, "roi_on_start_bank": profit / start_bank,
        "yield_ci95": [lo, hi], **max_drawdown(pnl, start_bank),
        "clv_mean": float(clv.mean()) if len(clv) else None, "clv_ci95": [clv_lo, clv_hi] if len(clv) else None,
        "clv_positive_share": float((clv > 0).mean()) if len(clv) else None,
        "expected_win_rate": float(np.mean([b["p"] for b in bets])) if all("p" in b for b in bets) else None,
    }
    if len(bets) < MIN_BETS_FOR_CLAIMS:
        out["verdict"] = (f"INSUFFICIENT SAMPLE ({len(bets)} bets < {MIN_BETS_FOR_CLAIMS}). "
                          "Results are not evidence of profitability.")
    elif lo > 0:
        out["verdict"] = "Yield 95% CI above zero on this sample (still not a guarantee of future profit)."
    elif hi < 0:
        out["verdict"] = "Yield 95% CI below zero: strategy loses money on this sample."
    else:
        out["verdict"] = "Yield not statistically distinguishable from zero."
    return out


def calibration_report(p: np.ndarray, y: np.ndarray, bins: int = 10) -> dict:
    return {"ece": expected_calibration_error(p, y, bins), "table": reliability_table(p, y, bins),
            "n": int(len(p))}


def optimal_blend_weight(p_model: np.ndarray, p_market: np.ndarray, y: np.ndarray,
                         grid: np.ndarray | None = None) -> dict:
    """Weight w in [0,1] minimising log loss of w*model + (1-w)*market (binary, one-vs-rest).
    w ~ 0 means the model adds nothing beyond the market price."""
    grid = np.linspace(0, 1, 41) if grid is None else grid
    losses = [log_loss_binary(w * p_model + (1 - w) * p_market, y) for w in grid]
    i = int(np.argmin(losses))
    return {"w": float(grid[i]), "logloss_at_w": float(losses[i]), "logloss_market": float(losses[0]),
            "logloss_model": float(losses[-1])}


def _blend_ll(Pm: np.ndarray, Pk: np.ndarray, y: np.ndarray, w: float) -> float:
    P = w * Pm + (1 - w) * Pk
    if P.ndim == 1:
        return log_loss_binary(P, y)
    return float(-np.mean(np.log(np.clip(P[np.arange(len(y)), y], 1e-12, 1))))


def blend_evidence(p_model: np.ndarray, p_market: np.ndarray, y: np.ndarray, dates=None,
                   n_boot: int = 300, seed: int = 7) -> dict:
    """Model-vs-market blend weight with uncertainty.

    * multiclass when p_model is (n, k) and y holds class indices (1X2), binary otherwise
    * w is chosen on a grid in [0, 1]; its 95% interval comes from a weekly block bootstrap
      (matches of the same week share information) re-optimising w in every resample
    * significant = lower bound of w > 0, i.e. the model adds information beyond the de-vigged
      market price with ~95% confidence. Production only uses w when this holds.
    """
    Pm, Pk, y = np.asarray(p_model, float), np.asarray(p_market, float), np.asarray(y)
    grid = np.linspace(0, 1, 41)

    def best(ix):
        losses = [_blend_ll(Pm[ix], Pk[ix], y[ix], w) for w in grid]
        i = int(np.argmin(losses))
        return grid[i], losses

    allix = np.arange(len(y))
    w, losses = best(allix)
    base = {"w": float(w), "logloss_at_w": float(min(losses)), "logloss_market": float(losses[0]),
            "logloss_model": float(losses[-1]), "method": "multiclass" if Pm.ndim == 2 else "binary"}
    if n_boot <= 0:
        return base
    if dates is not None:
        wk = pd.to_datetime(pd.Series(dates)).dt.to_period("W").astype(str).to_numpy()
        groups = [np.flatnonzero(wk == g) for g in np.unique(wk)]
    else:
        groups = [np.array([i]) for i in allix]
    rng = np.random.default_rng(seed)
    ws = []
    for _ in range(n_boot):
        pick = rng.integers(0, len(groups), len(groups))
        ws.append(best(np.concatenate([groups[g] for g in pick]))[0])
    lo, hi = np.percentile(ws, [2.5, 97.5])
    return {**base, "w_ci95": [float(lo), float(hi)], "significant": bool(lo > 0), "n_boot": n_boot}
