"""Removing the bookmaker margin ("de-vigging") to obtain fair market probabilities."""
from __future__ import annotations

import math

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


DEVIG_METHODS = ("power", "shin", "multiplicative")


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
