"""Rest, match load and recent form before a match, from the downloaded league results (football-data.co.uk).

Only league matches are in that source: cups and European matches are missing, so "days of rest" is an upper bound and is
labelled as such. The study with all competitions (hypothesis H6) found no proven value beyond the market price, therefore
this is information for the reader and never changes a probability."""
from __future__ import annotations

from datetime import datetime

import pandas as pd

NOTE = "league matches only: cups and European matches are not in the source, so real rest can be shorter"


def team_load(results: pd.DataFrame, league: str, team: str, start: datetime) -> dict | None:
    d = pd.Timestamp(start.date())
    m = results[(results["league"] == league) & ((results["home"] == team) | (results["away"] == team))
                & (results["date"] < d) & (results["date"] >= d - pd.Timedelta(days=365)) & results["hg"].notna()].sort_values("date")
    if m.empty:
        return None
    days = (d - m["date"]).dt.days
    last = m.tail(5)
    at_home = last["home"] == team
    gf, ga = last["hg"].where(at_home, last["ag"]), last["ag"].where(at_home, last["hg"])
    out = {"last_match": str(m["date"].iloc[-1].date()), "rest_days": int(days.iloc[-1]),
           **{f"matches_{k}d": int((days <= k).sum()) for k in (7, 14, 30)},
           "last5": {"matches": len(last), "points": int((3 * (gf > ga) + (gf == ga)).sum()), "goals_for": int(gf.sum()),
                     "goals_against": int(ga.sum()), "shots_on_target_for": None, "shots_on_target_against": None,
                     "xg_for": None, "xg_against": None}}
    if {"hst", "ast"} <= set(last.columns) and last[["hst", "ast"]].notna().all(axis=None):
        out["last5"]["shots_on_target_for"] = int(last["hst"].where(at_home, last["ast"]).sum())
        out["last5"]["shots_on_target_against"] = int(last["ast"].where(at_home, last["hst"]).sum())
    if {"hxg", "axg"} <= set(last.columns) and last[["hxg", "axg"]].notna().all(axis=None):      # only when all of them have it
        out["last5"]["xg_for"] = round(float(last["hxg"].where(at_home, last["axg"]).sum()), 2)
        out["last5"]["xg_against"] = round(float(last["axg"].where(at_home, last["hxg"]).sum()), 2)
    return out


def match_load(results: pd.DataFrame | None, league: str | None, home: str | None, away: str | None, start: datetime) -> dict:
    if results is None or results.empty or not (league and home and away):
        return {"available": False, "reason": "no results are downloaded for these teams"}
    h, a = team_load(results, league, home, start), team_load(results, league, away, start)
    if h is None or a is None:
        return {"available": False, "reason": "no played match of one of the teams in the last year"}
    return {"available": True, "home": h, "away": a, "rest_difference": h["rest_days"] - a["rest_days"], "note": NOTE}
