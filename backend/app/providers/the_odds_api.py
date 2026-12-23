"""The Odds API (v4) - odds of OTHER bookmakers, used only as a market reference.

Verified against the provider's official sample code (github.com/the-odds-api/samples-python):
  GET https://api.the-odds-api.com/v4/sports                params: api_key
  GET https://api.the-odds-api.com/v4/sports/{sport}/odds   params: api_key, regions (uk|us|us2|eu|au),
      markets (h2h|spreads|totals), oddsFormat (decimal|american), dateFormat (iso|unix)
  quota cost of /odds = [number of markets] x [number of regions]
  response headers x-requests-remaining / x-requests-used
  event fields home_team, away_team, bookmakers[].markets[].key/outcomes[].name/price/point ('Over'/'Under')
Not shown in those samples, therefore validated on every response and never assumed: commence_time,
bookmaker key/title, the name of the draw outcome. Records that fail validation are discarded and counted.
AdmiralBet is not assumed to be among the bookmakers: these prices are never stored as AdmiralBet odds.
"""
from __future__ import annotations

import re
import statistics
from datetime import datetime, timezone

from ..db import Database
from ..value_detection.devig import fair_probabilities
from .base import CallMeter, ProviderError, ProviderInfo, get_json

BASE = "https://api.the-odds-api.com/v4"
SOURCE = "the_odds_api"
INFO = ProviderInfo(
    key=SOURCE, name="The Odds API", kind="Reference odds from other bookmakers (market consensus)",
    docs="https://the-odds-api.com/liveapi/guides/v4/",
    verification="Endpoints, parameters, quota headers and the bookmakers/markets/outcomes structure verified "
                 "against the provider's official sample code. commence_time, bookmaker names and the draw "
                 "outcome name are validated on every response; failing records are discarded.",
    supports_admiralbet=False, requires_secret="the_odds_api", implemented=True,
    notes="Not an AdmiralBet source. Used to compare AdmiralBet prices with the consensus of other bookmakers. "
          "Each odds request costs markets x regions quota credits; calls are capped per run.")

SPORT_KEY_RE = re.compile(r"^[a-z0-9_]{2,80}$")
REGIONS = {"uk", "us", "us2", "eu", "au"}
MARKET_KEYS = {"h2h", "spreads", "totals"}


def _parse_time(s) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def normalize_event(e: dict) -> dict | None:
    """Validated, minimal form of one /odds event, or None if it does not have the required structure."""
    if not isinstance(e, dict):
        return None
    home, away, books = e.get("home_team"), e.get("away_team"), e.get("bookmakers")
    start = _parse_time(e.get("commence_time"))
    if not (isinstance(home, str) and isinstance(away, str) and isinstance(books, list) and start):
        return None
    out_books = []
    for b in books:
        if not isinstance(b, dict) or not isinstance(b.get("markets"), list):
            continue
        name = b.get("title") or b.get("key")
        if not isinstance(name, str):
            continue
        prices: dict[str, list] = {}
        for m in b["markets"]:
            if not isinstance(m, dict) or m.get("key") not in ("h2h", "totals") or not isinstance(m.get("outcomes"), list):
                continue
            for o in m["outcomes"]:
                if not isinstance(o, dict):
                    continue
                price, nm = o.get("price"), o.get("name")
                if not isinstance(price, (int, float)) or price <= 1.0 or not isinstance(nm, str):
                    continue
                if m["key"] == "h2h":
                    sel = "1" if nm == home else "2" if nm == away else "X" if nm.strip().lower() == "draw" else None
                    if sel is None:
                        continue
                    prices.setdefault("h2h", []).append([sel, None, float(price)])
                else:
                    pt = o.get("point")
                    if nm not in ("Over", "Under") or not isinstance(pt, (int, float)):
                        continue
                    prices.setdefault("totals", []).append(["O" if nm == "Over" else "U", float(pt), float(price)])
        if prices:
            # the API names the time of its prices per bookmaker and per market; the oldest one counts, and a time that cannot
            # be read stays unknown
            stamps = [_parse_time(x.get("last_update")) for x in [b, *(m for m in b["markets"] if isinstance(m, dict))] if x.get("last_update")]
            stamps = [t for t in stamps if t and t.tzinfo]
            out_books.append({"book": name, "prices": prices, "updated": min(stamps).isoformat() if stamps else None})
    if not out_books:
        return None
    return {"id": str(e.get("id") or ""), "home": home, "away": away, "start": start.isoformat(), "books": out_books}


def seen_at(book: dict, read_at: str) -> str:
    """When the price is known to have been on offer: the API's own time when it gives one, never later than the answer."""
    t, r = _parse_time(book.get("updated")), _parse_time(read_at)
    return min(t, r).astimezone(timezone.utc).isoformat() if t else r.astimezone(timezone.utc).isoformat()


def as_of(ref: dict, read_at: str) -> str:
    """The oldest price of a match in this answer."""
    return min((seen_at(b, read_at) for b in ref["books"]), key=lambda s: _parse_time(s))


def book_key(title: str) -> str:
    """'William Hill' -> 'william_hill', the spelling of the odds archive."""
    return re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_") or "unknown"


def archive_rows(book: dict, sport: str) -> list[dict]:
    h2h, tot = ("1X2", "OU") if sport == "football" else ("ML", "TOTAL")
    rows = [{"market": h2h, "selection": s, "line": None, "odds": p} for s, _, p in book["prices"].get("h2h", [])
            if h2h == "1X2" or s != "X"]
    return rows + [{"market": tot, "selection": s, "line": ln, "odds": p} for s, ln, p in book["prices"].get("totals", [])]


def consensus(ref: dict, sport: str) -> dict[tuple, dict]:
    """De-vigged consensus probability per (market, selection, line) across bookmakers that quote the
    complete market. Football h2h -> 1X2 and totals -> OU; other sports h2h -> ML, totals -> TOTAL."""
    h2h_market = "1X2" if sport == "football" else "ML"
    tot_market = "OU" if sport == "football" else "TOTAL"
    per_key: dict[tuple, list[float]] = {}
    for b in ref["books"]:
        h2h = {s: p for s, _, p in b["prices"].get("h2h", [])}
        need = ["1", "X", "2"] if h2h_market == "1X2" else ["1", "2"]
        if all(s in h2h for s in need) and (h2h_market == "1X2" or "X" not in h2h):
            for s, fp in zip(need, fair_probabilities([h2h[s] for s in need])):
                per_key.setdefault((h2h_market, s, None), []).append(fp)
        lines: dict[float, dict] = {}
        for s, ln, p in b["prices"].get("totals", []):
            lines.setdefault(ln, {})[s] = p
        for ln, d in lines.items():
            if "O" in d and "U" in d:
                fo, fu = fair_probabilities([d["O"], d["U"]])
                per_key.setdefault((tot_market, "O", ln), []).append(fo)
                per_key.setdefault((tot_market, "U", ln), []).append(fu)
    return {k: {"prob": statistics.fmean(v), "n_books": len(v), "spread": (max(v) - min(v)) if len(v) > 1 else 0.0}
            for k, v in per_key.items()}


class TheOddsAPI:
    def __init__(self, db: Database, api_key: str, meter: CallMeter | None = None):
        if not api_key:
            raise ProviderError("The Odds API key is not configured")
        self.db, self._key, self.meter = db, api_key, meter

    def sports(self) -> list[dict]:
        data, _ = get_json(self.db, SOURCE, f"{BASE}/sports", params={"api_key": self._key}, meter=self.meter)
        if not isinstance(data, list):
            raise ProviderError("unexpected /sports response")
        return [{"key": s["key"], "title": s.get("title"), "group": s.get("group"), "active": s.get("active")}
                for s in data if isinstance(s, dict) and isinstance(s.get("key"), str)]

    def odds(self, sport_key: str, regions: str = "eu", markets: str = "h2h,totals") -> dict:
        if not SPORT_KEY_RE.match(sport_key):
            raise ProviderError(f"invalid sport key {sport_key!r}")
        regs = [r.strip() for r in regions.split(",") if r.strip()]
        mkts = [m.strip() for m in markets.split(",") if m.strip()]
        if not regs or any(r not in REGIONS for r in regs) or not mkts or any(m not in MARKET_KEYS for m in mkts):
            raise ProviderError("invalid regions or markets")
        data, hdr = get_json(self.db, SOURCE, f"{BASE}/sports/{sport_key}/odds", meter=self.meter,
                             params={"api_key": self._key, "regions": ",".join(regs), "markets": ",".join(mkts),
                                     "oddsFormat": "decimal", "dateFormat": "iso"})
        if not isinstance(data, list):
            raise ProviderError("unexpected /odds response")
        events = [n for n in (normalize_event(e) for e in data) if n]
        return {"sport_key": sport_key, "events": events, "received": len(data), "discarded": len(data) - len(events),
                "quota": {"remaining": hdr.get("x-requests-remaining"), "used": hdr.get("x-requests-used"),
                          "cost_estimate": len(regs) * len(mkts)}}
