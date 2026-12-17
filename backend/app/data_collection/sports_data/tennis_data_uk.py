"""tennis-data.co.uk loader (ATP/WTA results with surface, ranks and odds).

ATP: https://www.tennis-data.co.uk/{YYYY}/{YYYY}.xlsx    WTA: https://www.tennis-data.co.uk/{YYYY}w/{YYYY}.xlsx
Columns: Date, Tournament, Series/Tier, Court, Surface, Round, Best of, Winner, Loser,
WRank, LRank, Comment, B365W/B365L, PSW/PSL (Pinnacle), MaxW/MaxL, AvgW/AvgL.
Serve/return statistics are not part of this source.
"""
from __future__ import annotations

import io
from datetime import date

import pandas as pd

from ...config import CONFIG
from ..http import PoliteHttp

BASE = "https://www.tennis-data.co.uk"

COLMAP = {"Winner": "winner", "Loser": "loser", "Surface": "surface", "Tournament": "tournament",
          "Round": "round", "Best of": "best_of", "WRank": "wrank", "LRank": "lrank", "Comment": "comment",
          "B365W": "bk_w", "B365L": "bk_l", "PSW": "pin_w", "PSL": "pin_l", "AvgW": "avg_w", "AvgL": "avg_l",
          "MaxW": "max_w", "MaxL": "max_l"}


def parse_xlsx(raw: bytes, tour: str) -> pd.DataFrame:
    df = pd.read_excel(io.BytesIO(raw))
    out = df.rename(columns=COLMAP)
    out["date"] = pd.to_datetime(df["Date"], errors="coerce")
    out["tour"] = tour
    keep = ["date", "tour"] + [v for v in COLMAP.values() if v in out.columns]
    out = out[keep].dropna(subset=["date", "winner", "loser", "surface"])
    for c in ("best_of", "wrank", "lrank", "bk_w", "bk_l", "pin_w", "pin_l", "avg_w", "avg_l", "max_w", "max_l"):
        if c in out.columns:
            out[c] = pd.to_numeric(out[c], errors="coerce")
    out["best_of"] = out["best_of"].fillna(3).astype(int)
    out["winner"] = out["winner"].astype(str).str.strip()
    out["loser"] = out["loser"].astype(str).str.strip()
    return out.reset_index(drop=True)


class TennisDataUK:
    def __init__(self, http: PoliteHttp | None = None):
        self.http = http or PoliteHttp(min_interval_s=1.5)
        self.dir = CONFIG.raw_dir / "tennis"
        self.dir.mkdir(parents=True, exist_ok=True)

    def download(self, years: list[int], tours=("atp", "wta"), log=print) -> list[str]:
        fetched = []
        this_year = date.today().year
        for y in years:
            for t in tours:
                f = self.dir / f"{t}_{y}.xlsx"
                if f.exists() and y < this_year:
                    continue
                url = f"{BASE}/{y}/{y}.xlsx" if t == "atp" else f"{BASE}/{y}w/{y}.xlsx"
                raw = self.http.get(url, max_age_s=6 * 3600)
                f.write_bytes(raw)
                fetched.append(f.name)
                log(f"downloaded {t} {y} ({len(raw)} bytes)")
        return fetched

    def load(self, tours=("atp", "wta")) -> pd.DataFrame:
        frames = []
        for f in sorted(self.dir.glob("*.xlsx")):
            t = f.stem.split("_")[0]
            if t in tours:
                frames.append(parse_xlsx(f.read_bytes(), t))
        if not frames:
            return pd.DataFrame(columns=["date", "tour", "winner", "loser", "surface"])
        return pd.concat(frames, ignore_index=True).sort_values("date").reset_index(drop=True)
