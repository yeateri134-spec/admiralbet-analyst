"""Probability calibration and calibration diagnostics.

Calibrators are fitted ONLY on out-of-sample (walk-forward) predictions so that
"70%" means ~70% realised frequency. Platt scaling (2 parameters) is used by
default because it is hard to overfit; isotonic regression is used only when a
market has a large sample.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression

from ..domain import COMPLETE_MARKETS

EPS = 1e-6


def _logit(p: np.ndarray) -> np.ndarray:
    p = np.clip(p, EPS, 1 - EPS)
    return np.log(p / (1 - p))


@dataclass
class PlattCalibrator:
    a: float = 1.0
    b: float = 0.0
    n: int = 0

    def fit(self, p: np.ndarray, y: np.ndarray) -> "PlattCalibrator":
        lr = LogisticRegression(alpha=0.1)
        lr.fit(_logit(np.asarray(p))[:, None], np.asarray(y).astype(int))
        self.a, self.b, self.n = float(lr.coef_[0, 0]), float(lr.intercept_[0]), len(p)
        return self

    def predict(self, p: np.ndarray | float) -> np.ndarray:
        z = self.a * _logit(np.asarray(p, dtype=float)) + self.b
        return 1 / (1 + np.exp(-z))


@dataclass
class IsotonicCalibrator:
    model: IsotonicRegression | None = None
    n: int = 0

    def fit(self, p: np.ndarray, y: np.ndarray) -> "IsotonicCalibrator":
        self.model = IsotonicRegression(out_of_bounds="clip", y_min=0.005, y_max=0.995)
        self.model.fit(np.asarray(p), np.asarray(y).astype(float))
        self.n = len(p)
        return self

    def predict(self, p: np.ndarray | float) -> np.ndarray:
        return self.model.predict(np.atleast_1d(np.asarray(p, dtype=float)))


@dataclass
class MarketCalibrator:
    """One calibrator per (market, selection, line); renormalises complete markets."""
    min_samples: int = 400
    isotonic_min_samples: int = 5000
    calibrators: dict[tuple, object] = field(default_factory=dict)

    def fit(self, records: list[dict]) -> "MarketCalibrator":
        """records: dicts with market, selection, line, p, y."""
        groups: dict[tuple, list[tuple[float, int]]] = {}
        for r in records:
            groups.setdefault((r["market"], r["selection"], r["line"]), []).append((r["p"], r["y"]))
        for key, vals in groups.items():
            if len(vals) < self.min_samples:
                continue
            p = np.array([v[0] for v in vals])
            y = np.array([v[1] for v in vals])
            if y.min() == y.max():
                continue
            cal = IsotonicCalibrator() if len(vals) >= self.isotonic_min_samples else PlattCalibrator()
            self.calibrators[key] = cal.fit(p, y)
        return self

    def apply(self, probs: dict[tuple, float]) -> dict[tuple, float]:
        out = dict(probs)
        for key, p in probs.items():
            cal = self.calibrators.get(key)
            if cal is not None:
                out[key] = float(np.clip(np.atleast_1d(cal.predict(p))[0], EPS, 1 - EPS))
        # renormalise mutually exclusive groups
        groups: dict[tuple, list[tuple]] = {}
        for key in out:
            m, _, line = key
            if m in COMPLETE_MARKETS:
                groups.setdefault((m, line), []).append(key)
        for keys in groups.values():
            s = sum(out[k] for k in keys)
            if s > 0 and len(keys) > 1:
                for k in keys:
                    out[k] = out[k] / s
        # double chance consistent with calibrated 1X2
        if ("1X2", "1", None) in out and ("DC", "1X", None) in out:
            h, d, a = out[("1X2", "1", None)], out[("1X2", "X", None)], out[("1X2", "2", None)]
            out[("DC", "1X", None)], out[("DC", "X2", None)], out[("DC", "12", None)] = h + d, d + a, h + a
        return out

    @property
    def covered(self) -> list[str]:
        return [f"{m}:{s}:{l}" for (m, s, l) in self.calibrators]


def reliability_table(p: np.ndarray, y: np.ndarray, bins: int = 10) -> list[dict]:
    p = np.asarray(p, dtype=float)
    y = np.asarray(y, dtype=float)
    edges = np.linspace(0, 1, bins + 1)
    out = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (p >= lo) & (p < hi) if hi < 1 else (p >= lo) & (p <= hi)
        if m.sum() == 0:
            continue
        out.append({"bin_lo": round(float(lo), 2), "bin_hi": round(float(hi), 2),
                    "mean_pred": float(p[m].mean()), "observed": float(y[m].mean()), "n": int(m.sum())})
    return out


def expected_calibration_error(p: np.ndarray, y: np.ndarray, bins: int = 10) -> float:
    tab = reliability_table(p, y, bins)
    n = sum(t["n"] for t in tab)
    if n == 0:
        return float("nan")
    return float(sum(t["n"] * abs(t["mean_pred"] - t["observed"]) for t in tab) / n)
