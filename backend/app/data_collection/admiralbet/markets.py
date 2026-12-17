"""Mapping AdmiralBet / Serbian-bookmaker market and selection naming to canonical markets.

Serbian bookmakers commonly use: 1, X, 2 (konačan ishod), 1X, X2, 12 (dupla šansa),
GG / NG or GG / IGG (oba tima daju gol), and goal ranges such as 0-2 (= under 2.5),
3+ (= over 2.5), 0-1 / 2+ (1.5), 0-3 / 4+ (3.5), 0-4 / 5+ (4.5).
"""
from __future__ import annotations

import re
import unicodedata

MARKET_NAME_ALIASES = {
    "1x2": "1X2", "konacan ishod": "1X2", "ishod": "1X2", "final result": "1X2", "full time result": "1X2",
    "dupla sansa": "DC", "double chance": "DC", "dc": "DC",
    "ukupno golova": "OU", "ukupno": "OU", "total goals": "OU", "over under": "OU", "ou": "OU", "golovi": "OU",
    "oba tima daju gol": "BTTS", "gg ng": "BTTS", "btts": "BTTS", "both teams to score": "BTTS",
    "pobednik": "ML", "pobednik meca": "ML", "match winner": "ML", "winner": "ML", "ml": "ML", "konacni pobednik": "ML",
    "ukupno poena": "TOTAL", "total points": "TOTAL", "total": "TOTAL",
    "hendikep": "SPREAD", "handicap": "SPREAD", "spread": "SPREAD",
}


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()
    s = s.replace("đ", "dj")
    return re.sub(r"[^a-z0-9+\-. ]+", " ", s).strip()


def canonical_market(name: str | None) -> str | None:
    if not name:
        return None
    n = re.sub(r"\s+", " ", _norm(name).replace("/", " ").replace("-", " "))
    if n.upper() in ("1X2", "DC", "OU", "BTTS", "ML", "TOTAL", "SPREAD"):
        return n.upper()
    return MARKET_NAME_ALIASES.get(n)


RANGE_RE = re.compile(r"^(\d+)\s*-\s*(\d+)$")
PLUS_RE = re.compile(r"^(\d+)\s*\+$")


def canonical_selection(market: str | None, selection: str, line: float | None = None
                        ) -> tuple[str, str, float | None] | None:
    """Returns (market, selection, line) or None if not understood."""
    sel = _norm(selection).replace(" ", "").upper()
    m = market
    if m in (None, "1X2") and sel in ("1", "X", "2"):
        return "1X2", sel, None
    if m in (None, "DC") and sel in ("1X", "X2", "12", "2X", "X1", "21"):
        return "DC", {"2X": "X2", "X1": "1X", "21": "12"}.get(sel, sel), None
    if m in (None, "BTTS") and sel in ("GG", "NG", "IGG", "Y", "N", "YES", "NO", "DA", "NE"):
        return "BTTS", "Y" if sel in ("GG", "Y", "YES", "DA") else "N", None
    if m in (None, "OU", "TOTAL"):
        mk = m or "OU"
        r = RANGE_RE.match(sel)
        if r and int(r.group(1)) == 0:                      # "0-2" = under 2.5
            return mk, "U", int(r.group(2)) + 0.5
        p = PLUS_RE.match(sel)
        if p:                                               # "3+" = over 2.5
            return mk, "O", int(p.group(1)) - 0.5
        if sel in ("O", "OVER", "VISE", "VISEOD") and line is not None:
            return mk, "O", float(line)
        if sel in ("U", "UNDER", "MANJE", "MANJEOD") and line is not None:
            return mk, "U", float(line)
    if m in ("ML", "SPREAD") and sel in ("1", "2", "H", "A"):
        return m, {"H": "1", "A": "2"}.get(sel, sel), (float(line) if line is not None and m == "SPREAD" else None)
    return None
