"""Removing the bookmaker margin ("de-vigging") to obtain fair market probabilities."""
from __future__ import annotations

import math

import numpy as np
from scipy.optimize import brentq


def implied_probability(odds: float) -> float:
    if odds <= 1.0:
        raise ValueError("Decimal odds must be > 1.0")
    return 1.0 / odds


def overround(odds: list[float]) -> float:
    """Bookmaker margin: sum of implied probabilities minus 1 (0.05 = 5%)."""
    return sum(1.0 / o for o in odds) - 1.0


def devig_multiplicative(odds: list[float]) -> list[float]:
    inv = [1.0 / o for o in odds]
    s = sum(inv)
    return [x / s for x in inv]


def devig_power(odds: list[float]) -> list[float]:
    """Power method: p_i = (1/o_i)^k with k chosen so probabilities sum to 1.
    Handles favourite-longshot bias better than proportional scaling."""
    inv = [1.0 / o for o in odds]
    if abs(sum(inv) - 1) < 1e-9:
        return inv
    k = brentq(lambda k: sum(x ** k for x in inv) - 1.0, 0.5, 3.0)
    return [x ** k for x in inv]


def devig_shin(odds: list[float]) -> list[float]:
    """Shin (1993) method, assumes a share z of insider trading."""
    inv = [1.0 / o for o in odds]
    s = sum(inv)
    if abs(s - 1) < 1e-9:
        return inv

    def probs(z: float) -> list[float]:
        return [(math.sqrt(z * z + 4 * (1 - z) * x * x / s) - z) / (2 * (1 - z)) for x in inv]

    z = brentq(lambda z: sum(probs(z)) - 1.0, 0.0, 0.4)
    return probs(z)


def devig_additive(odds: list[float]) -> list[float]:
    """Additive method: subtract an equal share of the margin from every outcome. Research only (not offered in
    production): on long odds it can give a probability <= 0, which is reported as a failure, not clipped."""
    inv = [1.0 / o for o in odds]
    m = (sum(inv) - 1.0) / len(inv)
    out = [x - m for x in inv]
    if min(out) <= 0:
        raise ValueError("additive de-vig gives a non-positive probability")
    return out


DEVIG_METHODS = ("power", "shin", "multiplicative")
RESEARCH_METHODS = ("multiplicative", "additive", "power", "shin")


def fair_probabilities_ex(odds: list[float], method: str = "power") -> tuple[list[float], str]:
    """De-vig and report the method that was actually used. The root finders of the power and Shin
    methods can fail on extreme books; the fallback is no longer silent: the caller gets the name of
    the method that produced the numbers and stores it with the selection."""
    if len(odds) < 2:
        raise ValueError("Need all outcomes of a market to de-vig")
    if any((not isinstance(o, (int, float))) or not math.isfinite(o) or o <= 1.0 for o in odds):
        raise ValueError("Decimal odds must be finite and > 1.0")
    if method not in DEVIG_METHODS:
        raise ValueError(f"Unknown de-vig method {method!r}")
    if method == "multiplicative":
        return devig_multiplicative(odds), "multiplicative"
    if method == "shin":
        try:
            return devig_shin(odds), "shin"
        except ValueError:
            pass
    try:
        return devig_power(odds), "power"
    except ValueError:
        return devig_multiplicative(odds), "multiplicative"


def fair_probabilities(odds: list[float], method: str = "power") -> list[float]:
    return fair_probabilities_ex(odds, method)[0]


# ------------------------------------------------------------------------------------- vectorised (research)
def _bisect(f, lo: np.ndarray, hi: np.ndarray, iters: int = 80) -> np.ndarray:
    """Vectorised bisection for a function decreasing in x with f(lo) > 0 > f(hi) on every row."""
    for _ in range(iters):
        mid = (lo + hi) / 2
        pos = f(mid) > 0
        lo = np.where(pos, mid, lo)
        hi = np.where(pos, hi, mid)
    return (lo + hi) / 2


def fair_matrix(odds: np.ndarray, method: str) -> tuple[np.ndarray, np.ndarray]:
    """De-vig many books at once (rows = books, columns = outcomes). Gives the same numbers as
    fair_probabilities_ex row by row, including its fallbacks (shin -> power -> multiplicative), and
    returns (probabilities, used) where `used` names the method that produced each row. Rows with a
    missing or invalid price are NaN. The additive method (research only) has no fallback: a row where
    it gives a non-positive probability is NaN and `used` is "failed"."""
    O = np.asarray(odds, dtype=float)
    n, k = O.shape
    P = np.full((n, k), np.nan)
    used = np.full(n, "invalid", dtype=object)
    ok = np.all(np.isfinite(O), axis=1) & np.all(O > 1.0, axis=1)
    if not ok.any():
        return P, used
    inv = 1.0 / O[ok]
    s = inv.sum(axis=1)
    mult = inv / s[:, None]
    exact = np.abs(s - 1) < 1e-9
    if method == "multiplicative":
        P[ok], used[ok] = mult, "multiplicative"
        return P, used
    if method == "additive":
        add = inv - ((s - 1) / k)[:, None]
        good = add.min(axis=1) > 0
        idx = np.flatnonzero(ok)
        P[idx[good]], used[idx[good]] = add[good], "additive"
        used[idx[~good]] = "failed"
        return P, used
    # power: sum(inv^k) = 1 with k in [0.5, 3] (same bracket as devig_power)
    def g_pow(kk):
        return (inv ** kk[:, None]).sum(axis=1) - 1.0
    lo, hi = np.full(len(inv), 0.5), np.full(len(inv), 3.0)
    pow_ok = (g_pow(lo) * g_pow(hi) < 0) | exact
    kk = _bisect(g_pow, lo, hi)
    powp = np.where(exact[:, None], inv, inv ** kk[:, None])
    pw = np.where(pow_ok[:, None], powp, mult)
    pw_used = np.where(pow_ok, "power", "multiplicative")
    if method == "power":
        P[ok], used[ok] = pw, pw_used
        return P, used
    if method != "shin":
        raise ValueError(f"Unknown de-vig method {method!r}")

    def probs(z):
        z = z[:, None]
        return (np.sqrt(z * z + 4 * (1 - z) * inv * inv / s[:, None]) - z) / (2 * (1 - z))

    def g_shin(z):
        return probs(z).sum(axis=1) - 1.0
    zlo, zhi = np.zeros(len(inv)), np.full(len(inv), 0.4)
    shin_ok = (g_shin(zlo) * g_shin(zhi) < 0) | exact
    z = _bisect(g_shin, zlo, zhi)
    sh = np.where(exact[:, None], inv, probs(z))
    P[ok] = np.where(shin_ok[:, None], sh, pw)
    used[ok] = np.where(shin_ok, "shin", pw_used)
    return P, used
