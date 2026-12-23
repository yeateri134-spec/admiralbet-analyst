"""football-data.co.uk loader (free historical results, match stats and odds).

Per league/season CSV: https://www.football-data.co.uk/mmz4281/{SSSS}/{LEAGUE}.csv
Upcoming fixtures with odds: https://www.football-data.co.uk/fixtures.csv

Columns used (see https://www.football-data.co.uk/notes.txt):
  Date, Time, HomeTeam, AwayTeam, FTHG, FTAG, HS, AS, HST, AST, HxG, AxG (xG only since 2026/27, not in every league),
  B365H/D/A (pre-match, collected ~Fri/Tue), B365CH/CD/CA (closing),
  PSH/PSD/PSA (Pinnacle pre-match), PSCH/PSCD/PSCA (Pinnacle closing),
  B365>2.5/<2.5, P>2.5/<2.5, PC>2.5/PC<2.5, B365C>2.5/<2.5, Avg*/Max*.
These columns are what allow an honest backtest: bets are priced at pre-match
odds and Closing Line Value is measured against Pinnacle closing odds.
"""
from __future__ import annotations

import io
import time
from datetime import date

import pandas as pd

from ...config import CONFIG
from ..http import PoliteHttp

BASE = "https://www.football-data.co.uk"

COLMAP = {
    "HomeTeam": "home", "AwayTeam": "away", "FTHG": "hg", "FTAG": "ag",
    "HS": "hs", "AS": "as", "HST": "hst", "AST": "ast", "HxG": "hxg", "AxG": "axg",
    "B365H": "bk_1", "B365D": "bk_x", "B365A": "bk_2",
    "B365CH": "bkc_1", "B365CD": "bkc_x", "B365CA": "bkc_2",
    "PSH": "pin_1", "PSD": "pin_x", "PSA": "pin_2",
    "PSCH": "pinc_1", "PSCD": "pinc_x", "PSCA": "pinc_2",
    "AvgH": "avg_1", "AvgD": "avg_x", "AvgA": "avg_2",
    "MaxH": "max_1", "MaxD": "max_x", "MaxA": "max_2",
    "B365>2.5": "bk_o25", "B365<2.5": "bk_u25", "B365C>2.5": "bkc_o25", "B365C<2.5": "bkc_u25",
    "P>2.5": "pin_o25", "P<2.5": "pin_u25", "PC>2.5": "pinc_o25", "PC<2.5": "pinc_u25",
    "Avg>2.5": "avg_o25", "Avg<2.5": "avg_u25",
    # closing averages/maxima (the only odds in the "extra leagues" files)
    "AvgCH": "avgc_1", "AvgCD": "avgc_x", "AvgCA": "avgc_2", "MaxCH": "maxc_1", "MaxCD": "maxc_x", "MaxCA": "maxc_2",
}
# Lower divisions in the standard per-season format (pre-match Bet365 odds available).
LOWER_LEAGUES = ["E2", "E3", "EC", "SC0", "SC1", "SC2", "SC3", "B1", "G1", "T1", "SP2", "D2", "I2", "F2"]
# "Extra leagues": one file per country with all seasons, closing odds only (Pinnacle/avg/max/Bet365 closing).
EXTRA_LEAGUES = ["ARG", "AUT", "BRA", "CHN", "DNK", "FIN", "IRL", "JPN", "MEX", "NOR", "POL", "ROU", "SWE", "SWZ", "USA"]
NUMERIC = [v for k, v in COLMAP.items() if v not in ("home", "away")]


def season_code(start_year: int) -> str:
    return f"{start_year % 100:02d}{(start_year + 1) % 100:02d}"


def current_season_start(today: date | None = None) -> int:
    today = today or date.today()
    return today.year if today.month >= 7 else today.year - 1


def read_raw(raw: bytes) -> pd.DataFrame:
    df = pd.read_csv(io.BytesIO(raw), encoding="latin-1", encoding_errors="replace", on_bad_lines="skip")
    df.columns = [str(c).replace("\ufeff", "").replace("ï»¿", "").strip() for c in df.columns]
    return df.dropna(axis=1, how="all")


def parse_csv(raw: bytes, league: str, season: str) -> pd.DataFrame:
    return parse_df(read_raw(raw), league, season)


def parse_df(df: pd.DataFrame, league: str | None, season: str) -> pd.DataFrame:
    """league=None -> take it from the file's Div column (fixtures.csv)."""
    if "HomeTeam" not in df.columns and "Home" in df.columns:   # some extra-league files
        df = df.rename(columns={"Home": "HomeTeam", "Away": "AwayTeam", "HG": "FTHG", "AG": "FTAG"})
    if "Date" not in df.columns or "HomeTeam" not in df.columns:
        return pd.DataFrame()
    out = df.rename(columns=COLMAP).copy()
    out["date"] = pd.to_datetime(df["Date"], dayfirst=True, errors="coerce")
    if "Time" in df.columns:
        out["kickoff"] = pd.to_datetime(df["Date"] + " " + df["Time"].fillna("15:00"), dayfirst=True, errors="coerce")
    out["league"] = df["Div"] if league is None and "Div" in df.columns else league
    out["season"] = season
    keep = ["league", "season", "date"] + (["kickoff"] if "kickoff" in out else []) + \
           [c for c in ["home", "away"] + NUMERIC if c in out.columns]
    out = out[keep].dropna(subset=["date", "home", "away"])
    for c in NUMERIC:
        if c in out.columns:
            out[c] = pd.to_numeric(out[c], errors="coerce")
    out["home"] = out["home"].astype(str).str.strip()
    out["away"] = out["away"].astype(str).str.strip()
    return out.reset_index(drop=True)


class FootballDataUK:
    def __init__(self, http: PoliteHttp | None = None):
        self.http = http or PoliteHttp(min_interval_s=1.5)
        self.dir = CONFIG.raw_dir / "football"
        self.dir.mkdir(parents=True, exist_ok=True)

    def _file(self, league: str, season: str):
        return self.dir / f"{league}_{season}.csv"

    def download(self, leagues: list[str], seasons: list[str], refresh_current: bool = True,
                 log=print, newer_than: float | None = None) -> list[str]:
        """newer_than: files of any season saved before this time (seconds since 1970) are downloaded again."""
        cur = season_code(current_season_start())
        fetched = []
        for s in seasons:
            for lg in leagues:
                f = self._file(lg, s)
                stale = (s == cur and refresh_current and (not f.exists() or time.time() - f.stat().st_mtime > 6 * 3600))
                stale = stale or (newer_than is not None and f.exists() and f.stat().st_mtime < newer_than)
                if f.exists() and not stale:
                    continue
                raw = self.http.get(f"{BASE}/mmz4281/{s}/{lg}.csv")
                f.write_bytes(raw)
                fetched.append(f.name)
                log(f"downloaded {lg} {s} ({len(raw)} bytes)")
        return fetched

    def load(self, leagues: list[str] | None = None, seasons: list[str] | None = None) -> pd.DataFrame:
        frames = []
        for f in sorted(self.dir.glob("*_*.csv")):
            if f.stem == "fixtures":
                continue
            lg, s = f.stem.rsplit("_", 1)
            if (leagues and lg not in leagues) or (seasons and s not in seasons):
                continue
            df = parse_csv(f.read_bytes(), lg, s)
            if not df.empty:
                frames.append(df)
        if not frames:
            return pd.DataFrame(columns=["league", "season", "date", "home", "away", "hg", "ag"])
        return pd.concat(frames, ignore_index=True).sort_values(["date", "league"]).reset_index(drop=True)

    # ---------------------------------------------------------------- extra leagues
    def download_extra(self, codes: list[str], log=print) -> list[str]:
        d = CONFIG.raw_dir / "football_extra"
        d.mkdir(parents=True, exist_ok=True)
        got = []
        for c in codes:
            raw = self.http.get(f"{BASE}/new/{c}.csv", max_age_s=12 * 3600)
            (d / f"{c}.csv").write_bytes(raw)
            got.append(c)
            log(f"downloaded extra league {c} ({len(raw)} bytes)")
        return got

    def load_extra(self, codes: list[str] | None = None, min_season_start: int = 2017) -> pd.DataFrame:
        """Extra-league files -> same columns as `load`. season = start year of the season label
        ("2024/2025" -> "2024", "2024" -> "2024")."""
        d = CONFIG.raw_dir / "football_extra"
        frames = []
        for f in sorted(d.glob("*.csv")) if d.exists() else []:
            if codes and f.stem not in codes:
                continue
            raw = read_raw(f.read_bytes())
            if raw.empty or "Season" not in raw.columns:
                continue
            raw["Season"] = raw["Season"].astype(str).str.slice(0, 4)
            for season, g in raw.groupby("Season"):
                if not season.isdigit() or int(season) < min_season_start:
                    continue
                df = parse_df(g.drop(columns=["Div"], errors="ignore"), f.stem, season)
                if not df.empty:
                    frames.append(df)
        if not frames:
            return pd.DataFrame(columns=["league", "season", "date", "home", "away", "hg", "ag"])
        return pd.concat(frames, ignore_index=True).sort_values(["date", "league"]).reset_index(drop=True)

    def fixtures(self, max_age_s: int = 3 * 3600) -> pd.DataFrame:
        """Upcoming fixtures with reference odds (incl. Pinnacle) for the main leagues."""
        raw = self.http.get(f"{BASE}/fixtures.csv", max_age_s=max_age_s)
        df = read_raw(raw)
        return df if df.empty else parse_df(df, None, "upcoming")

    def available(self) -> dict:
        files = sorted(p.name for p in self.dir.glob("*_*.csv"))
        return {"files": files, "n_files": len(files)}


def seasons_for(back: int, today: date | None = None) -> list[str]:
    cur = current_season_start(today)
    return [season_code(y) for y in range(cur - back, cur + 1)]
