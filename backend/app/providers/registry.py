"""Every data source the app knows, with what is verified about it, whether it is configured, enabled and
healthy. Nothing here is marked implemented unless the code exists and is tested."""
from __future__ import annotations

from ..core import secrets as secrets_mod
from ..db import Database
from . import api_football, the_odds_api
from .base import ProviderInfo, latest_health

BUILTIN = [
    ProviderInfo(key="admiralbet_manual", name="AdmiralBet - manual import", kind="AdmiralBet odds (user-copied)",
                 docs="", supports_admiralbet=True, requires_secret=None, implemented=True,
                 verification="Prices typed or pasted by the user from admiralbet.rs. Validated on import "
                              "(odds range, markets, selections); accuracy depends on correct copying.",
                 notes="Always available. The only AdmiralBet price source that is fully supported."),
    ProviderInfo(key="admiralbet_web", name="AdmiralBet - public web offer", kind="AdmiralBet odds (automatic)",
                 docs="https://www.admiralbet.rs", supports_admiralbet=True, requires_secret=None, implemented=False,
                 verification="NOT verified: parsing has not been confirmed against the live site from this build "
                              "environment. Disabled by default; never logs in, never bypasses protections.",
                 notes="Enable only after checking the site's terms. Use manual import until verified."),
    ProviderInfo(key="football_data_uk", name="football-data.co.uk", kind="Historical football results and odds",
                 docs="https://www.football-data.co.uk/data.php", supports_admiralbet=False, requires_secret=None,
                 implemented=True, verification="Public CSV files; parsed and validated on download.",
                 notes="Training and backtesting data. Updated by the publisher about weekly in season."),
    ProviderInfo(key="tennis_data_uk", name="tennis-data.co.uk", kind="Historical tennis results and odds",
                 docs="http://www.tennis-data.co.uk/alldata.php", supports_admiralbet=False, requires_secret=None,
                 implemented=True, verification="Public spreadsheets; parsed and validated on download.",
                 notes="Training and backtesting data for the tennis Elo model."),
    the_odds_api.INFO,
    api_football.INFO,
    ProviderInfo(key="oddspapi", name="OddsPapi", kind="Bookmaker odds aggregator", docs="",
                 supports_admiralbet=False, requires_secret="oddspapi", implemented=False,
                 verification="NOT implemented: its documentation and bookmaker coverage could not be verified "
                              "from this build environment. No endpoint is assumed.",
                 notes="A key can be stored, but nothing uses it until a verified connector exists."),
]
BY_KEY = {p.key: p for p in BUILTIN}

ENABLE_SETTING = {"the_odds_api": "providers.the_odds_api.enabled", "api_football": "providers.api_football.enabled",
                  "admiralbet_web": "sources.admiralbet_web_enabled"}


def status(db: Database) -> list[dict]:
    s = db.get_settings()
    health = latest_health(db)
    keys = {k["name"]: k for k in secrets_mod.status()}
    out = []
    for p in BUILTIN:
        configured = True if p.requires_secret is None else bool(keys.get(p.requires_secret, {}).get("configured"))
        en = ENABLE_SETTING.get(p.key)
        out.append({**p.__dict__, "configured": configured,
                    "enabled": bool(s[en]) if en else p.implemented,
                    "enable_setting": en, "health": health.get(p.key)})
    return out


CHECKABLE = ("the_odds_api", "api_football")


def check(db: Database, key: str) -> dict:
    """Connectivity check of one provider: exactly one request of its quota. Raises KeyError for a provider
    without a check. Errors come back as ok=False with a credential-free message."""
    from datetime import date

    from .base import CallMeter, ProviderError
    meter = CallMeter(limit=1)
    try:
        if key == "the_odds_api":
            n = len(the_odds_api.TheOddsAPI(db, secrets_mod.get_secret(key) or "", meter).sports())
            return {"provider": key, "ok": True, "message": f"{n} sports listed", "calls": meter.used}
        if key == "api_football":
            r = api_football.APIFootball(db, secrets_mod.get_secret(key) or "", meter).fixtures_on(
                date.today().isoformat())
            return {"provider": key, "ok": True, "message": f"{len(r['fixtures'])} fixtures today",
                    "calls": meter.used}
    except ProviderError as e:
        return {"provider": key, "ok": False, "message": str(e), "calls": meter.used}
    raise KeyError(key)


def configured_and_enabled(db: Database, key: str) -> bool:
    s = db.get_settings()
    info = BY_KEY[key]
    keys = {k["name"]: k for k in secrets_mod.status()}
    has_key = info.requires_secret is None or bool(keys.get(info.requires_secret, {}).get("configured"))
    en = ENABLE_SETTING.get(key)
    return has_key and (bool(s[en]) if en else info.implemented)
