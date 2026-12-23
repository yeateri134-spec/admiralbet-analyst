"""Data set of the market-residual research (directive phase 2): every football-data.co.uk match with the prices of
several bookmakers and features that were known BEFORE kick-off.

What is new compared with probability_engine/football/features.py:
  * online attack/defence ratings per statistic (goals, shots on target, shots, corners, pseudo-xG), i.e. every
    number is adjusted for the opponent and the venue. The production form features are plain last-6 averages.
  * pseudo-xG: goals explained by shots on/off target; the two coefficients are fitted on the FIRST season only,
    which is never evaluated, so no later information reaches the features.
  * finishing luck (goals minus pseudo-xG over the last 10 matches), congestion, newcomer flag, season stage.
  * prices of other bookmakers, the market average and the exchange, all pre-match. Closing prices are kept in
    separate columns (prefix c_) and are used only as a benchmark and for CLV, never as a model input.

Real xG (columns HxG/AxG) exists in the source only since 2026/27. It is loaded and used by a separate study;
it cannot be used for earlier seasons, and the report says so.

Unavailable, therefore not modelled: line-ups, injuries, suspensions, managers, cup and European matches (rest days
and congestion count league matches only), weather.
"""
from __future__ import annotations

import math
from collections import defaultdict, deque

import numpy as np
import pandas as pd

from ..data_collection.sports_data.football_data_uk import FootballDataUK, parse_df, read_raw

FEATURE_VERSION = "residual-features-1"
WARMUP_SEASON = "2122"
# name in this module -> 1X2 column stem of the source (pre-match price; closing = stem + "C")
BOOKS = {"b365": ["B365"], "bwin": ["BW"], "betvictor": ["BV", "VC"], "williamhill": ["WH"], "interwetten": ["IW"],
         "ladbrokes": ["LB"], "coral": ["CL"], "betmgm": ["BMGM"], "paddypower": ["PP"], "skybet": ["SKB"],
         "betfred": ["BFD"], "1xbet": ["1XB"]}
SHARP = {"pinnacle": ["PS"], "exchange": ["BFE"]}
# "Bb..." = the BetBrain average/maximum of the files up to 2018/19 (another provider of the same idea: a consensus price)
AGG = {"avg": ["Avg", "BbAv"], "max": ["Max", "BbMx"]}
OU_STEMS = {"b365": ["B365"], "pinnacle": ["P"], "exchange": ["BFE"], "avg": ["Avg", "BbAv"], "max": ["Max", "BbMx"]}
STATS = ("goals", "sot", "shots", "corners", "pxg")


def _num(df: pd.DataFrame, col: str) -> np.ndarray:
    if col not in df.columns:
        return np.full(len(df), np.nan)
    v = pd.to_numeric(df[col], errors="coerce").to_numpy(dtype=float)
    return np.where(v > 1.0, v, np.nan) if not col.startswith(("AHh", "AHCh")) else v


def _first(df: pd.DataFrame, stems: list[str], suffix: str) -> np.ndarray:
    out = np.full(len(df), np.nan)
    for s in stems:
        v = _num(df, s + suffix)
        out = np.where(np.isnan(out), v, out)
    return out


def load_wide(leagues: list[str] | None = None, src: FootballDataUK | None = None, extra_dirs: tuple = ()) -> pd.DataFrame:
    """One row per match: result, statistics and prices. Sorted by date. extra_dirs: folders with older season files
    in the same format (research only; the app itself keeps the seasons it downloads)."""
    src = src or FootballDataUK()
    frames = []
    files = sorted(src.dir.glob("*_*.csv"))
    have = {f.name for f in files}
    files += sorted(f for d in extra_dirs for f in d.glob("*_*.csv") if f.name not in have)
    for f in files:
        lg, s = f.stem.rsplit("_", 1)
        if leagues and lg not in leagues:
            continue
        raw = read_raw(f.read_bytes())
        base = parse_df(raw, lg, s)
        if base.empty:
            continue
        # parse_df drops rows without date/teams: apply the same filter to the raw frame to keep them aligned
        keep = (pd.to_datetime(raw["Date"], dayfirst=True, errors="coerce").notna()
                & raw["HomeTeam"].notna() & raw["AwayTeam"].notna())
        r = raw[keep].reset_index(drop=True)
        d = base[["league", "season", "date", "home", "away", "hg", "ag"]
                 + [c for c in ("kickoff", "hs", "as", "hst", "ast") if c in base]].copy()
        x: dict[str, np.ndarray] = {}
        for a, b in (("hc", "HC"), ("ac", "AC"), ("hxg", "HxG"), ("axg", "AxG")):
            x[a] = (pd.to_numeric(r[b], errors="coerce").to_numpy(dtype=float) if b in r else np.full(len(r), np.nan))
        for name, stems in {**BOOKS, **SHARP, **AGG}.items():
            for k, sfx in (("1", "H"), ("x", "D"), ("2", "A")):
                x[f"o_{name}_{k}"] = _first(r, stems, sfx)
                x[f"c_{name}_{k}"] = _first(r, [q + "C" for q in stems], sfx)
        for name, stems in OU_STEMS.items():
            closing = [q + "C" for q in stems]
            x[f"o_{name}_o"], x[f"o_{name}_u"] = _first(r, stems, ">2.5"), _first(r, stems, "<2.5")
            x[f"c_{name}_o"], x[f"c_{name}_u"] = _first(r, closing, ">2.5"), _first(r, closing, "<2.5")
        x["ah_line"] = _num(r, "AHh") if "AHh" in r else _num(r, "BbAHh")
        x["ah_home"], x["ah_away"] = _first(r, ["AvgAHH", "BbAvAHH"], ""), _first(r, ["AvgAHA", "BbAvAHA"], "")
        d = pd.concat([d.reset_index(drop=True), pd.DataFrame(x)], axis=1)
        frames.append(d)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True).sort_values(["date", "league", "home"]).reset_index(drop=True)


# ------------------------------------------------------------------------------------------------ de-vig (arrays)
def devig(odds: np.ndarray) -> np.ndarray:
    """Power method, vectorised: p_i = (1/o_i)^k with k solved per row so that the row sums to 1. Rows with a
    missing price stay NaN: an incomplete market has no fair probability."""
    q = 1.0 / np.asarray(odds, dtype=float)
    ok = np.isfinite(q).all(axis=1)
    out = np.full(q.shape, np.nan)
    if not ok.any():
        return out
    lq = np.log(q[ok])
    lo, hi = np.full(len(lq), 0.2), np.full(len(lq), 5.0)
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        big = np.exp(lq * mid[:, None]).sum(axis=1) > 1.0
        lo, hi = np.where(big, mid, lo), np.where(big, hi, mid)
    p = np.exp(lq * (0.5 * (lo + hi))[:, None])
    out[ok] = p / p.sum(axis=1, keepdims=True)
    return out


def fair(df: pd.DataFrame, book: str, market: str = "1x2", closing: bool = False) -> np.ndarray:
    pre = "c" if closing else "o"
    sel = ("1", "x", "2") if market == "1x2" else ("o", "u")
    return devig(df[[f"{pre}_{book}_{s}" for s in sel]].to_numpy(dtype=float))


# ------------------------------------------------------------------------------------------------ ratings
class OnlineRatings:
    """Attack/defence ratings on the log scale for one count statistic, updated after every match
    (stochastic-gradient Poisson regression). Per league: level and home advantage. New teams start at the mean of
    the league's weakest quarter once the league is known, otherwise at 0; ratings shrink at a season change."""

    def __init__(self, k: float, k_level: float = 0.01, season_shrink: float = 0.15):
        self.k, self.k_level, self.shrink = k, k_level, season_shrink
        self.att: dict[str, float] = {}
        self.dfn: dict[str, float] = {}
        self.level: dict[str, float] = {}
        self.home: dict[str, float] = {}
        self.season: dict[str, str] = {}
        self.members: dict[str, set] = defaultdict(set)

    def _team(self, t: str, lg: str) -> None:
        if t in self.att:
            return
        peers = [x for x in self.members[lg] if x in self.att]
        if len(peers) >= 12:
            pa, pd_ = np.array([self.att[x] for x in peers]), np.array([self.dfn[x] for x in peers])
            weak = np.argsort(pa - pd_)[: max(3, len(peers) // 4)]
            self.att[t], self.dfn[t] = float(pa[weak].mean()), float(pd_[weak].mean())
        else:
            self.att[t], self.dfn[t] = 0.0, 0.0

    def expect(self, h: str, a: str, lg: str) -> tuple[float, float]:
        lv, ha = self.level.get(lg), self.home.get(lg, 0.1)
        if lv is None:
            return math.nan, math.nan
        return (lv + ha + self.att.get(h, 0.0) + self.dfn.get(a, 0.0),
                lv - ha + self.att.get(a, 0.0) + self.dfn.get(h, 0.0))

    def update(self, h: str, a: str, lg: str, season: str, x: float, y: float, scale: float) -> None:
        """scale: typical value of the statistic; makes k comparable between goals (1.4) and shots (12)."""
        if not (np.isfinite(x) and np.isfinite(y)):
            return
        if self.level.get(lg) is None:
            self.level[lg] = math.log(scale)
        if self.season.get(lg) not in (None, season):
            for t in self.members[lg]:
                self.att[t] *= 1 - self.shrink
                self.dfn[t] *= 1 - self.shrink
            self.members[lg] = set()
        self.season[lg] = season
        self._team(h, lg)
        self._team(a, lg)
        self.members[lg] |= {h, a}
        lh, la = self.expect(h, a, lg)
        eh, ea = (x - math.exp(lh)) / scale, (y - math.exp(la)) / scale
        k = self.k
        self.att[h] += k * eh
        self.dfn[a] += k * eh
        self.att[a] += k * ea
        self.dfn[h] += k * ea
        self.level[lg] += self.k_level * (eh + ea) / 2
        self.home[lg] = self.home.get(lg, 0.1) + self.k_level * (eh - ea) / 2


def pseudo_xg_coef(df: pd.DataFrame, season: str = WARMUP_SEASON) -> tuple[float, float]:
    """goals ~ a*(shots on target) + b*(shots off target), least squares on the warm-up season only."""
    if not (df["season"] == season).any() and len(df):
        season = min(df["season"])                 # the local files start later: their first season is the warm-up
    d = df[df["season"] == season].dropna(subset=["hst", "ast", "hs", "as", "hg", "ag"])
    if len(d) < 300:
        return 0.30, 0.02
    on = np.concatenate([d["hst"], d["ast"]]).astype(float)
    off = np.concatenate([d["hs"] - d["hst"], d["as"] - d["ast"]]).astype(float)
    g = np.concatenate([d["hg"], d["ag"]]).astype(float)
    a, b = np.linalg.lstsq(np.stack([on, off], 1), g, rcond=None)[0]
    return float(a), float(b)


SCALES = {"goals": 1.4, "sot": 4.5, "shots": 12.0, "corners": 5.0, "pxg": 1.4}


class FeatureState:
    """Everything add_features remembers between matches. With a saved state the features of later matches can be computed
    without the full history (locked models of research/holdout)."""

    def __init__(self, k: dict | None = None):
        self.k = {**{"goals": 0.035, "sot": 0.05, "shots": 0.05, "corners": 0.04, "pxg": 0.05}, **(k or {})}
        self.R = {s: OnlineRatings(self.k[s]) for s in STATS}
        self.elo: dict[str, float] = {}
        self.elo_season: dict[str, str] = {}
        self.elo_members: dict[str, set] = defaultdict(set)
        self.dates: dict[str, deque] = defaultdict(lambda: deque(maxlen=60))
        self.luck: dict[str, deque] = defaultdict(lambda: deque(maxlen=10))
        self.seen_league: dict[tuple, set] = defaultdict(set)
        self.played: dict[tuple, int] = defaultdict(int)

    def to_dict(self) -> dict:
        """JSON-ready. Kept: the last 10 dates per team (rest days, matches in 14 days), the last two seasons per league."""
        last: dict[str, list[str]] = {}
        for lg, s in self.seen_league:
            last[lg] = sorted({*last.get(lg, []), s})[-2:]
        return {"k": self.k,
                "R": {n: {"att": r.att, "dfn": r.dfn, "level": r.level, "home": r.home, "season": r.season,
                          "members": {a: sorted(b) for a, b in r.members.items()}} for n, r in self.R.items()},
                "elo": self.elo, "elo_season": self.elo_season, "elo_members": {a: sorted(b) for a, b in self.elo_members.items()},
                "dates": {t: [str(pd.Timestamp(x).date()) for x in list(q)[-10:]] for t, q in self.dates.items() if q},
                "luck": {t: list(q) for t, q in self.luck.items() if q},
                "seen_league": [[lg, s, sorted(v)] for (lg, s), v in self.seen_league.items() if s in last[lg]],
                "played": [[t, s, n] for (t, s), n in self.played.items() if any(s == x[-1] for x in last.values())]}

    @classmethod
    def from_dict(cls, x: dict) -> "FeatureState":
        st = cls(x["k"])
        for n, r in st.R.items():
            q = x["R"][n]
            r.att, r.dfn, r.level, r.home, r.season = (dict(q[c]) for c in ("att", "dfn", "level", "home", "season"))
            r.members = defaultdict(set, {a: set(b) for a, b in q["members"].items()})
        st.elo, st.elo_season = dict(x["elo"]), dict(x["elo_season"])
        st.elo_members = defaultdict(set, {a: set(b) for a, b in x["elo_members"].items()})
        for t, q in x["dates"].items():
            st.dates[t].extend(pd.Timestamp(v) for v in q)
        for t, q in x["luck"].items():
            st.luck[t].extend(q)
        for lg, s, v in x["seen_league"]:
            st.seen_league[(lg, s)] = set(v)
        for t, s, n in x["played"]:
            st.played[(t, s)] = n
        return st


def add_features(df: pd.DataFrame, k: dict | None = None, state: FeatureState | None = None,
                 coef: tuple[float, float] | None = None) -> pd.DataFrame:
    """Adds pre-match features. All matches of a date are read before any of them updates the state.
    state/coef: continue after a saved state with its pseudo-xG coefficients instead of starting from nothing."""
    a, b = coef or pseudo_xg_coef(df)
    d = df.copy()
    d["hpxg"] = a * d["hst"] + b * (d["hs"] - d["hst"])
    d["apxg"] = a * d["ast"] + b * (d["as"] - d["ast"])
    cols = {"goals": ("hg", "ag"), "sot": ("hst", "ast"), "shots": ("hs", "as"), "corners": ("hc", "ac"),
            "pxg": ("hpxg", "apxg")}
    S = state or FeatureState(k)
    R, elo, elo_season, elo_members = S.R, S.elo, S.elo_season, S.elo_members
    dates, luck, seen_league, played = S.dates, S.luck, S.seen_league, S.played
    out = []
    for date, day in d.groupby("date", sort=True):
        rows = day.to_dict("records")
        for r in rows:
            h, aw, lg, s = r["home"], r["away"], r["league"], r["season"]
            f: dict[str, float] = {}
            for st in STATS:
                lh, la = R[st].expect(h, aw, lg)
                f[f"{st}_sup"], f[f"{st}_tot"] = lh - la, (lh + la) / 2 - math.log(SCALES[st])
            f["elo_diff"] = (elo.get(h, 1500.0) - elo.get(aw, 1500.0)) / 400.0
            for side, t in (("h", h), ("a", aw)):
                f[f"rest_{side}"] = min(21.0, (date - dates[t][-1]).days) if dates[t] else 21.0
                f[f"m14_{side}"] = float(sum(1 for x in dates[t] if (date - x).days <= 14))
                f[f"luck_{side}"] = float(np.mean(luck[t])) if len(luck[t]) >= 5 else 0.0
                prev = [x for x in seen_league if x[0] == lg and x[1] < s]
                f[f"new_{side}"] = float(bool(prev) and t not in seen_league[max(prev, key=lambda z: z[1])])
                f[f"played_{side}"] = float(min(played[(t, s)], 40))
            out.append(f)
        for r in rows:
            h, aw, lg, s = r["home"], r["away"], r["league"], r["season"]
            seen_league[(lg, s)] |= {h, aw}
            if not (np.isfinite(r["hg"]) and np.isfinite(r["ag"])):
                continue
            for st, (ch, ca) in cols.items():
                R[st].update(h, aw, lg, s, float(r[ch]), float(r[ca]), SCALES[st])
            if elo_season.get(lg) not in (None, s):
                m = np.mean([elo[t] for t in elo_members[lg]])
                for t in elo_members[lg]:
                    elo[t] += 0.2 * (m - elo[t])
                elo_members[lg] = set()
            elo_season[lg] = s
            for t in (h, aw):
                if t not in elo:
                    peers = [elo[x] for x in elo_members[lg]]
                    elo[t] = float(np.mean(peers) - 75.0) if len(peers) >= 6 else 1500.0
                elo_members[lg].add(t)
            e = 1 / (1 + 10 ** (-(elo[h] + 65 - elo[aw]) / 400))
            gd = r["hg"] - r["ag"]
            mult = 1.0 if abs(gd) <= 1 else 1.5 if abs(gd) == 2 else (11 + abs(gd)) / 8
            dl = 20 * mult * ((1.0 if gd > 0 else 0.5 if gd == 0 else 0.0) - e)
            elo[h] += dl
            elo[aw] -= dl
            for t, g, ga, x, xa in ((h, r["hg"], r["ag"], r["hpxg"], r["apxg"]),
                                    (aw, r["ag"], r["hg"], r["apxg"], r["hpxg"])):
                dates[t].append(date)
                played[(t, s)] += 1
                if np.isfinite(x) and np.isfinite(xa):
                    luck[t].append((g - ga) - (x - xa))
    F = pd.DataFrame(out, index=d.index)
    d = pd.concat([d, F], axis=1)
    d["y"] = np.select([d["hg"] > d["ag"], d["hg"] == d["ag"]], [0, 1], 2)
    d["y_ou"] = ((d["hg"] + d["ag"]) < 2.5).astype(int)      # 0 = over, 1 = under (order of the o/u columns)
    d.attrs["pseudo_xg_coef"] = [a, b]
    return d


FEATURE_GROUPS = {
    "elo": ["elo_diff"],
    "goals": ["goals_sup", "goals_tot"],
    "shots": ["sot_sup", "sot_tot", "shots_sup", "shots_tot", "corners_sup", "corners_tot"],
    "pxg": ["pxg_sup", "pxg_tot", "luck_h", "luck_a"],
    "schedule": ["rest_h", "rest_a", "m14_h", "m14_a", "new_h", "new_a", "played_h"],
}


def dataset_fingerprint(df: pd.DataFrame) -> str:
    """Content hash of the matches (results and prices), so that a study states exactly what it was run on."""
    import hashlib
    cols = [c for c in df.columns if c in ("league", "season", "home", "away", "hg", "ag", "hst", "ast")
            or c.startswith(("o_", "c_"))]
    h = hashlib.sha256()
    h.update(",".join(cols).encode())
    h.update(pd.util.hash_pandas_object(df[cols], index=False).to_numpy().tobytes())
    h.update(df["date"].dt.strftime("%Y-%m-%d").str.cat(sep="|").encode())
    return h.hexdigest()
