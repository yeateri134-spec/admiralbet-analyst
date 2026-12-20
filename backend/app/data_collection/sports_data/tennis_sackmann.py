"""Jeff Sackmann's ATP/WTA match data (tour-level results with serve/return statistics).

Source: the original repositories github.com/JeffSackmann/tennis_atp and tennis_wta no longer
serve files, so the loader reads the archival mirror on Hugging Face
(huggingface.co/datasets/Aneeshers/tennis-sackmann-archive), which keeps Sackmann's original
README files for provenance.

License: CC BY-NC-SA 4.0 (attribution: Jeff Sackmann / Tennis Abstract). Non-commercial use only;
derived datasets must carry the same license. This project is a personal, non-commercial tool.

Limits (stated in the UI and docs):
* no bookmaker odds -> the data validates the model's accuracy and calibration, but not
  "model vs market"; recommendations need market evidence from a source with odds;
* the archive currently ends in early 2026 -> not fresh enough for current predictions;
* only the tournament start date is given; match dates are approximated from the round.
"""
from __future__ import annotations

import pandas as pd

from ...config import CONFIG
from ..http import PoliteHttp

BASE = "https://huggingface.co/datasets/Aneeshers/tennis-sackmann-archive/resolve/main"
ROUND_DAY = {"R128": 0, "R64": 1, "R32": 2, "R16": 3, "QF": 4, "SF": 5, "F": 6, "RR": 2, "BR": 6, "ER": 1}
LEVELS = {"G", "M", "A", "F", "O", "P", "PM", "I", "W"}   # tour-level main draws; Davis/BJK Cup (D) excluded


def _comment(score: str) -> str:
    s = str(score or "").upper()
    if "W/O" in s or "WALKOVER" in s:
        return "Walkover"
    if "RET" in s:
        return "Retired"
    if "DEF" in s:
        return "Disqualified"
    return "Completed"


def parse_csv(df: pd.DataFrame, tour: str) -> pd.DataFrame:
    df = df[df["tourney_level"].astype(str).isin(LEVELS)].copy()
    start = pd.to_datetime(df["tourney_date"].astype(str), format="%Y%m%d", errors="coerce")
    mult = df["best_of"].fillna(3).astype(int).map({5: 2}).fillna(1)   # slams last two weeks
    off = df["round"].map(ROUND_DAY).fillna(3) * mult
    out = pd.DataFrame({
        "date": start + pd.to_timedelta(off, unit="D"),
        "tour": tour,
        "tournament": df["tourney_name"],
        "level": df["tourney_level"],
        "round": df["round"],
        "surface": df["surface"],
        "best_of": df["best_of"].fillna(3).astype(int),
        "winner": df["winner_name"].astype(str).str.strip(),
        "loser": df["loser_name"].astype(str).str.strip(),
        "wrank": pd.to_numeric(df["winner_rank"], errors="coerce"),
        "lrank": pd.to_numeric(df["loser_rank"], errors="coerce"),
        "comment": df["score"].map(_comment),
        "score": df["score"],
        "match_num": df["match_num"],
    })
    for side, p in (("w", "w_"), ("l", "l_")):
        for c in ("svpt", "1stIn", "1stWon", "2ndWon", "ace", "df", "bpFaced", "bpSaved"):
            if p + c in df.columns:
                out[f"{side}_{c}"] = pd.to_numeric(df[p + c], errors="coerce")
    out = out.dropna(subset=["date", "winner", "loser", "surface"])
    return out.sort_values(["date", "match_num"]).reset_index(drop=True)


class TennisSackmann:
    def __init__(self, http: PoliteHttp | None = None):
        self.http = http or PoliteHttp(min_interval_s=1.0)
        self.dir = CONFIG.raw_dir / "tennis_sackmann"
        self.dir.mkdir(parents=True, exist_ok=True)

    def download(self, years: list[int], tours=("atp", "wta"), log=print) -> list[str]:
        got = []
        for y in years:
            for t in tours:
                f = self.dir / f"{t}_matches_{y}.csv"
                raw = self.http.get(f"{BASE}/{t}/{t}_matches_{y}.csv", max_age_s=24 * 3600)
                f.write_bytes(raw)
                got.append(f.name)
                log(f"downloaded {f.name} ({len(raw)} bytes)")
        return got

    def load(self, tours=("atp", "wta"), years: list[int] | None = None) -> pd.DataFrame:
        frames = []
        for f in sorted(self.dir.glob("*_matches_*.csv")):
            t, _, y = f.stem.split("_")
            if t not in tours or (years and int(y) not in years):
                continue
            frames.append(parse_csv(pd.read_csv(f, low_memory=False), t))
        if not frames:
            return pd.DataFrame(columns=["date", "tour", "winner", "loser", "surface"])
        return pd.concat(frames, ignore_index=True).sort_values(["date", "match_num"]).reset_index(drop=True)
