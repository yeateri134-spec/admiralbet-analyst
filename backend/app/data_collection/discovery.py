"""Automatic discovery of upcoming football matches, with other bookmakers' prices as a reference.

Source: the public fixtures file of football-data.co.uk (no key, the publisher of the data the model is trained on).
It lists the coming round of about 20 divisions with the prices of several bookmakers. It has NO AdmiralBet price.
Times in the file are UK local time. A match without a kick-off time is counted and left out: no time is assumed.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd

from ..db import Database
from .archive import iso, resolve_event, store_market
from .odds_quality import mark_duplicates
from .sports_data.football_data_uk import BASE, FootballDataUK, current_season_start, read_raw, season_code
from .sports_data.names import LEAGUES, league_name

SOURCE = "football_data_uk"
UK = ZoneInfo("Europe/London")
WINDOW_DAYS = 10
# column stem in the file -> bookmaker name shown in the app
BOOKS = {"B365": "bet365", "BFD": "betfred", "BV": "betvictor", "BW": "bwin", "PP": "paddypower", "SKB": "skybet",
         "PS": "pinnacle", "WH": "williamhill", "IW": "interwetten", "VC": "betvictor", "LB": "ladbrokes", "CL": "coral",
         "1XB": "1xbet", "BMGM": "betmgm", "BFE": "betfair_exchange", "Avg": "market_average", "Max": "market_maximum"}
OU_STEM = {"B365": "B365", "PS": "P", "Avg": "Avg", "Max": "Max", "BFE": "BFE"}


def _price(row, col: str) -> float | None:
    v = pd.to_numeric(row.get(col), errors="coerce") if col in row else None
    return float(v) if v is not None and pd.notna(v) and 1.0 < float(v) <= 1000 else None


def parse_fixtures(raw: bytes, leagues: list[str], now: datetime) -> dict:
    """{"fixtures": [...], "skipped": {reason: n}, "other_leagues": n}. Pure function."""
    df = read_raw(raw)
    out, skipped, other = [], {}, 0
    if not {"Div", "Date", "HomeTeam", "AwayTeam"} <= set(df.columns):
        return {"fixtures": [], "skipped": {"unexpected file layout": 1}, "other_leagues": 0, "rows": len(df)}

    def skip(why):
        skipped[why] = skipped.get(why, 0) + 1

    for row in df.to_dict("records"):
        div = str(row["Div"]).strip()
        if div not in leagues or div not in LEAGUES:
            other += 1
            continue
        home, away = str(row["HomeTeam"]).strip(), str(row["AwayTeam"]).strip()
        if not home or not away or "nan" in (home, away) or home == away:
            skip("team names missing")
            continue
        t = str(row.get("Time") or "").strip()
        try:
            local = datetime.strptime(f"{str(row['Date']).strip()} {t}", "%d/%m/%Y %H:%M").replace(tzinfo=UK)
        except ValueError:
            skip("no kick-off time in the file")
            continue
        start = local.astimezone(timezone.utc)
        if start <= now:
            skip("already started")
            continue
        if start > now + timedelta(days=WINDOW_DAYS):
            skip(f"more than {WINDOW_DAYS} days ahead")
            continue
        prices: dict[str, list] = {}
        for stem, book in BOOKS.items():
            for sel, sfx in (("1", "H"), ("X", "D"), ("2", "A")):
                v = _price(row, stem + sfx)
                if v:
                    prices.setdefault(book, []).append({"market": "1X2", "selection": sel, "line": None, "odds": v})
            o = OU_STEM.get(stem)
            for sel, sfx in (("O", ">2.5"), ("U", "<2.5")) if o else ():
                v = _price(row, o + sfx)
                if v:
                    prices.setdefault(book, []).append({"market": "OU", "selection": sel, "line": 2.5, "odds": v})
        out.append({"league": div, "home": home, "away": away, "start": start, "prices": prices})
    return {"fixtures": out, "skipped": skipped, "other_leagues": other, "rows": len(df)}


def discover_football(db: Database, leagues: list[str], *, fd: FootballDataUK | None = None, max_age_s: int = 3600,
                      now: datetime | None = None, log=print) -> dict:
    """Downloads the fixtures file and stores its matches and reference prices. Raises SourceError/SourceBlocked."""
    now = now or datetime.now(timezone.utc)
    fd = fd or FootballDataUK()
    url = f"{BASE}/fixtures.csv"
    raw = fd.http.get(url, max_age_s=max_age_s)
    lm = fd.http.last_modified(url)
    published = iso(lm) if lm else None
    p = parse_fixtures(raw, leagues, now)
    out = {"rows": p["rows"], "fixtures": len(p["fixtures"]), "skipped": p["skipped"], "other_leagues": p["other_leagues"],
           "published_at": published, "new_events": 0, "linked": 0, "moved": [], "new_prices": 0, "unchanged_prices": 0}
    seen_at = min(published, iso(now)) if published else iso(now)
    season = season_code(current_season_start(now.date()))
    for f in p["fixtures"]:
        mapping = {"dataset": "football-data.co.uk", "league": f["league"], "home": f["home"], "away": f["away"],
                   "match_scores": [1.0, 1.0]}
        r = resolve_event(db, SOURCE, f"{f['league']}|{season}|{f['home']}|{f['away']}", sport="football",
                          league=league_name(f["league"]), home=f["home"], away=f["away"], start=f["start"],
                          mapping=mapping)
        out["new_events"] += r["created"]
        out["linked"] += not r["created"]
        if r["moved"]:
            out["moved"].append({"event_id": r["event_id"], "match": f"{f['home']} - {f['away']}", **r["moved"]})
        for book, prices in f["prices"].items():
            s = store_market(db, r["event_id"], provider=SOURCE, bookmaker=book, prices=prices, seen_at=seen_at,
                             source_ts=published, origin="file")
            out["new_prices"] += s["new"]
            out["unchanged_prices"] += s["unchanged"]
    out["duplicates"] = mark_duplicates(db, now)
    log(f"fixtures: {out['fixtures']} upcoming in the chosen leagues ({out['new_events']} new), "
        f"{out['new_prices']} new reference prices; file published {published or 'at an unknown time'}")
    return out
