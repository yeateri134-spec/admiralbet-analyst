"""Tennis: surface-aware Elo (FiveThirtyEight-style dynamic K) + best-of-5 adjustment.

Inputs (normalised by data_collection.sports_data.tennis_data_uk):
  date, tour, tournament, surface, best_of, winner, loser, wrank, lrank, comment

Serve/return statistics are NOT in this source; the model says so in its
warnings instead of pretending to use them.
"""
from __future__ import annotations

import math
from collections import defaultdict, deque
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.optimize import brentq

from ...domain import ModelPrediction
from ..elo import expected_score

VERSION = "tennis-surface-elo-v1"
SURFACES = ("Hard", "Clay", "Grass", "Carpet")


def k_factor(n: int, num: float = 200.0, off: float = 5.0, exp: float = 0.4) -> float:
    return num / ((n + off) ** exp)


def bo3_to_set_prob(p: float) -> float:
    p = min(max(p, 1e-4), 1 - 1e-4)
    return brentq(lambda s: s * s * (3 - 2 * s) - p, 1e-6, 1 - 1e-6)


def bo5_from_set_prob(s: float) -> float:
    return s ** 3 * (10 - 15 * s + 6 * s * s)


@dataclass
class TennisState:
    overall: dict[str, float] = field(default_factory=lambda: defaultdict(lambda: 1500.0))
    surface: dict[tuple, float] = field(default_factory=lambda: defaultdict(lambda: 1500.0))
    n_overall: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    n_surface: dict[tuple, int] = field(default_factory=lambda: defaultdict(int))
    history: dict[str, deque] = field(default_factory=lambda: defaultdict(lambda: deque(maxlen=120)))
    surface_weight: float = 0.5
    k_num: float = 200.0
    k_off: float = 5.0
    k_exp: float = 0.4

    def k(self, n: int) -> float:
        return k_factor(n, self.k_num, self.k_off, self.k_exp)

    def prob(self, a: str, b: str, surface: str) -> tuple[float, float, float]:
        """(blended, overall-only, surface-only) probability that a beats b in a best-of-3."""
        p_o = expected_score(self.overall[a], self.overall[b])
        p_s = expected_score(self.surface[(a, surface)], self.surface[(b, surface)])
        ra = (1 - self.surface_weight) * self.overall[a] + self.surface_weight * self.surface[(a, surface)]
        rb = (1 - self.surface_weight) * self.overall[b] + self.surface_weight * self.surface[(b, surface)]
        return expected_score(ra, rb), p_o, p_s

    def update(self, winner: str, loser: str, surface: str, date: pd.Timestamp, k_mult: float = 1.0) -> None:
        e_o = expected_score(self.overall[winner], self.overall[loser])
        kw, kl = self.k(self.n_overall[winner]) * k_mult, self.k(self.n_overall[loser]) * k_mult
        self.overall[winner] += kw * (1 - e_o)
        self.overall[loser] -= kl * (1 - e_o)
        e_s = expected_score(self.surface[(winner, surface)], self.surface[(loser, surface)])
        kws = self.k(self.n_surface[(winner, surface)]) * k_mult
        kls = self.k(self.n_surface[(loser, surface)]) * k_mult
        self.surface[(winner, surface)] += kws * (1 - e_s)
        self.surface[(loser, surface)] -= kls * (1 - e_s)
        self.n_overall[winner] += 1
        self.n_overall[loser] += 1
        self.n_surface[(winner, surface)] += 1
        self.n_surface[(loser, surface)] += 1
        self.history[winner].append((date, 1, surface))
        self.history[loser].append((date, 0, surface))

    def player_stats(self, p: str, date: pd.Timestamp, surface: str) -> dict:
        h = [x for x in self.history.get(p, []) if x[0] < date]
        last365 = [x for x in h if (date - x[0]).days <= 365]
        last10 = h[-10:]
        last7d = [x for x in h if (date - x[0]).days <= 7]
        return {
            "matches_365d": len(last365),
            "surface_matches_365d": sum(1 for x in last365 if x[2] == surface),
            "win_rate_last10": (sum(x[1] for x in last10) / len(last10)) if last10 else None,
            "matches_last7d": len(last7d),
            "days_since_last": (date - h[-1][0]).days if h else None,
            "elo_overall": round(self.overall[p]) if p in self.overall else None,
            "elo_surface": round(self.surface[(p, surface)]) if (p, surface) in self.surface else None,
        }


def run_elo(matches: pd.DataFrame, state: TennisState | None = None, record: bool = False):
    """Chronological pass. If record, returns per-match pre-match probabilities (leakage-free)."""
    state = state or TennisState()
    out = []
    df = matches.sort_values("date")
    for _, day in df.groupby("date", sort=True):
        rows = day.to_dict("records")
        if record:
            for r in rows:
                p, p_o, p_s = state.prob(r["winner"], r["loser"], r["surface"])
                out.append({"p_winner_bo3": p, "p_overall": p_o, "p_surface": p_s,
                            "n_w": state.n_overall[r["winner"]], "n_l": state.n_overall[r["loser"]]})
        for r in rows:
            comment = str(r.get("comment") or "").lower()
            if comment.startswith("walkover") or comment.startswith("w/o"):
                continue
            state.update(r["winner"], r["loser"], r["surface"], r["date"],
                         k_mult=0.5 if comment.startswith(("retired", "disqualified")) else 1.0)
    return state, (pd.DataFrame(out, index=df.index) if record else None)


def adjust_best_of(p_bo3: float, best_of: int) -> float:
    if best_of == 5:
        return bo5_from_set_prob(bo3_to_set_prob(p_bo3))
    return p_bo3


MIN_MATCHES = 20


class TennisModel:
    sport = "tennis"

    def __init__(self, matches: pd.DataFrame, calibrator=None):
        self.matches = matches
        self.calibrator = calibrator
        self.state: TennisState | None = None

    @property
    def version(self) -> str:
        return VERSION + ("+cal" if self.calibrator else "")

    def prepare(self, as_of: pd.Timestamp) -> None:
        self.state, _ = run_elo(self.matches[self.matches["date"] < as_of])

    def known(self, player: str) -> bool:
        """Only players with enough rated matches: the out-of-sample validation covers matches where both
        players have >= MIN_MATCHES prior matches, so predictions outside that population are unvalidated."""
        return self.state is not None and self.state.n_overall.get(player, 0) >= MIN_MATCHES

    def predict(self, league: str | None, p1: str, p2: str, kickoff: pd.Timestamp,
                surface: str | None = None, best_of: int = 3) -> ModelPrediction | None:
        if self.state is None or not self.known(p1) or not self.known(p2) or surface not in SURFACES:
            return None
        p, p_o, p_s = self.state.prob(p1, p2, surface)
        p_final = adjust_best_of(p, best_of)
        probs = {("ML", "1", None): p_final, ("ML", "2", None): 1 - p_final}
        warnings = ["Serve/return statistics and injury news are not in the configured data source - not modelled."]
        if self.calibrator is not None:
            probs = self.calibrator.apply(probs)
        else:
            warnings.append("No calibrator fitted yet.")
        s1, s2 = self.state.player_stats(p1, kickoff, surface), self.state.player_stats(p2, kickoff, surface)
        n_min = min(s1["matches_365d"], s2["matches_365d"])
        ns_min = min(s1["surface_matches_365d"], s2["surface_matches_365d"])
        history = 55.0 * min(1.0, n_min / 25.0)
        surf = 20.0 * min(1.0, ns_min / 8.0)
        rec = [s["days_since_last"] for s in (s1, s2) if s["days_since_last"] is not None]
        recency = 15.0 if rec and max(rec) <= 30 else 7.0 if rec and max(rec) <= 75 else 0.0
        dq_comp = {"history": round(history, 1), "surface_history": round(surf, 1), "recency": recency,
                   "serve_return_stats": 0.0, "injuries": 0.0}
        dq = round(sum(dq_comp.values()), 1)
        disagreement = abs(p_o - p_s)
        conf = 100.0 * (0.5 * min(1.0, n_min / 30.0) + 0.3 * max(0.0, 1 - disagreement / 0.2)
                        + 0.2 * min(1.0, ns_min / 10.0))
        fatigue = [s["matches_last7d"] for s in (s1, s2)]
        if max(fatigue) >= 4:
            warnings.append(f"Heavy recent schedule (matches in last 7 days: {fatigue[0]} vs {fatigue[1]}).")
        details = {"elo_blend_bo3": round(p, 4), "elo_overall_only": round(p_o, 4), "elo_surface_only": round(p_s, 4),
                   "best_of": best_of, "surface": surface, "player1": s1, "player2": s2,
                   "data_quality_components": dq_comp,
                   "confidence_components": {"min_matches_365d": n_min, "min_surface_matches": ns_min,
                                             "overall_vs_surface_disagreement": round(disagreement, 3)}}
        return ModelPrediction(sport="tennis", model_version=self.version, probs=probs, confidence=round(conf, 1),
                               data_quality=dq, details=details, warnings=warnings)
