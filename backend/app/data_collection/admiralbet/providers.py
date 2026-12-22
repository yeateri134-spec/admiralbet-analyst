"""AdmiralBet odds providers (READ-ONLY).

Research summary (see documentation/ADMIRALBET_INTEGRATION.md):
* AdmiralBet does not publish an official public odds API.
* One licensed aggregator documents an admiralbet.rs feed: see providers/oddspapi.py
  (own key, contract test before use).
* The site's terms (read in December 2026) do not allow automated tools, so the
  website source stays off. There is no scraper: fetch_offers never reads a page.
* Manual import (user copies the odds they see on admiralbet.rs) always works.

No provider can place bets, log in, deposit or withdraw: there is no such code.
"""
from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol
from zoneinfo import ZoneInfo

from ...domain import EventOffer, OfferedOdd
from ..http import PoliteHttp, SourceBlocked, SourceError
from .markets import canonical_market, canonical_selection

BELGRADE = ZoneInfo("Europe/Belgrade")


class OddsProvider(Protocol):
    name: str

    def status(self) -> dict: ...

    def fetch_offers(self) -> list[EventOffer]: ...


class ProviderNotReady(SourceError):
    pass


def parse_time(s: str) -> datetime:
    s = str(s).strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%d.%m.%Y %H:%M", "%d.%m.%Y. %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(s, fmt)
            return dt.replace(tzinfo=BELGRADE).astimezone(timezone.utc)
        except ValueError:
            pass
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=BELGRADE)
    return dt.astimezone(timezone.utc)


@dataclass
class ImportReport:
    events: int
    odds: int
    errors: list[str]


# Sports with a statistical model, and sports that can be imported and tracked but are never analysed
# (shown as INSUFFICIENT MODEL DATA until a model is built and validated for them).
MODELLED_SPORTS = frozenset({"football", "tennis", "basketball"})
# Since 0.5.0 only football is analysed and recommended (decision of the owner). Stored matches, predictions, paper bets and
# research of the other sports stay in the database, are still settled, and their code stays for the history.
ACTIVE_SPORTS = ("football",)
OTHER_SPORTS = frozenset({"hockey", "handball", "volleyball", "table_tennis", "baseball", "american_football",
                          "esports", "mma", "darts", "snooker", "rugby", "futsal", "water_polo"})


class ManualImportProvider:
    """Odds the user copied from admiralbet.rs (CSV or JSON).

    CSV columns: sport,league,start_time,home,away,market,selection,line,odds
      - start_time in Belgrade local time unless it has an offset
      - market may be blank when the selection is self-describing (1, X, 2, 1X, GG, 0-2, 3+ ...)
    """
    name = "admiralbet_manual"

    def __init__(self):
        self._offers: list[EventOffer] = []

    def status(self) -> dict:
        return {"provider": self.name, "ready": True, "kind": "manual",
                "note": "User-entered AdmiralBet odds. Always available; accuracy depends on correct copying."}

    def fetch_offers(self) -> list[EventOffer]:
        return list(self._offers)

    def parse_rows(self, rows: list[dict]) -> tuple[list[EventOffer], ImportReport]:
        events: dict[tuple, EventOffer] = {}
        errors: list[str] = []
        n_odds = 0
        for i, r in enumerate(rows, start=1):
            try:
                if r.get(None):
                    raise ValueError("too many columns - use '.' as decimal separator or quote values like \"3,60\"")
                sport = (r.get("sport") or "football").strip().lower()
                if sport not in MODELLED_SPORTS and sport not in OTHER_SPORTS:
                    raise ValueError(f"unsupported sport '{sport}' (supported: "
                                     f"{', '.join(sorted(MODELLED_SPORTS | OTHER_SPORTS))})")
                home, away = str(r["home"]).strip(), str(r["away"]).strip()
                if not home or not away:
                    raise ValueError("home/away required")
                start = parse_time(r["start_time"])
                odds = float(str(r["odds"]).replace(",", "."))
                if odds <= 1.0 or odds > 1000:
                    raise ValueError(f"invalid odds {odds}")
                line_raw = r.get("line")
                line = float(str(line_raw).replace(",", ".")) if line_raw not in (None, "", "nan") else None
                market = canonical_market(r.get("market")) if r.get("market") else None
                if r.get("market") and market is None:
                    raise ValueError(f"unknown market '{r.get('market')}'")
                if market is None and sport != "football":
                    market = "ML"
                cs = canonical_selection(market, str(r["selection"]), line)
                if cs is None:
                    raise ValueError(f"cannot interpret selection '{r['selection']}' for market '{market}'")
                key = (sport, home.lower(), away.lower(), start.isoformat())
                ev = events.get(key)
                if ev is None:
                    extra = {k: r[k] for k in ("surface", "best_of") if r.get(k)}
                    ev = EventOffer(source=self.name, source_event_id="|".join(key), sport=sport,
                                    league=(r.get("league") or "").strip() or None, start_time=start, home=home,
                                    away=away, extra=extra)
                    events[key] = ev
                ev.odds = [o for o in ev.odds if (o.market, o.selection, o.line) != cs]
                ev.odds.append(OfferedOdd(cs[0], cs[1], cs[2], odds))
                n_odds += 1
            except (KeyError, ValueError) as e:
                errors.append(f"row {i}: {e}")
        offers = list(events.values())
        return offers, ImportReport(len(offers), n_odds, errors)

    def import_text(self, text: str, fmt: str = "csv") -> ImportReport:
        if fmt == "json":
            data = json.loads(text)
            rows = data if isinstance(data, list) else data.get("rows", [])
        else:
            rows = list(csv.DictReader(io.StringIO(text.strip())))
        offers, rep = self.parse_rows(rows)
        self._offers = offers
        return rep


class AdmiralBetWebProvider:
    """Placeholder for the public website. Not used: the site's terms do not allow automated tools (see
    ADMIRALBET_INTEGRATION.md). Only the diagnostics probe (robots.txt, reachability of the home page) exists.
    """
    name = "admiralbet_web"

    def __init__(self, settings: dict, http: PoliteHttp | None = None):
        self.enabled = bool(settings.get("sources.admiralbet_web_enabled"))
        self.base = settings.get("sources.admiralbet_base_url", "https://www.admiralbet.rs").rstrip("/")
        self.http = http or PoliteHttp(min_interval_s=3.0)

    def probe(self) -> dict:
        """Diagnostics only: robots.txt verdict and reachability of the home page."""
        out = {"base_url": self.base, "enabled": self.enabled}
        try:
            ok, why = self.http.robots_allows(self.base + "/")
            out["robots_home"] = why
            if ok:
                self.http.get(self.base + "/", max_age_s=600)
                out["reachable"] = True
        except SourceBlocked as e:
            out["reachable"], out["blocked"] = False, str(e)
        except SourceError as e:
            out["reachable"], out["error"] = False, str(e)
        return out

    def status(self) -> dict:
        return {"provider": self.name, "ready": False, "enabled": self.enabled, "kind": "web",
                "note": "Off: the site's terms do not allow automated tools. Automatic prices come from the OddsPapi "
                        "connector (own key), otherwise use manual import."}

    def fetch_offers(self) -> list[EventOffer]:
        if not self.enabled:
            raise ProviderNotReady("AdmiralBet web source disabled in Settings.")
        raise ProviderNotReady("The AdmiralBet website is not read automatically (its terms do not allow it); no odds "
                               "will be invented. Use the OddsPapi connector or manual import.")
