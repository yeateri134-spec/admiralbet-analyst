"""Line-up and rotation features for the experiments C and D of QUANT_RESEARCH_A_E.md. HISTORICAL RESEARCH ONLY, from the open
data set transfermarkt-datasets (see context.py); no recommendation uses them.

Known before the day of the match: suspended, importance, rot_risk.
Known about an hour before kick-off (the line-up of the match itself): gk_out, attack_out, rotation. These may only be compared
with the closing price."""
from __future__ import annotations

from collections import defaultdict, deque
from pathlib import Path

import numpy as np
import pandas as pd

from . import context

PRE = ["suspended", "importance", "rot_risk"]
LINEUP = ["gk_out", "attack_out", "rotation"]
SHORT_REST = 4           # days
ATTACK_MATCHES = 20      # goals and assists of the last matches of the club
MIN_ROTATIONS = 3


def load_people(folder: Path | None = None) -> tuple[pd.DataFrame, set]:
    """(goals, assists and sendings-off per player and match, goalkeepers per match as (game_id, player_id))."""
    d = folder or context.DIR
    a = pd.read_csv(d / "appearances.csv.gz", usecols=["game_id", "player_id", "player_club_id", "yellow_cards", "red_cards",
                                                       "goals", "assists"])
    a["off"] = (a["red_cards"] > 0) | (a["yellow_cards"] >= 2)       # the source has a second yellow card as 2 yellow, 0 red
    a["ga"] = a["goals"] + a["assists"]
    p = pd.read_csv(d / "game_lineups.csv.gz", usecols=["game_id", "player_id", "position"])
    p = p[p["position"] == "Goalkeeper"]
    return a[["game_id", "player_id", "player_club_id", "off", "ga"]], set(zip(p["game_id"], p["player_id"]))


def club_rows(t: dict, people: tuple[pd.DataFrame, set]) -> pd.DataFrame:
    games, lu = t["games"], t["lineups"]
    ours = games[games["competition_id"].isin(context.LEAGUES.values())]
    clubs, league_games = set(ours["home_club_id"]) | set(ours["away_club_id"]), set(ours["game_id"])
    dates = games.set_index("game_id")["date"]
    lu = lu[lu["club_id"].isin(clubs) & lu["game_id"].isin(dates.index)].copy()
    lu["date"] = lu["game_id"].map(dates)
    lu = pd.merge_asof(lu.sort_values("date"), t["valuations"].rename(columns={"market_value_in_eur": "value"}), on="date",
                       by="player_id", allow_exact_matches=False)            # strictly before the match day
    lu["start"] = lu["type"].eq("starting_lineup")
    squads = {k: (g["player_id"].to_numpy(), g["start"].to_numpy(), g["value"].to_numpy(dtype=float))
              for k, g in lu.groupby(["game_id", "club_id"], sort=False)}
    acts, keepers = people
    acts = acts[acts["player_club_id"].isin(clubs)]
    did: dict = defaultdict(dict)
    for gid, p, club, off, ga in acts[acts["off"] | (acts["ga"] > 0)].itertuples(index=False, name=None):
        did[(gid, club)][p] = (bool(off), float(ga))
    moves = {p: (g["transfer_date"].to_numpy(), g["to_club_id"].to_numpy()) for p, g in t["transfers"].groupby("player_id")}

    def left(p, club, day, since) -> bool:
        m = moves.get(p)
        if m is None:
            return False
        i = np.searchsorted(m[0], np.datetime64(day), side="left") - 1
        return i >= 0 and m[1][i] != club and m[0][i] > np.datetime64(since)

    long = pd.concat([games[["game_id", "date", f"{s}_club_id"]].set_axis(["game_id", "date", "club"], axis=1)
                      for s in ("home", "away")]).sort_values(["club", "date", "game_id"])
    rows = []
    for club, g in long[long["club"].isin(clubs)].groupby("club", sort=False):
        gid, dt = g["game_id"].to_numpy(), pd.to_datetime(g["date"].to_numpy())
        hist: deque = deque(maxlen=context.WINDOW)          # (day, players, starters, values, game)
        attack: deque = deque(maxlen=ATTACK_MATCHES)        # {player: goals + assists}
        changes: deque = deque(maxlen=context.WINDOW)       # share of the line-up changed, last matches
        tired: deque = deque(maxlen=context.WINDOW)         # the same, only after a short rest
        sent_off: set = set()                               # in the last league match
        last_day = None
        for k in range(len(gid)):
            sq = squads.get((gid[k], club))
            has_xi = sq is not None and sq[1].sum() == 11
            xi = set(sq[0][sq[1]]) if has_xi else set()
            rest = (dt[k] - last_day).days if last_day is not None else 99
            changed = 1 - len(xi & hist[-1][2]) / 11 if has_xi and hist and len(hist[-1][2]) == 11 else np.nan
            if gid[k] in league_games:
                r = {"game_id": gid[k], "club": club, **{c: np.nan for c in PRE + LINEUP}}
                if len(hist) >= context.MIN_MATCHES:
                    starts, value, seen = defaultdict(int), {}, {}
                    for day, pl, st, v, _ in hist:
                        for p, x in zip(pl, v):
                            seen[p] = day
                            if np.isfinite(x):
                                value[p] = x
                        for p in st:
                            starts[p] += 1
                    here = {p for p in seen if not left(p, club, dt[k], seen[p])}
                    regular = {p for p in here if starts[p] >= len(hist) / 2}
                    r["suspended"] = float(len(sent_off & regular))
                    w = {p: starts[p] / len(hist) * value[p] for p in here if p in value}
                    if sum(w.values()) > 0 and len(regular) >= 6:
                        r["importance"] = sum(x for p, x in w.items() if p not in set(hist[-1][1])) / sum(w.values())
                    r["rot_risk"] = float(np.mean(tired)) - float(np.mean(changes)) \
                        if rest <= SHORT_REST and len(tired) >= MIN_ROTATIONS else 0.0
                    if has_xi:
                        gk = [p for p in here if any((h[4], p) in keepers for h in hist)]
                        first = max(gk, key=lambda p: (starts[p], p)) if gk else None
                        if first is not None and starts[first] >= len(hist) / 2:
                            r["gk_out"] = float(first not in xi)
                        ga: dict = defaultdict(float)
                        for m in attack:
                            for p, x in m.items():
                                ga[p] += x
                        tot = sum(x for p, x in ga.items() if p in here)
                        if tot >= 5:
                            r["attack_out"] = sum(x for p, x in ga.items() if p in here and p not in xi) / tot
                        if np.isfinite(changed) and len(changes) >= context.MIN_MATCHES:
                            r["rotation"] = changed - float(np.mean(changes))
                rows.append(r)
            # from here on the match is in the past
            what = did.get((gid[k], club), {})
            if sq is not None and sq[1].sum() >= 10:
                if np.isfinite(changed):
                    changes.append(changed)
                    if rest <= SHORT_REST:
                        tired.append(changed)
                hist.append((dt[k], sq[0], set(sq[0][sq[1]]), sq[2], gid[k]))
                attack.append({p: x for p, (_, x) in what.items() if x > 0})
            if gid[k] in league_games:
                sent_off = {p for p, (o, _) in what.items() if o}
            last_day = dt[k]
    return pd.DataFrame(rows)


def attach(d: pd.DataFrame, t: dict | None = None, people=None) -> pd.DataFrame:
    """Adds <feature>_h / <feature>_a to the matches linked by context.attach (column tm_game)."""
    t = t or context.load()
    cc = club_rows(t, people or load_people()).set_index(["game_id", "club"])
    g = t["games"].set_index("game_id")
    d = d.copy()
    ok = d["tm_game"].notna()
    ids = d.loc[ok, "tm_game"].astype(int)
    for side in ("home", "away"):
        x = cc.reindex(pd.MultiIndex.from_arrays([ids, g.loc[ids, f"{side}_club_id"]]))
        for c in PRE + LINEUP:
            d[f"{c}_{side[0]}"] = np.nan
            d.loc[ok, f"{c}_{side[0]}"] = x[c].to_numpy()
    return d
