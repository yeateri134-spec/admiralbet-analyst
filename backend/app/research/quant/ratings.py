"""Advanced ratings: every value is computed before the matches of a day change any state (same rule as residual_data).

Elo variants (all with a margin multiplier, a home advantage learned per league, and shrinkage at a season change):
  elo_basic    result only, one rating per team
  elo_margin   goal margin counts
  elo_venue    margin Elo plus a team-specific home and away offset
  elo_perf     result replaced by the performance: win/draw/loss chances of a Poisson match with the pseudo-xG of both teams
               (falls back to the result where shots are not recorded)
Opponent-adjusted form (from the online attack/defence ratings of residual_data): goals scored and conceded minus what the
ratings expected, mean of the last 5 matches; the same with pseudo-xG. Strength of schedule: mean margin Elo of the last 8
opponents. K values were chosen on the second half of 2013/14 (after the ratings had settled), which is never evaluated."""
from __future__ import annotations

import math
from collections import defaultdict, deque

import numpy as np
import pandas as pd

from .. import residual_data as rd

VERSION = "quant-features-1"
ELO = ["elo_basic", "elo_margin", "elo_venue", "elo_perf"]
FORM = ["form_att", "form_def", "xform_att", "xform_def", "sos"]
K_ELO = {"elo_basic": 33.0, "elo_margin": 27.0, "elo_venue": 27.0, "elo_perf": 33.0}


class Elo:
    def __init__(self, k: float, venue_k: float = 0.0, shrink: float = 0.2, ha0: float = 65.0, k_ha: float = 0.6):
        self.k, self.venue_k, self.shrink, self.ha0, self.k_ha = k, venue_k, shrink, ha0, k_ha
        self.r: dict[str, float] = {}
        self.off: dict[str, float] = defaultdict(float)     # team-specific home/away offset (+ at home, - away)
        self.ha: dict[str, float] = {}
        self.season: dict[str, str] = {}
        self.members: dict[str, set] = defaultdict(set)

    def diff(self, h: str, a: str, lg: str) -> float:
        """Rating difference including home advantage, in units of 400 points."""
        return (self.r.get(h, 1500.0) - self.r.get(a, 1500.0) + self.ha.get(lg, self.ha0) + self.off[h] + self.off[a]) / 400.0

    def update(self, h: str, a: str, lg: str, season: str, score: float, mult: float) -> None:
        if self.season.get(lg) not in (None, season):
            m = np.mean([self.r[t] for t in self.members[lg]])
            for t in self.members[lg]:
                self.r[t] += self.shrink * (m - self.r[t])
                self.off[t] *= 0.7
            self.members[lg] = set()
        self.season[lg] = season
        for t in (h, a):
            if t not in self.r:
                peers = [self.r[x] for x in self.members[lg]]
                self.r[t] = float(np.mean(peers) - 75.0) if len(peers) >= 6 else 1500.0
            self.members[lg].add(t)
        e = 1 / (1 + 10 ** (-self.diff(h, a, lg)))
        d = self.k * mult * (score - e)
        self.r[h] += d
        self.r[a] -= d
        self.ha[lg] = self.ha.get(lg, self.ha0) + self.k_ha * (score - e)
        if self.venue_k:
            self.off[h] += self.venue_k * mult * (score - e)
            self.off[a] += self.venue_k * mult * (score - e)


def margin_multiplier(gd: float) -> float:
    g = abs(gd)
    return 1.0 if g <= 1 else 1.5 if g == 2 else (11 + g) / 8


def performance(x: float, y: float) -> float:
    """Expected points share (win 1, draw 0.5) of a Poisson match with these expected goals."""
    k = np.arange(9)
    fact = np.array([math.factorial(i) for i in k], dtype=float)
    a, b = np.exp(-x) * x ** k / fact, np.exp(-y) * y ** k / fact
    M = np.outer(a, b)
    return float(np.tril(M, -1).sum() + 0.5 * np.trace(M))


class RatingState:
    """Everything add_ratings remembers between matches (see residual_data.FeatureState)."""

    def __init__(self, k: dict | None = None):
        self.k = k = {**K_ELO, **(k or {})}
        self.E = {"elo_basic": Elo(k["elo_basic"]), "elo_margin": Elo(k["elo_margin"]),
                  "elo_venue": Elo(k["elo_venue"], venue_k=3.0), "elo_perf": Elo(k["elo_perf"])}
        self.opp: dict = defaultdict(lambda: deque(maxlen=8))
        self.form: pd.DataFrame | None = None        # the last FORM_N matches of every team: actual minus expected

    def to_dict(self) -> dict:
        return {"k": self.k, "E": {n: {"r": e.r, "off": {t: v for t, v in e.off.items() if v}, "ha": e.ha, "season": e.season,
                                       "members": {a: sorted(b) for a, b in e.members.items()}} for n, e in self.E.items()},
                "opp": {t: [float(v) for v in q] for t, q in self.opp.items() if q},
                "form": [[t, str(x.date()), *(None if v != v else float(v) for v in r)] for t, x, *r in
                         self.form[["team", "date", *_FORM_COLS]].itertuples(index=False, name=None)]}

    @classmethod
    def from_dict(cls, x: dict) -> "RatingState":
        s = cls(x["k"])
        for n, e in s.E.items():
            q = x["E"][n]
            e.r, e.ha, e.season = dict(q["r"]), dict(q["ha"]), dict(q["season"])
            e.off = defaultdict(float, q["off"])
            e.members = defaultdict(set, {a: set(b) for a, b in q["members"].items()})
        for t, q in x["opp"].items():
            s.opp[t].extend(q)
        f = pd.DataFrame(x["form"], columns=["team", "date", *_FORM_COLS])
        s.form = f.assign(date=pd.to_datetime(f["date"]), **{c: f[c].astype(float) for c in _FORM_COLS})
        return s


def add_ratings(d: pd.DataFrame, k: dict | None = None, state: RatingState | None = None) -> pd.DataFrame:
    """d: output of residual_data.add_features (needs goals_sup/goals_tot, pxg_*, hpxg/apxg)."""
    S = state or RatingState(k)
    E, opp = S.E, S.opp
    out = {c: np.full(len(d), np.nan) for c in ELO + ["sos_h", "sos_a"]}
    cols = ["home", "away", "league", "season", "hg", "ag", "hpxg", "apxg"]
    pos = 0
    for _, day in d.groupby("date", sort=True):
        rows = list(day[cols].itertuples(index=False, name=None))
        for i, (h, a, lg, *_x) in enumerate(rows):
            for n, e in E.items():
                out[n][pos + i] = e.diff(h, a, lg)
            for c, t in (("sos_h", h), ("sos_a", a)):
                out[c][pos + i] = (np.mean(opp[t]) - 1500.0) / 400.0 if opp[t] else 0.0
        for h, a, lg, s, hg, ag, x, y in rows:
            if not (np.isfinite(hg) and np.isfinite(ag)):
                continue
            m = E["elo_margin"]
            rh, ra = m.r.get(h, 1500.0), m.r.get(a, 1500.0)
            opp[h].append(ra)
            opp[a].append(rh)
            res, mult = (1.0 if hg > ag else 0.5 if hg == ag else 0.0), margin_multiplier(hg - ag)
            E["elo_basic"].update(h, a, lg, s, res, 1.0)
            E["elo_margin"].update(h, a, lg, s, res, mult)
            E["elo_venue"].update(h, a, lg, s, res, mult)
            # half the performance, half the result: finishing is not only luck
            perf = 0.5 * res + 0.5 * performance(max(x, 0.05), max(y, 0.05)) if np.isfinite(x) and np.isfinite(y) else res
            E["elo_perf"].update(h, a, lg, s, perf, 1.0)
        pos += len(rows)
    d = d.copy()
    for c, v in out.items():
        d[c] = v
    return _form(d, S)


FORM_N = 5
_FORM_COLS = ["ga", "gd", "xa", "xd"]


def _form(d: pd.DataFrame, state: RatingState, n: int = FORM_N) -> pd.DataFrame:
    """Mean of (actual - expected) over a team's last n matches, attack and defence, for goals and pseudo-xG."""
    exp = {}
    for st, (x, y) in {"goals": ("hg", "ag"), "pxg": ("hpxg", "apxg")}.items():
        base = d[f"{st}_tot"] + math.log(rd.SCALES[st])
        exp[st] = (d[x] - np.exp(base + d[f"{st}_sup"] / 2), d[y] - np.exp(base - d[f"{st}_sup"] / 2))
    long = pd.concat([pd.DataFrame({"i": d.index, "side": s, "team": d[t], "date": d["date"],
                                    "ga": exp["goals"][u], "gd": exp["goals"][1 - u], "xa": exp["pxg"][u], "xd": exp["pxg"][1 - u]})
                      for u, (s, t) in enumerate((("h", "home"), ("a", "away")))])
    if state.form is not None:
        long = pd.concat([state.form.assign(i=range(-len(state.form), 0), side="past"), long], ignore_index=True)
    long = long.sort_values(["team", "date", "i"])
    state.form = long.groupby("team", sort=True).tail(n)[["team", "date", *_FORM_COLS]].reset_index(drop=True)
    g = long.groupby("team", sort=False)
    for c, name in (("ga", "form_att"), ("gd", "form_def"), ("xa", "xform_att"), ("xd", "xform_def")):
        long[name] = g[c].transform(lambda s: s.shift(1).rolling(n, min_periods=3).mean()).fillna(0.0)
        long[name] = long.groupby(["team", "date"], sort=False)[name].transform("first")     # never a result of the same day
    for s in ("h", "a"):
        x = long[long["side"] == s].set_index("i")
        for name in ("form_att", "form_def", "xform_att", "xform_def"):
            d[f"{name}_{s}"] = x[name]
    return d


def fill_missing_shots(d: pd.DataFrame) -> pd.DataFrame:
    """Lower divisions have no shots before 2017/18. There the shot-based ratings are replaced by the goal-based ones and
    `has_shots` is 0, so the rows stay in the study and the model can tell the difference."""
    d = d.copy()
    miss = d["sot_sup"].isna()
    d["has_shots"] = (~miss).astype(float)
    for st in ("sot", "shots", "pxg"):
        for p in ("sup", "tot"):
            d[f"{st}_{p}"] = d[f"{st}_{p}"].fillna(d[f"goals_{p}"])
    for p in ("sup", "tot"):
        d[f"corners_{p}"] = d[f"corners_{p}"].fillna(0.0)
    return d


def prepare(wide: pd.DataFrame, states: tuple[rd.FeatureState, RatingState] | None = None,
            coef: tuple[float, float] | None = None) -> pd.DataFrame:
    """states: continue after these saved states (they are updated in place); coef: their pseudo-xG coefficients."""
    f, r = states or (None, None)
    return fill_missing_shots(add_ratings(rd.add_features(wide, state=f, coef=coef), state=r))
