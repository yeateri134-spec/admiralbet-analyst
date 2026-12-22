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

# football-data.co.uk code -> (country, tier, display name, accepted names). A name is accepted only when it consists
# of exactly these words (in any order, season and round numbers ignored): "2. Bundesliga" is D2 and "Austrian
# Bundesliga" is unknown, never D1.
LEAGUES: dict[str, tuple[str, int, str, tuple[str, ...]]] = {
    "E0": ("england", 1, "England Premier League", ("premier league", "english premier league", "epl", "engleska 1",
                                                    "engleska premijer liga", "premijer liga", "engleska 1 liga")),
    "E1": ("england", 2, "England Championship", ("championship", "english championship", "engleska 2",
                                                  "engleska 2 liga", "engleska championship")),
    "E2": ("england", 3, "England League One", ("english league one", "engleska 3", "engleska 3 liga")),
    "E3": ("england", 4, "England League Two", ("english league two", "engleska 4", "engleska 4 liga")),
    "EC": ("england", 5, "England National League", ("english national league", "engleska 5", "engleska 5 liga")),
    "SC0": ("scotland", 1, "Scotland Premiership", ("scottish premiership", "skotska 1", "skotska 1 liga")),
    "SC1": ("scotland", 2, "Scotland Championship", ("scottish championship", "skotska 2", "skotska 2 liga")),
    "SC2": ("scotland", 3, "Scotland League One", ("scottish league one", "skotska 3", "skotska 3 liga")),
    "SC3": ("scotland", 4, "Scotland League Two", ("scottish league two", "skotska 4", "skotska 4 liga")),
    "D1": ("germany", 1, "Germany Bundesliga", ("bundesliga", "german bundesliga", "nemacka 1", "nemacka 1 liga",
                                                "nemacka bundesliga", "1 bundesliga")),
    "D2": ("germany", 2, "Germany 2. Bundesliga", ("2 bundesliga", "german 2 bundesliga", "nemacka 2",
                                                   "nemacka 2 liga", "nemacka 2 bundesliga")),
    "SP1": ("spain", 1, "Spain LaLiga", ("la liga", "laliga", "spanija 1", "spanija 1 liga", "primera division",
                                         "spain la liga", "spain primera division", "laliga ea sports")),
    "SP2": ("spain", 2, "Spain LaLiga 2", ("la liga 2", "laliga 2", "spanija 2", "spanija 2 liga",
                                           "segunda division", "spain segunda division", "laliga hypermotion")),
    "I1": ("italy", 1, "Italy Serie A", ("serie a", "italian serie a", "italija 1", "italija 1 liga",
                                         "italija serie a")),
    "I2": ("italy", 2, "Italy Serie B", ("serie b", "italian serie b", "italija 2", "italija 2 liga",
                                         "italija serie b")),
    "F1": ("france", 1, "France Ligue 1", ("ligue 1", "french ligue 1", "francuska 1", "francuska 1 liga")),
    "F2": ("france", 2, "France Ligue 2", ("ligue 2", "french ligue 2", "francuska 2", "francuska 2 liga")),
    "N1": ("netherlands", 1, "Netherlands Eredivisie", ("eredivisie", "dutch eredivisie", "holandija 1",
                                                        "holandija 1 liga")),
    "B1": ("belgium", 1, "Belgium Pro League", ("jupiler pro league", "belgian pro league", "belgija 1",
                                                "belgija 1 liga", "belgium first division a",
                                                "belgium jupiler pro league")),
    "P1": ("portugal", 1, "Portugal Primeira Liga", ("primeira liga", "liga portugal", "portugalija 1",
                                                     "portugalija 1 liga", "portuguese primeira liga")),
    "T1": ("turkey", 1, "Turkey Super Lig", ("super lig", "turkish super lig", "turska 1", "turska 1 liga",
                                             "turkiye super lig")),
    "G1": ("greece", 1, "Greece Super League", ("greek super league", "grcka 1", "grcka 1 liga",
                                                "greece super league 1")),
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


_ROUND = re.compile(r"\b(?:round|kolo|matchday|md|week|gameweek)\s*\d+\b|\b\d+\s*(?:round|kolo)\b")
_SEASON = re.compile(r"\b(?:19|20)\d\d(?:\s+\d\d(?:\d\d)?)?\b|\b\d\d\s+\d\d\b")


def _league_words(name: str) -> frozenset:
    s = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    s = _SEASON.sub(" ", _ROUND.sub(" ", s))
    return frozenset(s.split())


_LEAGUE_BY_WORDS: dict[frozenset, str] = {}
for _code, (_country, _tier, _display, _names) in LEAGUES.items():
    for _n in (_display, _code, *_names):
        _LEAGUE_BY_WORDS.setdefault(_league_words(_n), _code)


def league_code(name: str | None) -> str | None:
    """The dataset league a bookmaker's league name means, or None. The words must match completely: a name that
    only contains a known name ("2. Bundesliga", "Austrian Bundesliga", "Brazil Serie A") is not that league."""
    return _LEAGUE_BY_WORDS.get(_league_words(name)) if name else None


def league_name(code: str) -> str:
    return LEAGUES[code][2] if code in LEAGUES else code


def canonical_team(name: str, aliases: dict[str, str] | None = None) -> str:
    """Normalised identity of a team name after the known aliases ("Manchester United" and "Man United" are equal)."""
    n = normalize(str(name).replace(".", ""))
    for k, v in (aliases or {}).items():
        if normalize(k) == n:
            return normalize(v)
    return normalize(_ALIAS_TABLE[n]) if n in _ALIAS_TABLE else n


_ALIAS_TABLE = {normalize(_k): _v for _k, _v in TEAM_ALIASES.items()}
