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


def _block_groups(blocks) -> list[np.ndarray]:
    blocks = np.asarray(blocks)
    return [np.flatnonzero(blocks == g) for g in np.unique(blocks)]


def block_bootstrap_means(x, blocks, n_boot: int = 2000, seed: int = 0) -> np.ndarray:
    """Bootstrap distribution of the mean of x when observations come in dependent blocks: whole blocks are
    resampled, never single observations. With fewer than two blocks it falls back to the iid bootstrap."""
    x = np.asarray(x, dtype=float)
    rng = np.random.default_rng(seed)
    groups = _block_groups(blocks)
    if len(groups) < 2:
        idx = rng.integers(0, len(x), (n_boot, len(x)))
        return x[idx].mean(axis=1)
    sums = np.array([x[g].sum() for g in groups])
    cnt = np.array([len(g) for g in groups], dtype=float)
    pick = rng.integers(0, len(groups), (n_boot, len(groups)))
    return sums[pick].sum(axis=1) / cnt[pick].sum(axis=1)


def block_bootstrap_ci(x, blocks, n_boot: int = 2000, seed: int = 0) -> tuple[float, float]:
    """95% interval of the mean when observations come in dependent blocks (bets of the same week share
    information: the same rounds, the same model version). Resamples whole blocks, not single bets."""
    x = np.asarray(x, dtype=float)
    if len(x) < 2:
        return (float("nan"), float("nan"))
    if len(_block_groups(blocks)) < 2:
        return bootstrap_ci(x, n_boot=n_boot, seed=seed)
    m = block_bootstrap_means(x, blocks, n_boot=n_boot, seed=seed)
    return float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))


def bootstrap_p_value(means: np.ndarray, observed: float) -> float:
    """One-sided p-value for H0: true mean <= 0, from a bootstrap distribution of the mean. The distribution is
    re-centred at 0 (null) and p = share of null means >= the observed mean, with the +1 correction so that p is
    never exactly 0 with a finite number of resamples."""
    m = np.asarray(means, dtype=float)
    null = m - m.mean()
    return float((np.sum(null >= observed) + 1) / (len(null) + 1))


def paired_difference(d, blocks, n_boot: int = 2000, seed: int = 0) -> dict:
    """Mean of paired differences (e.g. per-match log loss of method A minus method B on the same matches)
    with a block-bootstrap 95% interval and a two-sided p-value."""
    d = np.asarray(d, dtype=float)
    m = block_bootstrap_means(d, blocks, n_boot=n_boot, seed=seed)
    lo, hi = np.percentile(m, [2.5, 97.5])
    null = m - m.mean()
    p2 = float((np.sum(np.abs(null) >= abs(d.mean())) + 1) / (len(null) + 1))
    return {"mean": float(d.mean()), "ci95": [float(lo), float(hi)], "p_two_sided": p2, "n": int(len(d)),
            "n_blocks": len(_block_groups(blocks))}


def _week_of(d) -> str:
    return str(pd.Timestamp(str(d)[:10]).to_period("W"))


def betting_summary(bets: list[dict], start_bank: float = 100.0, benchmark_key: str = "clv") -> dict:
    """bets: dicts with stake, odds, won (bool) and optionally a price benchmark (key `benchmark_key`, "clv" by
    default), p (probability used for the decision) and date. The benchmark is summarised under
    `<benchmark_key>_mean/_ci95/_positive_share`; a benchmark that is not a verified closing price must use its own
    key (e.g. tennis "edge_vs_pinnacle") so it is never reported as CLV. With dates on every bet the yield and
    benchmark intervals and the yield p-value use a weekly block bootstrap (bets of the same week are not
    independent); otherwise an iid bootstrap, and the method is reported."""
    if not bets:
        return {"n_bets": 0, "verdict": "No bets placed by the strategy in this period."}
    stake = np.array([b["stake"] for b in bets], dtype=float)
    odds = np.array([b["odds"] for b in bets], dtype=float)
    won = np.array([b["won"] for b in bets], dtype=bool)
    pnl = np.where(won, stake * (odds - 1), -stake)
    per_unit = pnl / stake
    profit = float(pnl.sum())
    turnover = float(stake.sum())
    dated = all(b.get("date") for b in bets)
    blocks = [_week_of(b["date"]) for b in bets] if dated else list(range(len(bets)))
    ci_method = "weekly block bootstrap" if dated else "iid bootstrap (no dates)"
    if len(bets) > 1:
        means = block_bootstrap_means(per_unit, blocks)
        lo, hi = (float(v) for v in np.percentile(means, [2.5, 97.5]))
        p_val = bootstrap_p_value(means, float(per_unit.mean()))
    else:
        lo = hi = p_val = float("nan")
    has_clv = [b.get(benchmark_key) is not None and not math.isnan(b[benchmark_key]) for b in bets]
    clv = np.array([b[benchmark_key] for b, h in zip(bets, has_clv) if h])
    clv_lo, clv_hi = (block_bootstrap_ci(clv, [blk for blk, h in zip(blocks, has_clv) if h])
                      if len(clv) > 1 else (float("nan"), float("nan")))
    gross_win = float(pnl[pnl > 0].sum())
    gross_loss = float(-pnl[pnl < 0].sum())
    with_p = all(b.get("p") is not None for b in bets)
    out = {
        "n_bets": len(bets), "wins": int(won.sum()), "win_rate": float(won.mean()),
        "avg_odds": float(odds.mean()), "profit_units": profit, "turnover_units": turnover,
        "yield": profit / turnover, "roi_on_start_bank": profit / start_bank,
        "yield_ci95": [lo, hi], "yield_ci_method": ci_method,
        "yield_p_value": p_val,
        "yield_p_value_note": "one-sided, H0: true yield <= 0; a small p on one sample is not a guarantee",
        "profit_factor": (gross_win / gross_loss) if gross_loss > 0 else None,
        "avg_edge": float(np.mean([b["p"] * b["odds"] - 1 for b in bets])) if with_p else None,
        "avg_edge_note": "mean expected value at the decision probability (an estimate, not a result)",
        **max_drawdown(pnl, start_bank),
        f"{benchmark_key}_mean": float(clv.mean()) if len(clv) else None,
        f"{benchmark_key}_ci95": [clv_lo, clv_hi] if len(clv) else None,
        f"{benchmark_key}_positive_share": float((clv > 0).mean()) if len(clv) else None,
        "expected_win_rate": float(np.mean([b["p"] for b in bets])) if with_p else None,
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
