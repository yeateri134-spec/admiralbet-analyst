"""Distribution of the exact score of one match, and every goal market derived from it.

Four count models with the same expected goals (lam home, mu away):
  poisson       two independent Poisson counts
  dixon_coles   Poisson with the low-score correction rho
  bivariate     bivariate Poisson: a shared component c raises both counts (positive covariance)
  negbin        two independent negative binomials with dispersion a: variance = m + a*m^2 (a = 0: Poisson)

`implied_rates` goes the other way: the expected goals a complete, de-vigged 1X2 and over/under 2.5 market implies. A
distribution built from them prices markets nobody quotes (other lines, both teams to score, correct score) from the
market's own opinion. It cannot disagree with the market, so it can never show value in 1X2 or over/under 2.5.

All functions work on arrays of matches; matrices have shape (n, G+1, G+1), home goals in the second axis.
"""
from __future__ import annotations

import numpy as np
from scipy.special import gammaln

MAX_GOALS = 10
LINES = (0.5, 1.5, 2.5, 3.5, 4.5, 5.5)
KINDS = ("poisson", "dixon_coles", "bivariate", "negbin")
_K = np.arange(MAX_GOALS + 1)


def _pois(m: np.ndarray) -> np.ndarray:
    m = np.maximum(np.asarray(m, dtype=float), 1e-9)[:, None]
    return np.exp(_K * np.log(m) - m - gammaln(_K + 1))


def _nb(m: np.ndarray, a: float) -> np.ndarray:
    if a <= 1e-9:
        return _pois(m)
    m = np.maximum(np.asarray(m, dtype=float), 1e-9)[:, None]
    r = 1.0 / a
    return np.exp(gammaln(_K + r) - gammaln(r) - gammaln(_K + 1) + r * np.log(r / (r + m)) + _K * np.log(m / (r + m)))


def score_matrices(lam, mu, kind: str = "dixon_coles", param=0.0) -> np.ndarray:
    """param: rho (dixon_coles; one number or one per match), shared component c (bivariate) or dispersion a (negbin).
    Each matrix is normalised to 1 over 0..MAX_GOALS goals per team."""
    lam, mu = np.atleast_1d(np.asarray(lam, dtype=float)), np.atleast_1d(np.asarray(mu, dtype=float))
    if kind == "bivariate":
        c = np.minimum(np.broadcast_to(np.asarray(param, dtype=float), lam.shape), 0.9 * np.minimum(lam, mu))
        c = np.maximum(c, 0.0)
        a, b, s = _pois(lam - c), _pois(mu - c), _pois(np.maximum(c, 1e-9))
        M = np.zeros((len(lam), MAX_GOALS + 1, MAX_GOALS + 1))
        for k in range(5):                           # the shared component is small: more than 4 has no weight
            M[:, k:, k:] += s[:, k, None, None] * a[:, : MAX_GOALS + 1 - k, None] * b[:, None, : MAX_GOALS + 1 - k]
    elif kind == "negbin":
        M = _nb(lam, float(param))[:, :, None] * _nb(mu, float(param))[:, None, :]
    elif kind in ("poisson", "dixon_coles"):
        M = _pois(lam)[:, :, None] * _pois(mu)[:, None, :]
        if kind == "dixon_coles":
            r = np.broadcast_to(np.asarray(param, dtype=float), lam.shape)
            M[:, 0, 0] *= np.maximum(1 - lam * mu * r, 1e-10)
            M[:, 0, 1] *= np.maximum(1 + lam * r, 1e-10)
            M[:, 1, 0] *= np.maximum(1 + mu * r, 1e-10)
            M[:, 1, 1] *= np.maximum(1 - r, 1e-10)
    else:
        raise ValueError(f"unknown score distribution {kind!r}")
    return M / M.sum(axis=(1, 2), keepdims=True)


_H, _A = np.meshgrid(_K, _K, indexing="ij")


def p_1x2(M: np.ndarray) -> np.ndarray:
    return np.stack([M[:, _H > _A].sum(1), M[:, _H == _A].sum(1), M[:, _H < _A].sum(1)], 1)


def p_over(M: np.ndarray, line: float) -> np.ndarray:
    return M[:, (_H + _A) > line].sum(1)


def p_btts(M: np.ndarray) -> np.ndarray:
    return M[:, 1:, 1:].sum(axis=(1, 2))


def p_exact(M: np.ndarray, hg, ag) -> np.ndarray:
    """Probability of the given score; scores above MAX_GOALS are counted in the last row/column."""
    h, a = np.minimum(np.asarray(hg, dtype=int), MAX_GOALS), np.minimum(np.asarray(ag, dtype=int), MAX_GOALS)
    return M[np.arange(len(M)), h, a]


def top_scores(m: np.ndarray, n: int = 6) -> list[dict]:
    """The n most likely exact scores of one matrix."""
    ix = np.argsort(m, axis=None)[::-1][:n]
    return [{"score": f"{i // m.shape[1]}-{i % m.shape[1]}", "prob": float(m.flat[i])} for i in ix]


def simulate(m: np.ndarray, n: int = 100_000, seed: int = 7) -> np.ndarray:
    """n simulated scores (n, 2) from one matrix; used for tickets and as a check of the exact sums."""
    ix = np.random.default_rng(seed).choice(m.size, size=n, p=m.ravel() / m.sum())
    return np.stack([ix // m.shape[1], ix % m.shape[1]], 1)


def implied_rates(p1x2, over25, rho: float | None = -0.05, iters: int = 40) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(lam, mu, rho, error) of the Dixon-Coles distribution that reproduces the market. p1x2: (n, 3) fair probabilities,
    over25: fair P(over 2.5). rho fixed: home-minus-away and over are matched. rho=None: rho is solved as well so that the
    draw is matched too (kept inside [-0.25, 0.25]). error = largest absolute difference to the four market
    probabilities. Newton steps with a numerical Jacobian, all matches at once."""
    P, o = np.atleast_2d(np.asarray(p1x2, dtype=float)), np.atleast_1d(np.asarray(over25, dtype=float))
    n, free = len(P), rho is None
    x = np.stack([np.log(1.35) + 0.9 * (P[:, 0] - P[:, 2]), np.log(1.35) - 0.9 * (P[:, 0] - P[:, 2]),
                  np.full(n, -0.05 if free else rho)], 1)
    k = 3 if free else 2
    target = np.stack([P[:, 0] - P[:, 2], o, P[:, 1]], 1)[:, :k]

    def f(z):
        M = score_matrices(np.exp(z[:, 0]), np.exp(z[:, 1]), "dixon_coles", z[:, 2])
        q = p_1x2(M)
        return np.stack([q[:, 0] - q[:, 2], p_over(M, 2.5), q[:, 1]], 1)[:, :k]

    for _ in range(iters):
        r = f(x) - target
        if np.nanmax(np.abs(r)) < 1e-9:
            break
        J = np.zeros((n, k, k))
        for j in range(k):
            y = x.copy()
            y[:, j] += 1e-5
            J[:, :, j] = (f(y) - f(x)) / 1e-5
        ok = np.isfinite(J).all(axis=(1, 2)) & np.isfinite(r).all(1)
        step = np.zeros((n, k))
        step[ok] = np.linalg.solve(J[ok] + 1e-9 * np.eye(k), r[ok][:, :, None])[:, :, 0]
        x[:, :k] -= np.clip(step, -0.5, 0.5) if not free else np.clip(step, [-0.5, -0.5, -0.05], [0.5, 0.5, 0.05])
        x[:, :2] = np.clip(x[:, :2], np.log(0.05), np.log(8.0))
        x[:, 2] = np.clip(x[:, 2], -0.25, 0.25)
    lam, mu = np.exp(x[:, 0]), np.exp(x[:, 1])
    M = score_matrices(lam, mu, "dixon_coles", x[:, 2])
    err = np.maximum(np.abs(p_1x2(M) - P).max(1), np.abs(p_over(M, 2.5) - o))
    bad = ~np.isfinite(P).all(1) | ~np.isfinite(o)
    lam, mu = np.where(bad, np.nan, lam), np.where(bad, np.nan, mu)
    return lam, mu, x[:, 2], np.where(bad, np.nan, err)


def selection_mask(market: str, selection: str, line: float | None = None) -> np.ndarray:
    """Scores (0..MAX_GOALS each) at which a selection wins. Used for the joint probability of two selections of one
    match: they are never multiplied, the scores that satisfy both are summed."""
    if market == "1X2":
        return {"1": _H > _A, "X": _H == _A, "2": _H < _A}[selection]
    if market == "DC":
        return {"1X": _H >= _A, "X2": _H <= _A, "12": _H != _A}[selection]
    if market == "OU":
        if line is None or float(line) == int(line):
            raise ValueError("only half-goal lines have no push")
        return (_H + _A) > line if selection == "O" else (_H + _A) < line
    if market == "BTTS":
        b = (_H > 0) & (_A > 0)
        return b if selection == "Y" else ~b
    raise ValueError(f"market {market!r} is not derived from the score")
