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
from scipy.optimize import brentq
from scipy.stats import multivariate_normal, norm


def nearest_psd(c: np.ndarray) -> np.ndarray:
    w, v = np.linalg.eigh((c + c.T) / 2)
    w = np.clip(w, 1e-8, None)
    out = v @ np.diag(w) @ v.T
    d = np.sqrt(np.diag(out))
    return out / np.outer(d, d)


def ticket_win_probability(probs: list[float], corr: np.ndarray | None = None, n: int = 200_000,
                           seed: int = 7, method: str = "genz") -> dict:
    """P(all legs win). Independent legs: the product. Correlated legs: Gaussian copula, i.e. the orthant
    probability of a multivariate normal, by default with Genz's numerical integration (deterministic for a fixed
    seed, error ~1e-6); method="mc" uses plain Monte Carlo instead."""
    p = np.asarray(probs, dtype=float)
    k = len(p)
    if corr is None or np.allclose(corr, np.eye(k)):
        joint = float(np.prod(p))
        return {"p_all": joint, "method": "independent-product", "se": 0.0}
    C = nearest_psd(np.asarray(corr, dtype=float))
    if method == "genz":
        mvn = multivariate_normal(mean=np.zeros(k), cov=C, abseps=1e-6, releps=1e-6)
        v = float(mvn.cdf(norm.ppf(p), rng=np.random.default_rng(seed)))
        return {"p_all": min(max(v, 0.0), 1.0), "method": "gaussian-copula-genz", "se": 1e-6}
    rng = np.random.default_rng(seed)
    L = np.linalg.cholesky(C)
    z = rng.standard_normal((n, k)) @ L.T
    wins = z < norm.ppf(p)            # leg i wins with marginal prob p_i
    all_win = wins.all(axis=1)
    pa = float(all_win.mean())
    return {"p_all": pa, "method": "gaussian-copula-monte-carlo", "se": float(np.sqrt(pa * (1 - pa) / n)),
            "n_sims": n}


def latent_correlation(phi: float, pa: float, pb: float) -> float:
    """Gaussian-copula correlation that gives two binary outcomes (win probabilities pa, pb) the outcome
    correlation phi: solves P(both win) = pa*pb + phi*sqrt(pa(1-pa)pb(1-pb)). Clipped to the attainable range."""
    if phi == 0:
        return 0.0
    target = pa * pb + phi * np.sqrt(pa * (1 - pa) * pb * (1 - pb))
    za, zb = norm.ppf(pa), norm.ppf(pb)

    def joint(r):
        return float(multivariate_normal(mean=[0, 0], cov=[[1, r], [r, 1]]).cdf([za, zb]))
    lo, hi = -0.99, 0.99
    if target <= joint(lo):
        return lo
    if target >= joint(hi):
        return hi
    return float(brentq(lambda r: joint(r) - target, lo, hi, xtol=1e-7))


def bankroll_paths(bets: list[tuple[float, float, float]], bankroll: float, n_paths: int = 5000,
                   seed: int = 11, block: int = 1, rho: float = 0.0) -> dict:
    """bets: list of (stake, decimal_odds, win_prob), settled one after the other. rho > 0: the bets of one block (for example
    one week of `block` bets) share a common factor (one-factor Gaussian copula); blocks are independent. The caller states
    which assumption was used: with rho = 0 the bets are independent, which hides losses that come together."""
    rng = np.random.default_rng(seed)
    if not bets:
        return {"n_bets": 0}
    stakes = np.array([b[0] for b in bets])
    odds = np.array([b[1] for b in bets])
    pw = np.array([b[2] for b in bets])
    if rho > 0 and block > 1:
        common = np.repeat(rng.standard_normal((n_paths, -(-len(bets) // block))), block, axis=1)[:, :len(bets)]
        wins = np.sqrt(rho) * common + np.sqrt(1 - rho) * rng.standard_normal((n_paths, len(bets))) < norm.ppf(pw)
    else:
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
