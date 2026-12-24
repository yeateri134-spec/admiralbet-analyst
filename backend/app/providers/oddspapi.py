"""OddsPapi v4: the only source found whose documentation lists AdmiralBet Serbia (`admiralbet.rs`).

Written against the vendor's reference pages (docs of v4, read on 2026-12-20): /account, /fixtures, /tournaments,
/markets, /odds-by-tournaments, /historical-odds, the error codes, the data-freshness page and the quota page.
What the documentation says is NOT proof that the feed works: `providers.contract` tests it with the user's own key,
and the app shows the AdmiralBet feed as unavailable until that test has passed.

Facts the client relies on:
* the key travels only as the query parameter `apiKey`. It is therefore never logged, never part of an error text,
  and redirects are refused (a redirect could carry the key to another host);
* one call costs one request of the monthly quota whatever its size or status; /account and /historical-odds are free;
* every endpoint has a minimum interval between two calls;
* errors are JSON {"error": {"code", "message", "details"}}; the code decides, never the text;
* a price is usable only if bookmakerIsActive, not suspended, marketActive and active. An old `changedAt` on a usable
  price is not stale: it is the time of the last CHANGE.

Read-only: there is no call that could place a bet.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import requests

from ..data_collection.sports_data.names import LEAGUES, league_name
from ..db import Database, utcnow
from .base import (CallMeter, ProviderError, ProviderInfo, QuotaExceeded, log_request, month_start, record_health,
                   request_usage)

BASE = "https://api.oddspapi.io/v4"
SOURCE = "oddspapi"
ADMIRALBET = "admiralbet.rs"
SPORT_IDS = {"football": 10, "basketball": 11, "tennis": 12}
MIN_INTERVAL_S = {"/account": 0.5, "/fixtures": 0.5, "/tournaments": 0.5, "/markets": 0.5,
                  "/odds-by-tournaments": 0.5, "/historical-odds": 3.0}
FREE = frozenset({"/account", "/historical-odds"})
MAX_TOURNAMENTS = 5                 # per /odds-by-tournaments call
FIXTURE_WINDOW_DAYS = 9             # /fixtures with sportId: from and to must be under 10 days apart
CATALOG_MAX_AGE_DAYS = 30           # market and tournament IDs do not change
MAX_RETRY_WAIT_S = 5.0
FREE_PLAN_REQUESTS = 250

INFO = ProviderInfo(
    key=SOURCE, name="OddsPapi", kind="AdmiralBet Serbia odds (automatic, licensed aggregator)",
    docs="https://docs.oddspapi.io", supports_admiralbet=True, requires_secret=SOURCE, implemented=True,
    verification="Written against the vendor's v4 reference. The vendor lists admiralbet.rs (pre-match) in the free "
                 "plan. That is the vendor's claim until the contract test on this page has passed with your own key "
                 "and you have compared the sample prices with the site.",
    notes="Needs a free account (250 requests per month, no card). Prices are stored as AdmiralBet prices only when "
          "the response names admiralbet.rs. The data may not be redistributed.",
    bookmakers=(ADMIRALBET,), sports=("football",), markets=("1X2", "DC", "OU", "BTTS"),
    auth="key in the query string", rate_limits="250 requests per month on the free plan; 0.5 s between calls",
    historical="price history of finished matches since January 2026 (free of quota, 3 s between calls)",
    cost="free plan; paid plans exist and are never used without your decision")

_last_call: dict[str, float] = {}
_lock = threading.Lock()


class OddsPapiError(ProviderError):
    def __init__(self, message: str, code: str | None = None, status: int | None = None):
        super().__init__(message)
        self.code, self.status = code, status


class Client:
    def __init__(self, db: Database, key: str, meter: CallMeter | None = None, sleep=time.sleep):
        if not key:
            raise ProviderError("OddsPapi key is not configured")
        self.db, self._key, self.meter, self._sleep = db, key, meter, sleep

    # ------------------------------------------------------------------ transport
    def _space(self, path: str) -> None:
        with _lock:
            wait = MIN_INTERVAL_S.get(path, 0.5) - (time.monotonic() - _last_call.get(path, -1e9))
            if wait > 0:
                self._sleep(wait)
            _last_call[path] = time.monotonic()

    def _get(self, path: str, params: dict | None = None, retry: bool = True):
        """JSON of one call. None when the API answers 404 (documented as "nothing found")."""
        bill = path not in FREE
        if self.meter is not None and bill:
            self.meter.take(SOURCE)
        self._space(path)
        t0 = time.perf_counter()
        try:
            r = requests.get(BASE + path, params={**(params or {}), "apiKey": self._key}, timeout=30,
                             headers={"User-Agent": "AdmiralBetAnalyst/desktop", "Accept": "application/json"},
                             allow_redirects=False)
        except requests.RequestException as e:                 # str(e) would contain the URL with the key
            log_request(self.db, SOURCE, path, status=None, ok=False, error_code=type(e).__name__, billable=bill)
            record_health(self.db, SOURCE, "down", None, type(e).__name__)
            raise OddsPapiError(f"OddsPapi unreachable ({type(e).__name__})") from None
        ms = round((time.perf_counter() - t0) * 1000)
        try:
            body = r.json()
        except ValueError:
            body = None
        if r.status_code == 200 and body is not None:
            log_request(self.db, SOURCE, path, status=200, ok=True, latency_ms=ms, billable=bill,
                        items=len(body) if isinstance(body, list) else None)
            record_health(self.db, SOURCE, "ok", ms)
            return body
        err = body.get("error") if isinstance(body, dict) else None
        code = str(err.get("code")) if isinstance(err, dict) and err.get("code") else f"HTTP {r.status_code}"
        log_request(self.db, SOURCE, path, status=r.status_code, ok=r.status_code == 404, error_code=code,
                    latency_ms=ms, billable=bill)
        if r.status_code == 404:
            return None
        if code == "RATE_LIMITED" and retry:
            wait = min(MAX_RETRY_WAIT_S, max(0.5, _num(err.get("retryMs"), 1000) / 1000))
            self._sleep(wait)
            return self._get(path, params, retry=False)
        status, text = _explain(code, r.status_code)
        record_health(self.db, SOURCE, status, ms, f"{code}: {text}")
        if code in ("REQUEST_LIMIT_EXCEEDED", "RATE_LIMITED"):
            raise QuotaExceeded(f"OddsPapi: {text}")
        raise OddsPapiError(f"OddsPapi: {text} ({code})", code, r.status_code)

    # ------------------------------------------------------------------ catalogue (cached for 30 days)
    def _cached(self, key: str, max_age_days: float, fetch):
        row = self.db.one("SELECT fetched_at, payload_json FROM provider_cache WHERE provider=? AND key=?", (SOURCE, key))
        if row and _dt(row["fetched_at"]) > datetime.now(timezone.utc) - timedelta(days=max_age_days):
            return json.loads(row["payload_json"])
        data = fetch()
        if not isinstance(data, list) or not data:
            if row:
                return json.loads(row["payload_json"])         # an empty answer never replaces a good catalogue
            raise OddsPapiError(f"unexpected {key} response (no items)")
        self.db.execute("INSERT INTO provider_cache(provider, key, fetched_at, payload_json) VALUES (?,?,?,?) "
                        "ON CONFLICT(provider, key) DO UPDATE SET fetched_at=excluded.fetched_at, "
                        "payload_json=excluded.payload_json", (SOURCE, key, utcnow(), json.dumps(data)))
        return data

    def markets(self, sport: str = "football") -> dict[int, dict]:
        """Outcome id -> our (market, selection, line), for the markets the models price."""
        sid = SPORT_IDS[sport]
        items = self._cached("markets", CATALOG_MAX_AGE_DAYS, lambda: [
            {k: m.get(k) for k in ("marketId", "marketName", "playerProp", "sportId", "handicap", "period",
                                   "marketType", "outcomes")}
            for m in (self._get("/markets") or []) if isinstance(m, dict) and m.get("sportId") in SPORT_IDS.values()
            and not m.get("playerProp") and m.get("period") in ("fulltime", "result")])
        return market_index([m for m in items if m.get("sportId") == sid], sport)

    def tournaments(self, sport: str = "football") -> list[dict]:
        sid = SPORT_IDS[sport]
        return self._cached(f"tournaments:{sport}", CATALOG_MAX_AGE_DAYS, lambda: [
            {k: t.get(k) for k in ("tournamentId", "tournamentSlug", "tournamentName", "categorySlug", "categoryName")}
            for t in (self._get("/tournaments", {"sportId": sid}) or []) if isinstance(t, dict)
            and isinstance(t.get("tournamentId"), int)])

    # ------------------------------------------------------------------ data
    def account(self) -> dict:
        """Plan, coverage and quota. The key that the endpoint echoes is dropped before anything is stored."""
        d = self._get("/account")
        subs = [s for s in (d or {}).get("subscriptions") or [] if isinstance(s, dict)] if isinstance(d, dict) else []
        act = [s for s in subs if s.get("is_active")]
        cur = next((s for s in act if s.get("subscription_id") == d.get("current_subscription_id")),
                   act[0] if act else None) if isinstance(d, dict) else None
        books = cur.get("bookmakers") if cur and isinstance(cur.get("bookmakers"), dict) else {}
        out = {"active": cur is not None, "bookmakers": sorted(map(str, books)),
               "admiralbet_rs": ADMIRALBET in books, "sport_ids": (cur or {}).get("sport_ids") or [],
               "request_limit": _int((cur or {}).get("request_limit")),
               "request_count": _int((cur or {}).get("request_count")), "valid_until": (cur or {}).get("valid_until"),
               "paid": bool((cur or {}).get("price")), "at": utcnow()}
        self.db.execute("INSERT INTO provider_cache(provider, key, fetched_at, payload_json) VALUES (?,?,?,?) "
                        "ON CONFLICT(provider, key) DO UPDATE SET fetched_at=excluded.fetched_at, "
                        "payload_json=excluded.payload_json", (SOURCE, "account", out["at"], json.dumps(out)))
        return out

    def fixtures(self, sport: str = "football", days: float = FIXTURE_WINDOW_DAYS,
                 now: datetime | None = None) -> tuple[list["Fixture"], int]:
        """Not-started fixtures for which AdmiralBet Serbia has odds. Returns (fixtures, discarded records)."""
        now = now or datetime.now(timezone.utc)
        raw = self._get("/fixtures", {
            "sportId": SPORT_IDS[sport], "statusId": 0, "hasOdds": "true", "bookmakers": ADMIRALBET,
            "from": _z(now), "to": _z(now + timedelta(days=min(days, FIXTURE_WINDOW_DAYS)))})
        if raw is None:
            return [], 0
        if not isinstance(raw, list):
            raise OddsPapiError("unexpected /fixtures response")
        out = [f for f in (parse_fixture(x, sport) for x in raw) if f]
        return out, len(raw) - len(out)

    def odds(self, tournament_ids: list[int], index: dict[int, tuple], bookmaker: str = ADMIRALBET) -> list["FixtureOdds"]:
        if not 1 <= len(tournament_ids) <= MAX_TOURNAMENTS:
            raise ValueError(f"1 to {MAX_TOURNAMENTS} tournaments per call")
        raw = self._get("/odds-by-tournaments", {"tournamentIds": ",".join(str(int(t)) for t in tournament_ids),
                                                 "bookmaker": bookmaker, "verbosity": 3})
        if raw is None:
            return []
        items = raw if isinstance(raw, list) else [raw]         # the documentation shows a single object
        return [f for f in (parse_odds(x, index, bookmaker) for x in items) if f]

    def history(self, fixture_id: str, index: dict[int, tuple], bookmaker: str = ADMIRALBET) -> list[dict]:
        """Price history of a finished fixture: [{market, selection, line, odds, at, active}], oldest first."""
        raw = self._get("/historical-odds", {"fixtureId": fixture_id, "bookmakers": bookmaker})
        return parse_history(raw, index, bookmaker)


# ------------------------------------------------------------------------------------------------ parsing (pure)
@dataclass
class Fixture:
    id: str
    sport: str
    tournament_id: int
    tournament: str
    category: str
    start: datetime
    home: str
    away: str
    home_short: str | None = None
    away_short: str | None = None


@dataclass
class Price:
    market: str
    selection: str
    line: float | None
    odds: float
    changed_at: str | None


@dataclass
class FixtureOdds:
    fixture_id: str
    status_id: int | None
    start: datetime | None
    bookmaker_active: bool
    suspended: bool
    url: str | None
    prices: list[Price] = field(default_factory=list)
    inactive: list[tuple] = field(default_factory=list)        # known selections that are not on offer now
    unknown_outcomes: int = 0


def _dt(s) -> datetime:
    d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _z(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _num(x, default=None):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else default


def _int(x) -> int | None:
    return int(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _ts(s) -> str | None:
    try:
        return _dt(s).astimezone(timezone.utc).isoformat() if s else None
    except (TypeError, ValueError):
        return None


def parse_fixture(x, sport: str) -> Fixture | None:
    if not isinstance(x, dict) or x.get("sportId") != SPORT_IDS[sport] or x.get("statusId") != 0:
        return None
    try:
        start = _dt(x["startTime"])
        f = Fixture(id=str(x["fixtureId"]), sport=sport, tournament_id=int(x["tournamentId"]),
                    tournament=str(x["tournamentName"]), category=str(x.get("categorySlug") or ""), start=start,
                    home=str(x["participant1Name"]).strip(), away=str(x["participant2Name"]).strip(),
                    home_short=x.get("participant1ShortName"), away_short=x.get("participant2ShortName"))
    except (KeyError, TypeError, ValueError):
        return None
    return f if f.home and f.away and f.home != f.away and f.id else None


def market_index(items: list[dict], sport: str = "football") -> dict[int, tuple]:
    """outcomeId -> (market, selection, line). Full-time football markets that the model prices. A market is taken
    only when its complete set of outcome names is the expected one, so a changed catalogue cannot be misread."""
    if sport != "football":
        raise ValueError("only football markets are mapped")
    out: dict[int, tuple] = {}
    for m in items:
        if m.get("playerProp") or m.get("period") != "fulltime":
            continue
        t = str(m.get("marketType") or "").lower()
        names = {str(o.get("outcomeName") or "").strip().lower(): o.get("outcomeId") for o in m.get("outcomes") or []
                 if isinstance(o, dict) and isinstance(o.get("outcomeId"), int)}
        line = _num(m.get("handicap"), 0.0)
        got: dict[str, tuple] = {}
        if t == "1x2" and set(names) == {"1", "x", "2"} and line == 0:
            got = {"1": ("1X2", "1", None), "x": ("1X2", "X", None), "2": ("1X2", "2", None)}
        elif t == "doublechance" and line == 0:
            nn = {"x2" if n == "2x" else "1x" if n == "x1" else n: i for n, i in names.items()}
            if set(nn) == {"1x", "x2", "12"}:
                names = nn
                got = {"1x": ("DC", "1X", None), "x2": ("DC", "X2", None), "12": ("DC", "12", None)}
        elif t in ("totals", "bothteamsscore") and set(names) == {"yes", "no"} and line == 0 \
                and "both teams" in str(m.get("marketName") or "").lower():
            got = {"yes": ("BTTS", "Y", None), "no": ("BTTS", "N", None)}
        elif t == "totals" and set(names) == {"over", "under"} and line and line % 1 == 0.5 and 0 < line < 10:
            got = {"over": ("OU", "O", line), "under": ("OU", "U", line)}
        for n, v in got.items():
            out[int(names[n])] = v
    return out


def parse_odds(x, index: dict[int, tuple], bookmaker: str = ADMIRALBET) -> FixtureOdds | None:
    """The offer of exactly ONE bookmaker. A record without that bookmaker's own block gives None: another
    bookmaker's price can never be returned under the requested name."""
    if not isinstance(x, dict) or not x.get("fixtureId"):
        return None
    b = (x.get("bookmakerOdds") or {}).get(bookmaker) if isinstance(x.get("bookmakerOdds"), dict) else None
    if not isinstance(b, dict):
        return None
    st = _ts(x.get("startTime"))
    f = FixtureOdds(fixture_id=str(x["fixtureId"]), status_id=_int(x.get("statusId")), start=_dt(st) if st else None,
                    bookmaker_active=b.get("bookmakerIsActive") is True, suspended=b.get("suspended") is True,
                    url=b.get("fixturePath") if str(b.get("fixturePath") or "").startswith("https://") else None)
    markets = b.get("markets") if isinstance(b.get("markets"), dict) else {}
    for m in markets.values():
        if not isinstance(m, dict) or not isinstance(m.get("outcomes"), dict):
            continue
        for oid, o in m["outcomes"].items():
            key = index.get(int(oid)) if str(oid).isdigit() else None
            if key is None:
                f.unknown_outcomes += 1
                continue
            p = ((o.get("players") or {}).get("0") if isinstance(o, dict) and isinstance(o.get("players"), dict) else None)
            price = _num(p.get("price")) if isinstance(p, dict) else None
            live = (f.bookmaker_active and not f.suspended and m.get("marketActive") is True
                    and isinstance(p, dict) and p.get("active") is True)
            if live and price is not None and 1.0 < price <= 1000:
                f.prices.append(Price(*key, odds=float(price),
                                      changed_at=_ts(p.get("bookmakerChangedAt")) or _ts(p.get("changedAt"))))
            else:
                f.inactive.append(key)
    return f


def parse_history(raw, index: dict[int, tuple], bookmaker: str = ADMIRALBET) -> list[dict]:
    b = (raw.get("bookmakers") or {}).get(bookmaker) if isinstance(raw, dict) else None
    out = []
    for m in ((b or {}).get("markets") or {}).values() if isinstance(b, dict) else []:
        for oid, o in ((m or {}).get("outcomes") or {}).items():
            key = index.get(int(oid)) if str(oid).isdigit() else None
            if key is None:
                continue
            for p in ((o or {}).get("players") or {}).get("0") or []:
                at, price = _ts(p.get("createdAt")), _num(p.get("price"))
                if at and price and price > 1.0:
                    out.append({"market": key[0], "selection": key[1], "line": key[2], "odds": price, "at": at,
                                "active": p.get("active") is True})
    return sorted(out, key=lambda r: (r["market"], r["selection"], r["line"] or 0, r["at"]))


def _explain(code: str, status: int) -> tuple[str, str]:
    """(health status, message for the user)."""
    return {
        "MISSING_API_KEY": ("blocked", "the request had no key"),
        "INVALID_API_KEY": ("blocked", "the key is not valid: copy it again from your OddsPapi account"),
        "RESTRICTED_ACCESS": ("blocked", "your plan does not include this sport or bookmaker, or it is not active"),
        "REQUEST_LIMIT_EXCEEDED": ("degraded", "the monthly request quota is used up; it renews on the 1st (UTC)"),
        "RATE_LIMITED": ("degraded", "requests were sent too fast"),
        "MAINTENANCE": ("down", "the service is down for maintenance"),
    }.get(code, ("degraded", "the request failed" if status < 500 else "the service reported an internal error"))


# ------------------------------------------------------------------------------------------------ tournaments -> leagues
_NAMES = {   # football-data code -> accepted tournament names inside the league's country
    "E0": ("premier league",), "E1": ("championship",), "E2": ("league one",), "E3": ("league two",),
    "EC": ("national league",), "SC0": ("premiership",), "SC1": ("championship",), "SC2": ("league one",),
    "SC3": ("league two",), "D1": ("bundesliga",), "D2": ("2 bundesliga",), "SP1": ("laliga", "la liga"),
    "SP2": ("laliga 2", "laliga2", "la liga 2", "segunda division"), "I1": ("serie a",), "I2": ("serie b",),
    "F1": ("ligue 1",), "F2": ("ligue 2",), "N1": ("eredivisie",),
    "B1": ("pro league", "jupiler pro league", "first division a", "1st division a"),
    "P1": ("primeira liga", "liga portugal"), "T1": ("super lig",), "G1": ("super league", "super league 1"),
}
_COUNTRY_SLUGS = {"turkey": ("turkey", "turkiye"), "netherlands": ("netherlands", "holland")}


def _plain(s) -> str:
    import re
    import unicodedata
    t = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())


def resolve_tournaments(tournaments: list[dict], leagues: list[str], overrides: list[str] = ()) -> dict:
    """{"map": {code: {id, name, country}}, "unresolved": {code: reason}}. A league is resolved only when exactly one
    tournament of its country has one of the accepted names; otherwise the user can set `code=id`."""
    manual = {}
    for o in overrides or []:
        code, _, tid = str(o).partition("=")
        if tid.strip().isdigit():
            manual[code.strip()] = int(tid)
    by_id = {t["tournamentId"]: t for t in tournaments}
    out, bad = {}, {}
    for code in leagues:
        if code in manual:
            t = by_id.get(manual[code])
            if t:
                out[code] = {"id": manual[code], "name": t["tournamentName"], "country": t["categoryName"], "manual": True}
            else:
                bad[code] = f"tournament {manual[code]} from the settings is not in the provider's list"
            continue
        if code not in _NAMES or code not in LEAGUES:
            bad[code] = "no mapping rule for this league"
            continue
        slugs = _COUNTRY_SLUGS.get(LEAGUES[code][0], (LEAGUES[code][0],))
        same = [t for t in tournaments if str(t.get("categorySlug") or "").lower() in slugs]
        hit = [t for t in same if _plain(t.get("tournamentName")) in _NAMES[code]
               or _plain(t.get("tournamentSlug")) in _NAMES[code]]
        if len(hit) == 1:
            out[code] = {"id": hit[0]["tournamentId"], "name": hit[0]["tournamentName"], "country": hit[0]["categoryName"]}
        else:
            bad[code] = (f"{len(hit)} tournaments match" if hit else "no tournament with a known name") + \
                f" for {league_name(code)}"
    return {"map": out, "unresolved": bad}


# ------------------------------------------------------------------------------------------------ monthly budget
def account_cached(db: Database) -> dict | None:
    r = db.one("SELECT payload_json FROM provider_cache WHERE provider=? AND key='account'", (SOURCE,))
    return json.loads(r["payload_json"]) if r else None


def budget(db: Database, settings: dict, now: datetime | None = None) -> dict:
    """How many requests may be spent. The quota is monthly (UTC); it is spread evenly over the remaining days, and
    a reserve is kept for the last refresh before kick-off of matches with an open paper bet."""
    now = now or datetime.now(timezone.utc)
    ms = month_start(now)
    acc = account_cached(db)
    limit = int(settings["providers.oddspapi.monthly_requests"])
    if acc and acc.get("request_limit"):
        limit = min(limit, acc["request_limit"]) if not acc.get("paid") else acc["request_limit"]
    used = request_usage(db, SOURCE)["requests_this_month"]
    if acc and acc.get("request_count") is not None and acc["at"] >= ms and acc["request_count"] <= limit:
        since = db.one("SELECT COALESCE(SUM(billable), 0) n FROM provider_requests WHERE provider=? AND at > ?",
                       (SOURCE, acc["at"]))["n"]
        used = max(used, acc["request_count"] + since)          # requests made elsewhere with the same key count too
    refused = db.one("SELECT 1 FROM provider_requests WHERE provider=? AND at >= ? AND error_code="
                     "'REQUEST_LIMIT_EXCEEDED' LIMIT 1", (SOURCE, ms))
    remaining = 0 if refused else max(0, limit - used)
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    nxt = (day.replace(day=28) + timedelta(days=4)).replace(day=1)
    days_left = max(1, (nxt - day).days)
    today = db.one("SELECT COALESCE(SUM(billable), 0) n FROM provider_requests WHERE provider=? AND at >= ?",
                   (SOURCE, day.isoformat()))["n"]
    reserve = min(int(settings["providers.oddspapi.reserve_requests"]), limit // 2)
    allowance = max(0, (remaining + today - reserve) // days_left)
    first = day.replace(day=1)
    # an even use of the month: when as many requests should be gone as really are
    on_plan = first + (nxt - first) * min(1.0, used / (limit - reserve)) if limit > reserve else nxt
    return {"limit": limit, "used": used, "remaining": remaining, "reserve": reserve, "days_left": days_left,
            "used_today": today, "allowance_today": int(allowance), "exhausted": remaining == 0,
            "at": now.isoformat(), "on_plan_at": on_plan.isoformat(), "resets_at": nxt.isoformat()}


def may_spend(b: dict, n: int, purpose: str = "refresh") -> tuple[bool, str]:
    """purpose: refresh (within today's share) | closing (may use the reserve) | manual (started by the user).
    A refresh that costs more than a whole day's share (several bookmakers, many leagues) could never fit into a day. It is
    allowed when the month is not ahead of an even use, so such refreshes come every few days from the 1st on, instead of
    not at all until the share of the last days has grown enough. The reserve stays untouched in both cases."""
    if b["remaining"] < n:
        return False, (f"OddsPapi quota: {b['remaining']} of {b['limit']} requests left this month, {n} needed; it "
                       f"renews on {b['resets_at'][:10]}")
    if purpose == "refresh" and n > b["allowance_today"]:
        if b["remaining"] - n < b["reserve"]:
            return False, (f"OddsPapi pacing: {b['remaining']} requests left, {b['reserve']} of them are kept for closing prices and a "
                           f"refresh needs {n}; the quota renews on {b['resets_at'][:10]}")
        if datetime.fromisoformat(b["at"]) < datetime.fromisoformat(b["on_plan_at"]):
            return False, (f"OddsPapi pacing: a refresh needs {n} requests, more than one day's share of {b['allowance_today']}; the "
                           f"next one is possible from {b['on_plan_at'][:16].replace('T', ' ')} UTC (so that the monthly quota lasts)")
    elif purpose == "refresh" and b["used_today"] + n > b["allowance_today"]:
        return False, (f"OddsPapi pacing: {b['used_today']} requests used today, today's share is "
                       f"{b['allowance_today']} (so that the monthly quota lasts)")
    return True, f"{b['remaining']} of {b['limit']} OddsPapi requests left this month"
