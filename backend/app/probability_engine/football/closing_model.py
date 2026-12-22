"""Expected closing price of a 1X2 market, from the prices of several bookmakers at the same moment.

The average price before a match is a good forecast, the average price at kick-off a better one. Bookmakers do not move
together: where the exchange and the sharper books already differ from the average, the average tends to follow. This
module turns that into a small correction of the consensus: log probability + a linear function of 15 inputs, with fixed
coefficients (closing_model.json) fitted on past closing prices. No result of a match and no team information is used.

Evidence and limits are stored in the same file (`evidence`) and shown in Model Research. Status: CANDIDATE. It is used
for a paper strategy and as information. It never qualifies a selection and never enters a ticket.
"""
from __future__ import annotations

import hashlib
import json
import math
from functools import lru_cache
from pathlib import Path

import numpy as np

from ...value_detection.devig import fair_probabilities

FILE = Path(__file__).with_name("closing_model.json")
SELECTIONS = ("1", "X", "2")
# books the app collects before the match (football-data.co.uk names on the right are used in training)
BOOKS = {"betfair_exchange": "exchange", "bet365": "b365", "bwin": "bwin", "betvictor": "betvictor"}
FEATURES = [f"{b}_{k}" for b in BOOKS for k in ("dX", "d2", "has")] + ["max_1", "max_X", "max_2"]
CLIP = 0.3
MIN_BOOKS = 2


def fair_row(odds) -> np.ndarray | None:
    o = [float(x) if x is not None else math.nan for x in odds]
    if not all(math.isfinite(x) and x > 1 for x in o):
        return None
    p = fair_probabilities(o, "power")
    return None if p is None else np.asarray(p, dtype=float)


def feature_matrix(avg: np.ndarray, books: dict[str, np.ndarray], max_ratio: np.ndarray) -> np.ndarray:
    """avg: (n, 3) fair probabilities of the average price; books: name -> (n, 3) fair probabilities, NaN where missing;
    max_ratio: (n, 3) highest / average price. The one function used in training, in the test and in the app."""
    base, out = np.log(np.clip(avg, 1e-9, 1)), []
    for b in BOOKS:
        x = np.log(np.clip(books[b], 1e-9, 1)) - base
        has = np.isfinite(x[:, 0])
        out += [np.clip(np.where(has, x[:, 1] - x[:, 0], 0.0), -CLIP, CLIP),
                np.clip(np.where(has, x[:, 2] - x[:, 0], 0.0), -CLIP, CLIP), has.astype(float)]
    r = np.clip(np.nan_to_num(np.log(max_ratio)), 0, 0.4)
    return np.stack(out + [r[:, 0], r[:, 1], r[:, 2]], 1)


@lru_cache(maxsize=1)
def load() -> dict | None:
    if not FILE.exists():
        return None
    m = json.loads(FILE.read_text(encoding="utf-8"))
    body = json.dumps(m["model"], sort_keys=True)
    if hashlib.sha256(body.encode()).hexdigest() != m["sha256"] or m["model"]["features"] != FEATURES:
        return None                                   # a changed file is not used
    return m


def apply(model: dict, avg: np.ndarray, X: np.ndarray) -> np.ndarray:
    Z = np.hstack([np.ones((len(X), 1)), (X - np.asarray(model["mean"])) / np.asarray(model["scale"])])
    s = np.log(np.clip(avg, 1e-9, 1)) + Z @ np.asarray(model["coef"])
    s -= s.max(1, keepdims=True)
    return np.exp(s) / np.exp(s).sum(1, keepdims=True)


def predict(prices: dict[str, dict[str, float]]) -> dict | None:
    """prices: bookmaker -> {"1": odds, "X": odds, "2": odds}, all read at about the same time and none from AdmiralBet.
    None when the inputs are not complete enough."""
    m = load()
    if m is None:
        return None
    row = lambda b: [(prices.get(b) or {}).get(s) for s in SELECTIONS]
    avg = fair_row(row("market_average"))
    fair = {b: fair_row(row(b)) for b in BOOKS}
    if avg is None or sum(v is not None for v in fair.values()) < MIN_BOOKS:
        return None
    a, h = row("market_average"), row("market_maximum")
    ratio = [[(y / x) if y else 1.0 for x, y in zip(a, h)]]
    nan = np.full(3, np.nan)
    X = feature_matrix(avg[None], {b: (v if v is not None else nan)[None] for b, v in fair.items()}, np.asarray(ratio, dtype=float))
    p = apply(m["model"], avg[None], X)[0]
    return {"probs": {s: float(x) for s, x in zip(SELECTIONS, p)}, "average": {s: float(x) for s, x in zip(SELECTIONS, avg)},
            "books_used": [b for b, v in fair.items() if v is not None], "version": m["model"]["version"]}
