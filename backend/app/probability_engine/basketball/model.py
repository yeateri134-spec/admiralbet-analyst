"""Basketball (experimental): Elo with margin-of-victory + normal margin/total model.

Inputs: date, league, home, away, home_pts, away_pts.
Status: implemented and unit-tested, but NOT backtested until a historical
basketball source is configured (see documentation/DATA_SOURCES.md). The
pipeline reports basketball as 'experimental' and the value filter requires
a backtest before basketball bets can qualify.
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.stats import norm

from ...domain import ModelPrediction
from ..elo import EloTable, basketball_mov_multiplier

VERSION = "basketball-elo-mov-v0-experimental"
ELO_PER_POINT = 28.0
B2B_PENALTY_ELO = 40.0


@dataclass
class BasketballState:
    elo: EloTable = field(default_factory=lambda: EloTable(k=20.0, home_adv=100.0))
    pts: dict[str, deque] = field(default_factory=lambda: defaultdict(lambda: deque(maxlen=15)))
    last_game: dict[str, pd.Timestamp] = field(default_factory=dict)
    margin_resid: list = field(default_factory=list)
    total_resid: list = field(default_factory=list)

    def expected_margin(self, home: str, away: str, date: pd.Timestamp) -> float:
        diff = self.elo.get(home) + self.elo.home_adv - self.elo.get(away)
        if self.is_b2b(home, date):
            diff -= B2B_PENALTY_ELO
        if self.is_b2b(away, date):
            diff += B2B_PENALTY_ELO
        return diff / ELO_PER_POINT

    def expected_total(self, home: str, away: str) -> float | None:
        h, a = self.pts.get(home), self.pts.get(away)
        if not h or not a or len(h) < 5 or len(a) < 5:
            return None
        hf, ha = np.mean([x[0] for x in h]), np.mean([x[1] for x in h])
        af, aa = np.mean([x[0] for x in a]), np.mean([x[1] for x in a])
        return float((hf + aa) / 2 + (af + ha) / 2)

    def is_b2b(self, team: str, date: pd.Timestamp) -> bool:
        lg = self.last_game.get(team)
        return lg is not None and (date - lg).days <= 1

    def update(self, r: dict) -> None:
        h, a, d = r["home"], r["away"], r["date"]
        em, et = self.expected_margin(h, a, d), self.expected_total(h, a)
        margin = r["home_pts"] - r["away_pts"]
        total = r["home_pts"] + r["away_pts"]
        self.margin_resid.append(margin - em)
        if et is not None:
            self.total_resid.append(total - et)
        diff_w = (self.elo.get(h) + self.elo.home_adv - self.elo.get(a)) * (1 if margin > 0 else -1)
        self.elo.update(h, a, 1.0 if margin > 0 else 0.0, mult=basketball_mov_multiplier(margin, diff_w))
        self.pts[h].append((r["home_pts"], r["away_pts"]))
        self.pts[a].append((r["away_pts"], r["home_pts"]))
        self.last_game[h] = d
        self.last_game[a] = d

    @property
    def margin_sd(self) -> float:
        return float(np.std(self.margin_resid[-2000:])) if len(self.margin_resid) > 200 else 12.0

    @property
    def total_sd(self) -> float:
        return float(np.std(self.total_resid[-2000:])) if len(self.total_resid) > 200 else 18.0


class BasketballModel:
    sport = "basketball"
    version = VERSION

    def __init__(self, games: pd.DataFrame):
        self.games = games
        self.state: BasketballState | None = None

    def prepare(self, as_of: pd.Timestamp) -> None:
        self.state = BasketballState()
        for r in self.games[self.games["date"] < as_of].sort_values("date").to_dict("records"):
            self.state.update(r)

    def predict(self, league: str | None, home: str, away: str, kickoff: pd.Timestamp,
                lines: dict | None = None) -> ModelPrediction | None:
        s = self.state
        if s is None or s.elo.games.get(home, 0) < 10 or s.elo.games.get(away, 0) < 10:
            return None
        em, sd = s.expected_margin(home, away, kickoff), s.margin_sd
        p_home = float(1 - norm.cdf(0, em, sd))
        probs: dict[tuple, float] = {("ML", "1", None): p_home, ("ML", "2", None): 1 - p_home}
        lines = lines or {}
        for line in lines.get("SPREAD", []):   # home handicap line, e.g. -5.5
            p = float(1 - norm.cdf(-line, em, sd))
            probs[("SPREAD", "1", line)], probs[("SPREAD", "2", line)] = p, 1 - p
        et = s.expected_total(home, away)
        if et is not None:
            for line in lines.get("TOTAL", []):
                p = float(1 - norm.cdf(line, et, s.total_sd))
                probs[("TOTAL", "O", line)], probs[("TOTAL", "U", line)] = p, 1 - p
        n = min(s.elo.games[home], s.elo.games[away])
        dq = round(70.0 * min(1.0, n / 40.0), 1)
        conf = round(60.0 * min(1.0, n / 40.0), 1)   # capped: model not backtested
        return ModelPrediction(
            sport="basketball", model_version=VERSION, probs=probs, confidence=conf, data_quality=dq,
            details={"expected_margin": round(em, 2), "margin_sd": round(sd, 2),
                     "expected_total": None if et is None else round(et, 1), "total_sd": round(s.total_sd, 2),
                     "b2b": {"home": s.is_b2b(home, kickoff), "away": s.is_b2b(away, kickoff)},
                     "elo": {"home": round(s.elo.get(home)), "away": round(s.elo.get(away))}},
            warnings=["EXPERIMENTAL: basketball model has not been backtested on this installation.",
                      "Player injuries/minutes, pace and offensive/defensive ratings are not in the configured source."])
