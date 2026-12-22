"""Match context from the open data set "transfermarkt-datasets" (CC0 by its publisher; updates stopped in July 2026):
squad value, all-competition schedule, manager changes and announced line-ups. HISTORICAL RESEARCH ONLY: the app does not
download it and no recommendation uses it.

What is known when
  * squad value, regulars missing from the previous match, rest days, manager change: from matches, transfers and
    valuations dated BEFORE the day of the match. Valuations of the same day are not used.
  * line-up strength (columns lu_*): the starting eleven of the match itself, public about an hour before kick-off. It
    must not be compared with an earlier price as if it had been known then; the study keeps it apart.
"""
from __future__ import annotations

from collections import defaultdict, deque
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment

from ...config import CONFIG

DIR = CONFIG.data_dir / "research" / "transfermarkt"
# football-data.co.uk league -> competition of the open data set (first tiers only; second tiers are not in it)
LEAGUES = {"E0": "GB1", "SC0": "SC1", "D1": "L1", "I1": "IT1", "SP1": "ES1", "F1": "FR1", "N1": "NL1", "B1": "BE1", "P1": "PO1",
           "T1": "TR1", "G1": "GR1"}
EUROPE = {"CL", "CLQ", "EL", "ELQ", "UCOL", "ECLQ", "USC"}
PRE = ["val", "missing", "rest_all", "all7", "all14", "all30", "europe_before", "europe_after", "new_manager"]
LINEUP = ["lu"]
WINDOW = 10           # matches that define who belongs to the squad and who is a regular
MIN_MATCHES = 5


def load(folder: Path | None = None) -> dict:
    d = folder or DIR
    r = lambda n, **k: pd.read_csv(d / f"{n}.csv.gz", low_memory=False, **k)
    games = r("games", usecols=["game_id", "competition_id", "season", "date", "home_club_id", "away_club_id", "home_club_goals",
                                "away_club_goals", "home_club_manager_name", "away_club_manager_name", "competition_type"])
    games["date"] = pd.to_datetime(games["date"], errors="coerce")
    games = games[games["date"].notna() & (games["competition_type"] != "national_team_competition")]
    lu = r("game_lineups", usecols=["game_id", "player_id", "club_id", "type"]).drop_duplicates(["game_id", "player_id"])
    val = r("player_valuations", usecols=["player_id", "date", "market_value_in_eur"])
    val["date"] = pd.to_datetime(val["date"], errors="coerce")
    tr = r("transfers", usecols=["player_id", "transfer_date", "to_club_id"])
    tr["transfer_date"] = pd.to_datetime(tr["transfer_date"], errors="coerce")
    return {"games": games.sort_values(["date", "game_id"]).reset_index(drop=True), "lineups": lu,
            "valuations": val.dropna().sort_values("date"), "transfers": tr.dropna().sort_values("transfer_date")}


def link_matches(d: pd.DataFrame, games: pd.DataFrame) -> tuple[pd.Series, dict]:
    """game_id per row of d. Teams are matched by results, not by names: per league the pairing of team names and clubs that
    explains most matches (same score, at most one day apart) is solved as an assignment problem."""
    out = pd.Series(np.nan, index=d.index)
    info = {}
    for lg, comp in LEAGUES.items():
        a = d[(d["league"] == lg) & d["hg"].notna()]
        g = games[games["competition_id"] == comp]
        if a.empty or g.empty:
            continue
        by = defaultdict(list)
        for i, dt, hg, ag, h, w in g[["game_id", "date", "home_club_goals", "away_club_goals", "home_club_id",
                                      "away_club_id"]].itertuples(index=False):
            by[(dt, hg, ag)].append((h, w))
        votes: dict = defaultdict(float)
        for dt, hg, ag, h, w in a[["date", "hg", "ag", "home", "away"]].itertuples(index=False):
            c = [x for k in (-1, 0, 1) for x in by.get((dt + pd.Timedelta(days=k), hg, ag), [])]
            for ch, ca in c:
                votes[(h, ch)] += 1 / len(c)
                votes[(w, ca)] += 1 / len(c)
        names, clubs = sorted({k[0] for k in votes}), sorted({k[1] for k in votes})
        M = np.zeros((len(names), len(clubs)))
        ni, ci = {n: i for i, n in enumerate(names)}, {c: i for i, c in enumerate(clubs)}
        for (n, c), v in votes.items():
            M[ni[n], ci[c]] = v
        ri, cj = linear_sum_assignment(-M)
        club = {names[i]: clubs[j] for i, j in zip(ri, cj) if M[i, j] >= 5}
        idx = defaultdict(list)                    # a list: in Scotland a pair can meet twice at the same ground in one season
        for gid, s, h, w, dt, hg, ag in g[["game_id", "season", "home_club_id", "away_club_id", "date", "home_club_goals",
                                           "away_club_goals"]].itertuples(index=False):
            idx[(s, h, w)].append((gid, dt, hg, ag))
        hit = 0
        for i, s, h, w, dt, hg, ag in a[["season", "home", "away", "date", "hg", "ag"]].itertuples():
            for m in idx.get((2000 + int(s[:2]), club.get(h), club.get(w)), ()):
                if abs((m[1] - dt).days) <= 1 and m[2] == hg and m[3] == ag:
                    out[i] = m[0]
                    hit += 1
                    break
        info[lg] = {"matches": int(len(a)), "linked": hit, "share": round(hit / len(a), 4)}
    return out, info


def club_context(t: dict) -> pd.DataFrame:
    """One row per club and match with everything that was known before the day of the match, plus the line-up columns."""
    games, lu = t["games"], t["lineups"]
    ours = games[games["competition_id"].isin(LEAGUES.values())]
    clubs, league_games = set(ours["home_club_id"]) | set(ours["away_club_id"]), set(ours["game_id"])
    lu = lu[lu["club_id"].isin(clubs)]
    dates = games.set_index("game_id")["date"]
    lu = lu[lu["game_id"].isin(dates.index)].copy()
    lu["date"] = lu["game_id"].map(dates)
    lu = pd.merge_asof(lu.sort_values("date"), t["valuations"].rename(columns={"market_value_in_eur": "value"}), on="date",
                       by="player_id", allow_exact_matches=False)            # strictly before the match day
    lu["start"] = lu["type"].eq("starting_lineup")
    squads = {k: (g["player_id"].to_numpy(), g["start"].to_numpy(), g["value"].to_numpy(dtype=float))
              for k, g in lu.groupby(["game_id", "club_id"], sort=False)}
    moves = {p: (g["transfer_date"].to_numpy(), g["to_club_id"].to_numpy()) for p, g in t["transfers"].groupby("player_id")}

    def left(p, club, day, since) -> bool:
        m = moves.get(p)
        if m is None:
            return False
        i = np.searchsorted(m[0], np.datetime64(day), side="left") - 1       # last transfer dated before the match
        return i >= 0 and m[1][i] != club and m[0][i] > np.datetime64(since)

    long = pd.concat([games[["game_id", "date", "competition_id", f"{s}_club_id", f"{s}_club_manager_name"]].set_axis(
        ["game_id", "date", "comp", "club", "manager"], axis=1) for s in ("home", "away")]).sort_values(["club", "date", "game_id"])
    long = long[long["club"].isin(clubs)]
    rows = []
    for club, g in long.groupby("club", sort=False):
        gid, dt, comp, mgr = (g[c].to_numpy() for c in ("game_id", "date", "comp", "manager"))
        dt = pd.to_datetime(dt)
        ords = dt.map(pd.Timestamp.toordinal).to_numpy()
        eu = np.array([c in EUROPE for c in comp])
        hist: deque = deque(maxlen=WINDOW)
        since_mgr, last_mgr = 99, None
        for k in range(len(gid)):
            r = {"game_id": gid[k], "club": club}
            gap = ords[k] - ords[:k]
            r["rest_all"] = float(min(gap[-1], 21)) if k else 21.0
            for n in (7, 14, 30):
                r[f"all{n}"] = float(np.sum(gap[-15:] <= n)) if k else 0.0
            r["europe_before"] = float(k > 0 and eu[k - 1] and gap[-1] <= 4)
            # the next fixture is on the calendar before the match; only its date and competition are used
            r["europe_after"] = float(k + 1 < len(gid) and eu[k + 1] and ords[k + 1] - ords[k] <= 4)
            r["new_manager"] = float(since_mgr < 5)
            r["val"] = r["missing"] = r["lu"] = np.nan
            typical = np.nan
            if gid[k] in league_games and len(hist) >= MIN_MATCHES:
                value, starts, last_day = {}, defaultdict(int), {}
                for day, (pl, st, v) in hist:
                    for p, s_, x in zip(pl, st, v):
                        if np.isfinite(x):
                            value[p] = x
                        starts[p] += int(s_)
                        last_day[p] = day
                here = {p for p in last_day if not left(p, club, dt[k], last_day[p])}
                top = sorted((value[p] for p in here if p in value), reverse=True)[:16]
                if len(top) >= 11:
                    r["val"] = float(np.log(np.mean(top)))
                reg = {p for p in here if starts[p] >= len(hist) / 2 and p in value}
                in_last = set(hist[-1][1][0])
                tot = sum(value[p] for p in reg)
                if tot > 0 and len(reg) >= 6:
                    r["missing"] = float(sum(value[p] for p in reg if p not in in_last) / tot)
                xi = [np.nansum(v[st]) for _, (pl, st, v) in hist if st.sum() >= 10 and np.isfinite(v[st]).sum() >= 8]
                typical = float(np.mean(xi)) if len(xi) >= MIN_MATCHES else np.nan
            sq = squads.get((gid[k], club))
            if sq is not None and sq[1].sum() == 11 and np.isfinite(sq[2][sq[1]]).sum() >= 9 and typical > 0:
                r["lu"] = float(np.log(np.nansum(sq[2][sq[1]]) / typical))    # known only about an hour before kick-off
            if gid[k] in league_games:
                rows.append(r)
            if sq is not None and sq[1].sum() >= 10:
                hist.append((dt[k], sq))
            if isinstance(mgr[k], str):
                since_mgr = 0 if (last_mgr is not None and mgr[k] != last_mgr) else since_mgr + 1
                last_mgr = mgr[k]
    return pd.DataFrame(rows)


def attach(d: pd.DataFrame, t: dict | None = None) -> tuple[pd.DataFrame, dict]:
    """Adds <feature>_h / <feature>_a for the linked matches; other rows stay NaN."""
    t = t or load()
    link, info = link_matches(d, t["games"])
    cc = club_context(t).set_index(["game_id", "club"])
    g = t["games"].set_index("game_id")
    d = d.copy()
    d["tm_game"] = link
    ok = d["tm_game"].notna()
    for side in ("home", "away"):
        keys = pd.MultiIndex.from_arrays([d.loc[ok, "tm_game"].astype(int), g.loc[d.loc[ok, "tm_game"].astype(int), f"{side}_club_id"]])
        x = cc.reindex(keys)[PRE + LINEUP].to_numpy()
        for j, c in enumerate(PRE + LINEUP):
            d[f"{c}_{side[0]}"] = np.nan
            d.loc[ok, f"{c}_{side[0]}"] = x[:, j]
    return d, info
