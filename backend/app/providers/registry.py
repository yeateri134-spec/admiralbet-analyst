"""Every data source the app knows, with what is verified about it, whether it is configured, enabled and
healthy. Nothing here is marked implemented unless the code exists and is tested."""
from __future__ import annotations

from ..core import secrets as secrets_mod
from ..db import Database
from . import api_football, oddspapi, the_odds_api
from .base import ProviderInfo, latest_health, request_usage

BUILTIN = [
    oddspapi.INFO,
    ProviderInfo(key="admiralbet_manual", name="AdmiralBet - manual import", kind="AdmiralBet odds (user-copied)",
                 docs="", supports_admiralbet=True, requires_secret=None, implemented=True,
                 verification="Prices typed or pasted by the user from admiralbet.rs. Validated on import "
                              "(odds range, markets, selections); accuracy depends on correct copying.",
                 notes="Always available, also without any key.", bookmakers=("admiralbet.rs",),
                 sports=("football", "tennis", "basketball"), markets=("all supported markets",), auth="none",
                 rate_limits="none", historical="everything you imported", cost="free"),
    ProviderInfo(key="admiralbet_web", name="AdmiralBet - public web offer", kind="AdmiralBet odds (automatic)",
                 docs="https://www.admiralbet.rs", supports_admiralbet=True, requires_secret=None, implemented=False,
                 verification="Not used. The site's terms (read in December 2026) do not allow automated tools, and the "
                              "offer is shown inside a third-party frame. There is no public API.",
                 notes="Stays off. Automatic prices come from the licensed aggregator above, or from manual import.",
                 bookmakers=("admiralbet.rs",), auth="none", rate_limits="not permitted", historical="none"),
    ProviderInfo(key="football_data_uk", name="football-data.co.uk",
                 kind="Upcoming football matches, results, statistics and other bookmakers' odds",
                 docs="https://www.football-data.co.uk/data.php", supports_admiralbet=False, requires_secret=None,
                 implemented=True, verification="Public CSV files; parsed and validated on download.",
                 notes="Finds the coming round (fixtures file, published before a round), trains and tests the football "
                       "model and settles results. No AdmiralBet prices.",
                 bookmakers=("bet365", "bwin", "betfred", "betvictor", "paddypower", "skybet", "betfair exchange",
                             "market average", "market maximum"), sports=("football",), markets=("1X2", "OU 2.5"),
                 rate_limits="the app downloads at most every 6 h", historical="results and odds since 1993, "
                 "pre-match and closing", cost="free"),
    ProviderInfo(key="tennis_data_uk", name="tennis-data.co.uk", kind="Historical tennis results and odds",
                 docs="http://www.tennis-data.co.uk/alldata.php", supports_admiralbet=False, requires_secret=None,
                 implemented=True, verification="Public spreadsheets; parsed and validated on download.",
                 notes="Training and backtesting data for the tennis Elo model. The site refuses automated access from "
                       "some networks; the files can be downloaded by hand (documentation/DATA_SOURCES.md).",
                 sports=("tennis",), markets=("ML",), historical="results and odds since 2000", cost="free"),
    the_odds_api.INFO,
    api_football.INFO,
]
BY_KEY = {p.key: p for p in BUILTIN}

ENABLE_SETTING = {"oddspapi": "providers.oddspapi.enabled", "the_odds_api": "providers.the_odds_api.enabled", "api_football": "providers.api_football.enabled"}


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
                    "enable_setting": en, "health": health.get(p.key), "usage": request_usage(db, p.key),
                    "freshness": _freshness(db, p.key)})
    return out


def _freshness(db: Database, key: str) -> dict | None:
    """The newest data the app holds from this provider."""
    if key in ("oddspapi", "admiralbet_manual"):
        r = db.one("SELECT MAX(COALESCE(last_seen_at, captured_at)) t, COUNT(*) n FROM odds_snapshots WHERE source=?",
                   (key,))
        return {"at": r["t"], "rows": r["n"], "what": "AdmiralBet prices"} if r["n"] else None
    if key == "football_data_uk":
        r = db.one("SELECT MAX(source_ts) t, COUNT(*) n FROM market_odds WHERE provider=?", (key,))
        return {"at": r["t"], "rows": r["n"], "what": "reference prices of upcoming matches"} if r["n"] else None
    r = db.one("SELECT MAX(collected_at) t, COUNT(*) n FROM data_points WHERE source=?", (key,))
    return {"at": r["t"], "rows": r["n"], "what": "stored records"} if r["n"] else None


CHECKABLE = ("oddspapi", "the_odds_api", "api_football")


def check(db: Database, key: str) -> dict:
    """Connectivity check of one provider: exactly one request of its quota. Raises KeyError for a provider
    without a check. Errors come back as ok=False with a credential-free message."""
    from datetime import date

    from .base import CallMeter, ProviderError
    meter = CallMeter(limit=1)
    try:
        if key == "oddspapi":           # /account does not count against the monthly quota
            a = oddspapi.Client(db, secrets_mod.get_secret(key) or "", meter).account()
            return {"provider": key, "ok": a["active"], "calls": 0, "message":
                    f"active, {a['request_count']} of {a['request_limit']} requests used this month, admiralbet.rs "
                    f"{'listed' if a['admiralbet_rs'] else 'NOT listed'}" if a["active"] else "no active subscription"}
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
