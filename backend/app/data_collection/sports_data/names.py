"""Matching bookmaker team/player/league names to the statistical datasets.

A match is accepted only when it is unambiguous; otherwise the event is
skipped (better no bet than a bet on the wrong team's statistics). Users can
add aliases in data/aliases.json: {"teams": {"bookmaker name": "dataset name"}}.
"""
from __future__ import annotations

import difflib
import json
import re
import unicodedata
from pathlib import Path

from ...config import CONFIG

STOP = {"fc", "cf", "afc", "sc", "ac", "fk", "sk", "the", "club", "de", "cd", "ud", "sd", "rc", "ss", "as", "us",
        "calcio", "1909", "1899", "1846", "1904", "1910", "fsv", "vfl", "vfb", "tsg", "bv", "ssc", "ogc", "losc",
        "stade", "sv", "ca", "sl", "cp"}

# bookmaker / common name -> football-data.co.uk name (after normalisation of the key)
TEAM_ALIASES = {
    "manchester united": "Man United", "man utd": "Man United", "manchester city": "Man City",
    "nottingham forest": "Nott'm Forest", "nottingham": "Nott'm Forest", "wolverhampton": "Wolves",
    "wolverhampton wanderers": "Wolves", "newcastle united": "Newcastle", "tottenham hotspur": "Tottenham",
    "west ham united": "West Ham", "brighton hove albion": "Brighton", "sheffield wednesday": "Sheffield Weds",
    "sheffield united": "Sheffield United", "queens park rangers": "QPR", "west bromwich": "West Brom",
    "west bromwich albion": "West Brom", "leeds united": "Leeds", "leicester city": "Leicester",
    "atletico madrid": "Ath Madrid", "atl madrid": "Ath Madrid", "athletic bilbao": "Ath Bilbao",
    "athletic club": "Ath Bilbao", "real betis": "Betis", "real sociedad": "Sociedad", "celta vigo": "Celta",
    "espanyol": "Espanol", "rayo vallecano": "Vallecano", "deportivo alaves": "Alaves",
    "borussia monchengladbach": "M'gladbach", "monchengladbach": "M'gladbach", "gladbach": "M'gladbach",
    "eintracht frankfurt": "Ein Frankfurt", "koln": "FC Koln", "cologne": "FC Koln", "bayern munchen": "Bayern Munich",
    "bayern": "Bayern Munich", "bayer leverkusen": "Leverkusen", "borussia dortmund": "Dortmund",
    "rb leipzig": "RB Leipzig", "mainz": "Mainz", "mainz 05": "Mainz", "hertha berlin": "Hertha",
    "union berlin": "Union Berlin", "werder bremen": "Werder Bremen", "heidenheim": "Heidenheim",
    "inter milan": "Inter", "internazionale": "Inter", "ac milan": "Milan", "hellas verona": "Verona",
    "as roma": "Roma", "paris saint germain": "Paris SG", "paris sg": "Paris SG", "psg": "Paris SG",
    "saint etienne": "St Etienne", "olympique marseille": "Marseille", "olympique lyon": "Lyon",
    "psv": "PSV Eindhoven", "az alkmaar": "AZ Alkmaar", "sporting lisbon": "Sp Lisbon", "sporting cp": "Sp Lisbon",
    "sporting braga": "Sp Braga", "braga": "Sp Braga", "vitoria guimaraes": "Guimaraes",
}

LEAGUE_ALIASES = {
    "E0": ["premier league", "england premier league", "engleska 1", "engleska premijer liga", "premijer liga"],
    "E1": ["championship", "england championship", "engleska 2"],
    "SP1": ["la liga", "laliga", "spanija 1", "primera division", "spain la liga"],
    "D1": ["bundesliga", "nemacka 1", "germany bundesliga"],
    "I1": ["serie a", "italija 1", "italy serie a"],
    "F1": ["ligue 1", "francuska 1", "france ligue 1"],
    "N1": ["eredivisie", "holandija 1", "netherlands eredivisie"],
    "P1": ["primeira liga", "liga portugal", "portugalija 1"],
}


def normalize(name: str) -> str:
    s = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode()
    s = s.lower().replace("&", " ").replace("'", "")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    toks = [t for t in s.split() if t not in STOP]
    return " ".join(toks).strip()


def load_user_aliases(path: Path | None = None) -> dict:
    p = path or (CONFIG.data_dir / "aliases.json")
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


class NameMatcher:
    def __init__(self, candidates: list[str], aliases: dict[str, str] | None = None, cutoff: float = 0.86,
                 margin: float = 0.04):
        self.candidates = list(dict.fromkeys(candidates))
        self.by_norm: dict[str, str] = {}
        for c in self.candidates:
            self.by_norm.setdefault(normalize(c), c)
        self.aliases = {normalize(k): v for k, v in {**TEAM_ALIASES, **(aliases or {})}.items()}
        self.cutoff = cutoff
        self.margin = margin

    def match(self, name: str) -> tuple[str | None, float, str]:
        n = normalize(name)
        if n in self.by_norm:
            return self.by_norm[n], 1.0, "exact"
        if n in self.aliases and self.aliases[n] in self.candidates:
            return self.aliases[n], 1.0, "alias"
        # tennis-style "Djokovic N." <-> "Novak Djokovic"
        toks = n.split()
        if len(toks) >= 2:
            alt = f"{toks[-1]} {toks[0][0]}"
            if alt in self.by_norm:
                return self.by_norm[alt], 0.95, "player-name-format"
        scores = sorted(((difflib.SequenceMatcher(None, n, k).ratio(), k) for k in self.by_norm), reverse=True)
        if not scores:
            return None, 0.0, "no-candidates"
        best, second = scores[0], scores[1] if len(scores) > 1 else (0.0, "")
        # containment (e.g. "Brentford" vs "Brentford FC") is strong evidence
        if len(n) >= 4 and sum(1 for _, k in scores if (n in k or k in n) and len(k) >= 4) == 1:
            k = next(k for _, k in scores if (n in k or k in n) and len(k) >= 4)
            return self.by_norm[k], 0.9, "containment"
        if best[0] >= self.cutoff and best[0] - second[0] >= self.margin:
            return self.by_norm[best[1]], round(best[0], 3), "fuzzy"
        return None, round(best[0], 3), "ambiguous-or-unknown"


def league_code(name: str | None) -> str | None:
    if not name:
        return None
    n = normalize(name)
    for code, names in LEAGUE_ALIASES.items():
        if any(normalize(a) == n or normalize(a) in n for a in names):
            return code
    return None
