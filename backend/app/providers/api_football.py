"""API-Football v3 (API-SPORTS) - fixtures and injury reports.

Verified against the official v3 documentation (api-football.com/documentation-v3):
  base https://v3.football.api-sports.io, key in header x-apisports-key
  GET /fixtures  params incl. date (YYYY-MM-DD), league, season, team, timezone
  GET /injuries  params incl. fixture, league+season, team, player, date; types "Missing Fixture" and
                 "Questionable"; the provider refreshes it about every 4 hours; only league-seasons whose
                 coverage.injuries flag is true have data
  results are in the 'response' array (fixture.id, teams.home.name, ...)
The error envelope and the per-item injury fields are validated on every response; anything that does not
match is discarded (and counted), never guessed.
"""
from __future__ import annotations

import re

from ..db import Database
from .base import CallMeter, ProviderError, ProviderInfo, get_json

BASE = "https://v3.football.api-sports.io"
SOURCE = "api_football"
INFO = ProviderInfo(
    key=SOURCE, name="API-Football (API-SPORTS)", kind="Football fixtures and injury reports",
    docs="https://www.api-football.com/documentation-v3",
    verification="Base URL, x-apisports-key header, /fixtures and /injuries parameters and the 'response' "
                 "array verified against the official v3 documentation. Error envelope and per-item fields "
                 "are validated on every response; failing items are discarded.",
    supports_admiralbet=False, requires_secret="api_football", implemented=True,
    notes="Injury reports are context only: the statistical model does not price them, so they can only make "
          "a selection more conservative (manual review), never qualify one. Data exists only for leagues with "
          "injury coverage on your plan.")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class APIFootball:
    def __init__(self, db: Database, api_key: str, meter: CallMeter | None = None):
        if not api_key:
            raise ProviderError("API-Football key is not configured")
        self.db, self._key, self.meter = db, api_key, meter

    def _get(self, path: str, params: dict) -> list:
        data, _ = get_json(self.db, SOURCE, BASE + path, params=params, headers={"x-apisports-key": self._key},
                           meter=self.meter)
        if not isinstance(data, dict):
            raise ProviderError("unexpected API-Football response")
        errs = data.get("errors")
        if errs:  # non-empty list or dict
            msg = "; ".join(str(v) for v in (errs.values() if isinstance(errs, dict) else errs))[:200]
            raise ProviderError(f"API-Football error: {msg}")
        resp = data.get("response")
        if not isinstance(resp, list):
            raise ProviderError("API-Football response has no 'response' array")
        return resp

    def fixtures_on(self, date: str) -> dict:
        if not DATE_RE.match(date):
            raise ProviderError("date must be YYYY-MM-DD")
        raw = self._get("/fixtures", {"date": date})
        out = []
        for f in raw:
            try:
                fx, teams = f["fixture"], f["teams"]
                item = {"id": int(fx["id"]), "date": str(fx["date"]), "home": str(teams["home"]["name"]),
                        "away": str(teams["away"]["name"]),
                        "league": (f.get("league") or {}).get("name") if isinstance(f.get("league"), dict) else None}
            except (KeyError, TypeError, ValueError):
                continue
            out.append(item)
        return {"fixtures": out, "received": len(raw), "discarded": len(raw) - len(out)}

    def injuries(self, fixture_id: int) -> dict:
        raw = self._get("/injuries", {"fixture": int(fixture_id)})
        out = []
        for it in raw:
            try:
                p, t = it["player"], it["team"]
                item = {"player": str(p["name"]), "type": str(p.get("type") or ""), "reason": str(p.get("reason") or ""),
                        "team": str(t["name"])}
            except (KeyError, TypeError):
                continue
            out.append(item)
        return {"fixture_id": int(fixture_id), "injuries": out, "received": len(raw),
                "discarded": len(raw) - len(out)}
