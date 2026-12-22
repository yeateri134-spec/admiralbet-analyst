"""Fair odds of other goal markets, derived from the market itself.

The consensus prices of 1X2 and over/under 2.5 determine the expected goals of both teams and the low-score correction of the
Dixon-Coles model exactly (three unknowns, three free probabilities). From that score distribution follow both teams to score,
over/under 1.5 and 3.5 and exact scores. In the 0.5.0 study (hypothesis H5) these probabilities were closer to the results than
the team model in both phases.

Limits: the numbers restate the market, so they cannot show an edge in 1X2 or over/under 2.5, and no historical prices of the
derived markets were available, so whether a bookmaker's price above them earns money is NOT tested. Information only.
"""
from __future__ import annotations

import numpy as np

from . import score_distribution as sd

RHO_LIMIT = 0.2499
MAX_ERROR = 1e-3
LINES = (1.5, 3.5)            # the lines tested in the study


def derive(consensus: dict | None) -> dict | None:
    """consensus: {(market, selection, line): {"prob": ...}}. None when 1X2 or O/U 2.5 is missing or the prices do not fit a
    score distribution (for example an unusual price of the draw)."""
    c = consensus or {}
    try:
        p = np.array([[c[("1X2", s, None)]["prob"] for s in ("1", "X", "2")]])
        over = np.array([c[("OU", "O", 2.5)]["prob"]])
    except KeyError:
        return None
    lam, mu, rho, err = sd.implied_rates(p, over, rho=None)
    if not np.isfinite(err[0]) or err[0] > MAX_ERROR or abs(rho[0]) >= RHO_LIMIT:
        return None
    M = sd.score_matrices(lam, mu, "dixon_coles", rho)
    rows = [("BTTS", "Y", None, float(sd.p_btts(M)[0]))]
    rows += [("OU", "O", line, float(sd.p_over(M, line)[0])) for line in LINES]
    out = []
    for market, sel, line, q in rows:
        for s, v in ((sel, q), ({"Y": "N", "O": "U"}[sel], 1 - q)):
            out.append({"market": market, "selection": s, "line": line, "prob": round(v, 4), "fair_odds": round(1 / v, 2)})
    return {"exact": {"lam": float(lam[0]), "mu": float(mu[0]), "rho": float(rho[0])}, "home_goals": round(float(lam[0]), 2), "away_goals": round(float(mu[0]), 2), "rho": round(float(rho[0]), 3), "markets": out,
            "scores": [{"score": t["score"].replace("-", ":"), "prob": round(t["prob"], 4), "fair_odds": round(1 / t["prob"], 1)}
                       for t in sd.top_scores(M[0], 6)]}
