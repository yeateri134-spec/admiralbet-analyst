"""Leakage-safe football features.

`build_features` walks matches in chronological order and, for every match,
records the features as they were known BEFORE kick-off, then updates the state
with the result. Matches on the same date never see each other's results.
`FeatureState.snapshot` gives the same features for a future fixture.
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..elo import EloTable, football_goal_multiplier

FORM_N = 6
FEATURE_COLUMNS = [
    "elo_h", "elo_a", "elo_diff",
    "gf_h", "ga_h", "gf_a", "ga_a",
    "sot_h", "sota_h", "sot_a", "sota_a",
    "sh_h", "sha_h", "sh_a", "sha_a",
    "ppg_h", "ppg_a",
    "home_gf_h", "home_ga_h", "away_gf_a", "away_ga_a",
    "rest_h", "rest_a", "n365_h", "n365_a",
]


@dataclass
class TeamHistory:
    recent: deque = field(default_factory=lambda: deque(maxlen=FORM_N))        # all venues
    home_recent: deque = field(default_factory=lambda: deque(maxlen=FORM_N))
    away_recent: deque = field(default_factory=lambda: deque(maxlen=FORM_N))
    dates: deque = field(default_factory=lambda: deque(maxlen=80))


def _mean(items, key):
    vals = [x[key] for x in items if x.get(key) is not None and not np.isnan(x[key])]
    return float(np.mean(vals)) if vals else np.nan


@dataclass
class FeatureState:
    elo: EloTable = field(default_factory=lambda: EloTable(k=20.0, home_adv=65.0))
    teams: dict[str, TeamHistory] = field(default_factory=lambda: defaultdict(TeamHistory))
    league_of: dict[str, str] = field(default_factory=dict)
    last_season: str | None = None

    def _init_team(self, team: str, league: str) -> None:
        if team in self.elo.ratings:
            return
        peers = [self.elo.ratings[t] for t, lg in self.league_of.items() if lg == league and t in self.elo.ratings]
        # A team new to a league with known peers starts below that league's mean
        # (newcomers are usually promoted sides).
        self.elo.ratings[team] = (np.mean(peers) - 75.0) if len(peers) >= 6 else self.elo.init

    def snapshot(self, home: str, away: str, date: pd.Timestamp) -> dict:
        th, ta = self.teams.get(home, TeamHistory()), self.teams.get(away, TeamHistory())
        eh, ea = self.elo.get(home), self.elo.get(away)

        def side(t: TeamHistory, prefix_for: str):
            return {
                "gf": _mean(t.recent, "gf"), "ga": _mean(t.recent, "ga"),
                "sot": _mean(t.recent, "sot"), "sota": _mean(t.recent, "sota"),
                "sh": _mean(t.recent, "sh"), "sha": _mean(t.recent, "sha"),
                "ppg": _mean(t.recent, "pts"),
                "rest": float((date - t.dates[-1]).days) if t.dates else np.nan,
                "n365": float(sum(1 for d in t.dates if (date - d).days <= 365)),
            }

        h, a = side(th, "h"), side(ta, "a")
        return {
            "elo_h": eh, "elo_a": ea, "elo_diff": eh - ea,
            "gf_h": h["gf"], "ga_h": h["ga"], "gf_a": a["gf"], "ga_a": a["ga"],
            "sot_h": h["sot"], "sota_h": h["sota"], "sot_a": a["sot"], "sota_a": a["sota"],
            "sh_h": h["sh"], "sha_h": h["sha"], "sh_a": a["sh"], "sha_a": a["sha"],
            "ppg_h": h["ppg"], "ppg_a": a["ppg"],
            "home_gf_h": _mean(th.home_recent, "gf"), "home_ga_h": _mean(th.home_recent, "ga"),
            "away_gf_a": _mean(ta.away_recent, "gf"), "away_ga_a": _mean(ta.away_recent, "ga"),
            "rest_h": h["rest"], "rest_a": a["rest"], "n365_h": h["n365"], "n365_a": a["n365"],
            "form_matches_h": len(th.recent), "form_matches_a": len(ta.recent),
        }

    def update(self, row) -> None:
        home, away, league = row["home"], row["away"], row.get("league", "")
        season = row.get("season")
        if season is not None and self.last_season is not None and season != self.last_season:
            self.elo.regress_to_mean(0.2)
        if season is not None:
            self.last_season = season
        self._init_team(home, league)
        self._init_team(away, league)
        self.league_of[home] = league
        self.league_of[away] = league
        hg, ag = int(row["hg"]), int(row["ag"])
        score = 1.0 if hg > ag else 0.5 if hg == ag else 0.0
        self.elo.update(home, away, score, mult=football_goal_multiplier(hg - ag))
        get = lambda k: (float(row[k]) if k in row and pd.notna(row[k]) else np.nan)
        rec_h = {"gf": hg, "ga": ag, "sot": get("hst"), "sota": get("ast"), "sh": get("hs"), "sha": get("as"),
                 "pts": 3 if hg > ag else 1 if hg == ag else 0}
        rec_a = {"gf": ag, "ga": hg, "sot": get("ast"), "sota": get("hst"), "sh": get("as"), "sha": get("hs"),
                 "pts": 3 if ag > hg else 1 if hg == ag else 0}
        th, ta = self.teams[home], self.teams[away]
        th.recent.append(rec_h); th.home_recent.append(rec_h); th.dates.append(row["date"])
        ta.recent.append(rec_a); ta.away_recent.append(rec_a); ta.dates.append(row["date"])


def build_features(matches: pd.DataFrame) -> tuple[pd.DataFrame, FeatureState]:
    """Return (matches + pre-match feature columns, final state). Input must have
    date, home, away, hg, ag and optionally league, season, hs, as, hst, ast."""
    df = matches.sort_values(["date", "league"] if "league" in matches else ["date"]).reset_index(drop=True)
    state = FeatureState()
    feats = []
    # process date by date: snapshot all matches of a day first, then update.
    for _, day in df.groupby("date", sort=True):
        rows = day.to_dict("records")
        for r in rows:
            feats.append(state.snapshot(r["home"], r["away"], r["date"]))
        for r in rows:
            if pd.notna(r.get("hg")) and pd.notna(r.get("ag")):
                state.update(r)
    fdf = pd.DataFrame(feats, index=df.index)
    return pd.concat([df, fdf], axis=1), state
