"""Generic Elo rating utilities shared by football, tennis and basketball models."""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field


def expected_score(r_a: float, r_b: float, scale: float = 400.0) -> float:
    return 1.0 / (1.0 + 10 ** (-(r_a - r_b) / scale))


@dataclass
class EloTable:
    k: float = 20.0
    home_adv: float = 60.0
    init: float = 1500.0
    ratings: dict[str, float] = field(default_factory=dict)
    games: dict[str, int] = field(default_factory=lambda: defaultdict(int))

    def get(self, team: str) -> float:
        return self.ratings.get(team, self.init)

    def expected_home(self, home: str, away: str, neutral: bool = False) -> float:
        return expected_score(self.get(home) + (0 if neutral else self.home_adv), self.get(away))

    def update(self, home: str, away: str, score_home: float, mult: float = 1.0,
               k: float | None = None, neutral: bool = False) -> float:
        """score_home in [0,1] (1 win, 0.5 draw, 0 loss). Returns pre-match expectation."""
        e = self.expected_home(home, away, neutral)
        kk = (k if k is not None else self.k) * mult
        delta = kk * (score_home - e)
        self.ratings[home] = self.get(home) + delta
        self.ratings[away] = self.get(away) - delta
        self.games[home] += 1
        self.games[away] += 1
        return e

    def regress_to_mean(self, fraction: float) -> None:
        if not self.ratings:
            return
        mean = sum(self.ratings.values()) / len(self.ratings)
        for t in self.ratings:
            self.ratings[t] = self.ratings[t] + fraction * (mean - self.ratings[t])


def football_goal_multiplier(goal_diff: int) -> float:
    """World Football Elo margin multiplier."""
    gd = abs(goal_diff)
    if gd <= 1:
        return 1.0
    if gd == 2:
        return 1.5
    return (11 + gd) / 8


def basketball_mov_multiplier(margin: float, elo_diff_winner: float) -> float:
    """FiveThirtyEight-style margin-of-victory multiplier with autocorrelation correction."""
    return ((abs(margin) + 3) ** 0.8) / (7.5 + 0.006 * elo_diff_winner)


def logit(p: float) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))
