"""Monte Carlo simulation utilities.

* ticket_win_probability: joint probability that all legs win when legs may be
  correlated (Gaussian copula). With zero correlation it converges to the
  product of probabilities; with positive correlation the joint probability is
  higher, with negative lower - so the naive product is NOT used for correlated legs.
* bankroll_paths: distribution of bankroll outcomes for a betting plan, used to
  show drawdown risk.
"""
from __future__ import annotations

import numpy as np
from scipy.stats import norm


def nearest_psd(c: np.ndarray) -> np.ndarray:
    w, v = np.linalg.eigh((c + c.T) / 2)
    w = np.clip(w, 1e-8, None)
    out = v @ np.diag(w) @ v.T
    d = np.sqrt(np.diag(out))
    return out / np.outer(d, d)


def ticket_win_probability(probs: list[float], corr: np.ndarray | None = None, n: int = 200_000,
                           seed: int = 7) -> dict:
    p = np.asarray(probs, dtype=float)
    k = len(p)
    if corr is None or np.allclose(corr, np.eye(k)):
        joint = float(np.prod(p))
        return {"p_all": joint, "method": "independent-product", "se": 0.0}
    rng = np.random.default_rng(seed)
    L = np.linalg.cholesky(nearest_psd(np.asarray(corr, dtype=float)))
    z = rng.standard_normal((n, k)) @ L.T
    wins = z < norm.ppf(p)            # leg i wins with marginal prob p_i
    all_win = wins.all(axis=1)
    pa = float(all_win.mean())
    return {"p_all": pa, "method": "gaussian-copula-monte-carlo", "se": float(np.sqrt(pa * (1 - pa) / n)),
            "n_sims": n}


def bankroll_paths(bets: list[tuple[float, float, float]], bankroll: float, n_paths: int = 5000,
                   seed: int = 11) -> dict:
    """bets: list of (stake, decimal_odds, win_prob), assumed independent, settled sequentially."""
    rng = np.random.default_rng(seed)
    if not bets:
        return {"n_bets": 0}
    stakes = np.array([b[0] for b in bets])
    odds = np.array([b[1] for b in bets])
    pw = np.array([b[2] for b in bets])
    wins = rng.random((n_paths, len(bets))) < pw
    pnl = np.where(wins, stakes * (odds - 1), -stakes)
    paths = bankroll + np.cumsum(pnl, axis=1)
    final = paths[:, -1]
    peak = np.maximum.accumulate(np.concatenate([np.full((n_paths, 1), bankroll), paths], axis=1), axis=1)[:, 1:]
    max_dd = ((peak - paths) / peak).max(axis=1)
    return {"n_bets": len(bets), "expected_final": float(final.mean()),
            "p_loss": float((final < bankroll).mean()),
            "final_p5": float(np.percentile(final, 5)), "final_p50": float(np.percentile(final, 50)),
            "final_p95": float(np.percentile(final, 95)),
            "max_drawdown_p50": float(np.percentile(max_dd, 50)), "max_drawdown_p95": float(np.percentile(max_dd, 95))}
