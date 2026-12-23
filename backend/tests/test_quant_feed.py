"""AdmiralBet feed, odds archive, match discovery and the consensus paper strategy.

Every provider answer here is SIMULATED, built from the shapes in the vendor's documentation. These tests prove that
the code handles those shapes and failures. They prove nothing about the real service: only the contract test with a
real key can do that, and until it has passed the app must say that the feed is unavailable.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from app.core import secrets as secrets_mod
from app.data_collection import archive, discovery
from app.data_collection.sports_data import names
from app.data_collection.store import latest_odds
from app.db import Database, set_db
from app.learning import consensus_strategy, paper
from app.providers import admiralbet_feed as feed
from app.providers import base, oddspapi

KEY = "SIMULATED-KEY-0000"
EMPTY = {"football": pd.DataFrame(), "tennis": pd.DataFrame(), "basketball": pd.DataFrame()}
NOW = datetime.now(timezone.utc).replace(microsecond=0)


@pytest.fixture
def db(tmp_path, monkeypatch):
    from app.config import CONFIG
    from app.pipeline import context
    monkeypatch.setattr(type(CONFIG), "data_dir", property(lambda self: tmp_path), raising=False)
    monkeypatch.setattr(context, "load_datasets", lambda force=False: EMPTY)
    monkeypatch.setattr(secrets_mod, "get_secret", lambda name: KEY if name == "oddspapi" else None)
    monkeypatch.setattr(oddspapi, "_last_call", {})
    monkeypatch.setitem(oddspapi.MIN_INTERVAL_S, "/account", 0.0)
    for p in list(oddspapi.MIN_INTERVAL_S):
        monkeypatch.setitem(oddspapi.MIN_INTERVAL_S, p, 0.0)
    d = Database(tmp_path / "feed.sqlite3")
    set_db(d)
    return d


# ------------------------------------------------------------------------------------------- simulated service
def z(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


MARKETS = [
    {"marketId": 101, "marketName": "Full Time Result", "playerProp": False, "sportId": 10, "handicap": 0,
     "period": "fulltime", "marketType": "1x2",
     "outcomes": [{"outcomeId": 101, "outcomeName": "1"}, {"outcomeId": 102, "outcomeName": "X"},
                  {"outcomeId": 103, "outcomeName": "2"}]},
    {"marketId": 1010, "marketName": "Over Under Full Time 2.5", "playerProp": False, "sportId": 10, "handicap": 2.5,
     "period": "fulltime", "marketType": "totals",
     "outcomes": [{"outcomeId": 1010, "outcomeName": "Over"}, {"outcomeId": 1011, "outcomeName": "Under"}]},
    {"marketId": 1999, "marketName": "Corners 1X2", "playerProp": False, "sportId": 10, "handicap": 0,
     "period": "fulltime", "marketType": "corners",
     "outcomes": [{"outcomeId": 1991, "outcomeName": "1"}, {"outcomeId": 1992, "outcomeName": "X"},
                  {"outcomeId": 1993, "outcomeName": "2"}]},
]
TOURNAMENTS = [
    {"tournamentId": 17, "tournamentSlug": "premier-league", "tournamentName": "Premier League",
     "categorySlug": "england", "categoryName": "England"},
    {"tournamentId": 99, "tournamentSlug": "premier-league", "tournamentName": "Premier League",
     "categorySlug": "russia", "categoryName": "Russia"},
]


class Service:
    """A stand-in for the HTTP service. `prices[fixture][bookmaker] = {outcome id: price or None (= not active)}`."""

    def __init__(self, start=None, listed=True):
        self.calls: list[tuple[str, dict]] = []
        self.start = start or NOW + timedelta(hours=30)
        self.listed = listed
        self.fail: dict[str, list] = {}                       # path -> queued (status, body)
        self.prices = {"id17": {"admiralbet.rs": {101: 2.10, 102: 3.40, 103: 3.60, 1010: 1.90, 1011: 1.90, 1991: 9.0}}}
        self.suspended = False
        self.limit, self.count = 250, 3

    def get(self, url, params=None, **kw):
        path = url[len(oddspapi.BASE):]
        assert kw.get("allow_redirects") is False and params.get("apiKey") == KEY
        self.calls.append((path, {k: v for k, v in params.items() if k != "apiKey"}))
        q = self.fail.get(path)
        if q:
            return Resp(*q.pop(0))
        return Resp(200, getattr(self, "r" + path.replace("/", "_").replace("-", "_"))(params))

    def r_account(self, p):
        return {"api_key": KEY, "current_subscription_id": "s", "subscriptions": [
            {"subscription_id": "s", "is_active": True, "price": None, "valid_until": None, "sport_ids": [10],
             "bookmakers": {"admiralbet.rs": {}} if self.listed else {"bet365": {}},
             "request_limit": self.limit, "request_count": self.count}]}

    def r_markets(self, p):
        return MARKETS

    def r_tournaments(self, p):
        return TOURNAMENTS

    def r_fixtures(self, p):
        return [{"fixtureId": "id17", "sportId": 10, "statusId": 0, "tournamentId": 17, "categorySlug": "england",
                 "tournamentName": "Premier League", "startTime": z(self.start), "participant1Name": "Arsenal",
                 "participant2Name": "Chelsea"}, {"fixtureId": "broken", "sportId": 10, "statusId": 0}]

    def r_odds_by_tournaments(self, p):
        book = p["bookmaker"]
        out = []
        for fid, books in self.prices.items():
            o = books.get(book)
            if o is None:
                continue
            markets: dict = {}
            for oid, price in o.items():
                mid = next(m["marketId"] for m in MARKETS if oid in [x["outcomeId"] for x in m["outcomes"]])
                m = markets.setdefault(str(mid), {"marketActive": True, "outcomes": {}})
                m["outcomes"][str(oid)] = {"players": {"0": {"active": price is not None, "price": price or 1.5,
                                                             "changedAt": z(NOW - timedelta(hours=9))}}}
            out.append({"fixtureId": fid, "statusId": 0, "startTime": z(self.start), "tournamentId": 17,
                        "bookmakerOdds": {book: {"bookmakerIsActive": True, "suspended": self.suspended,
                                                 "fixturePath": "https://www.admiralbet.rs/x", "markets": markets}}})
        return out

    def paths(self):
        return [c[0] for c in self.calls]


class Resp:
    def __init__(self, status, body):
        self.status_code, self._b = status, body

    def json(self):
        if isinstance(self._b, str):
            raise ValueError("not json")
        return json.loads(json.dumps(self._b))


@pytest.fixture
def svc(monkeypatch):
    s = Service()
    monkeypatch.setattr(oddspapi.requests, "get", s.get)
    return s


def err(code, status, **kw):
    return status, {"error": {"code": code, "message": "m", "details": "d", **kw}}


def client(db, limit=50):
    return oddspapi.Client(db, KEY, base.CallMeter(limit=limit), sleep=lambda s: None)


def connect(db):
    r = feed.contract_test(db, client(db), NOW)
    assert r["ok"], r["report"]
    db.set_settings({"providers.oddspapi.enabled": True})
    return r


# ------------------------------------------------------------------------------------------- status is honest
def test_feed_is_unavailable_until_the_contract_test_has_passed(db, svc, monkeypatch):
    st = feed.status(db)
    assert st["state"] == "UNAVAILABLE" and st["text"] == "ADMIRALBET AUTOMATED FEED UNAVAILABLE"
    db.set_settings({"providers.oddspapi.enabled": True})
    assert "contract test" in feed.status(db)["reason"]
    assert "UNAVAILABLE" in feed.refresh(db, client=client(db), now=NOW)["skipped"] and svc.calls == []
    monkeypatch.setattr(secrets_mod, "get_secret", lambda name: None)
    assert "no OddsPapi key" in feed.status(db)["reason"]


def test_contract_test_reports_every_check_and_never_stores_prices(db, svc):
    r = connect(db)
    names_ = {c["name"]: c["ok"] for c in r["report"]["checks"]}
    assert all(names_[k] for k in feed.REQUIRED)
    assert r["report"]["requests_used"] <= feed.CONTRACT_MAX_CALLS
    assert r["report"]["sample"][0]["prices"] == {"1": 2.10, "X": 3.40, "2": 3.60}
    assert db.one("SELECT COUNT(*) n FROM odds_snapshots")["n"] == 0
    assert feed.status(db)["state"] == "CONNECTED"
    assert feed.confirm(db, r["id"], True)["state"] == "CONFIRMED"
    assert feed.confirm(db, r["id"], False, "other matches")["state"] == "UNAVAILABLE"


def test_a_name_in_the_plan_is_not_enough(db, svc):
    """The plan lists admiralbet.rs, but no price arrives under that name: the feed stays unavailable."""
    svc.prices = {"id17": {"bet365": {101: 2.0, 102: 3.0, 103: 4.0}}}
    r = feed.contract_test(db, client(db), NOW)
    assert not r["ok"] and feed.status(db)["state"] == "UNAVAILABLE"
    with pytest.raises(ValueError):
        feed.confirm(db, r["id"], True)


def test_contract_records_cannot_be_changed(db, svc):
    r = feed.contract_test(db, client(db), NOW)
    with pytest.raises(sqlite3.Error):
        db.execute("UPDATE provider_contracts SET ok=0 WHERE id=?", (r["id"],))


# ------------------------------------------------------------------------------------------- key, errors, retry
def test_key_is_never_logged_or_shown(db, svc, monkeypatch):
    def boom(url, params=None, **kw):
        raise oddspapi.requests.ConnectionError(f"{url}?apiKey={params['apiKey']}")
    client(db).account()
    monkeypatch.setattr(oddspapi.requests, "get", boom)
    with pytest.raises(oddspapi.OddsPapiError) as e:
        client(db).account()
    assert KEY not in str(e.value) and e.value.__cause__ is None
    for t in ("provider_requests", "provider_cache", "provider_health", "provider_contracts"):
        assert KEY not in json.dumps(db.query(f"SELECT * FROM {t}"))


def test_rate_limit_waits_and_retries_once_quota_does_not(db, svc):
    waits: list[float] = []
    c = oddspapi.Client(db, KEY, base.CallMeter(limit=50), sleep=waits.append)
    svc.fail["/markets"] = [err("RATE_LIMITED", 429, retryMs=1800)]
    assert c.markets("football") and waits == [1.8] and svc.paths() == ["/markets", "/markets"]
    svc.fail["/tournaments"] = [err("REQUEST_LIMIT_EXCEEDED", 429)]
    with pytest.raises(base.QuotaExceeded):
        c.tournaments("football")
    b = oddspapi.budget(db, db.get_settings(), NOW)
    assert b["exhausted"] and svc.paths().count("/tournaments") == 1
    assert not oddspapi.may_spend(b, 1, "closing")[0]


@pytest.mark.parametrize("answer,health", [(err("INVALID_API_KEY", 401), "blocked"), (err("MAINTENANCE", 503), "down"),
                                           ((500, "<html>"), "degraded")])
def test_error_answers_become_health_states(db, svc, answer, health):
    svc.fail["/account"] = [answer]
    with pytest.raises(oddspapi.OddsPapiError):
        client(db).account()
    assert base.latest_health(db)["oddspapi"]["status"] == health
    assert base.request_usage(db, "oddspapi")["last_error"]


def test_404_means_nothing_found(db, svc):
    svc.fail["/fixtures"] = [err("NOT_FOUND", 404)]
    assert client(db).fixtures("football", now=NOW) == ([], 0)


# ------------------------------------------------------------------------------------------- parsing
def test_only_complete_known_markets_are_mapped():
    idx = oddspapi.market_index(MARKETS)
    assert idx[101] == ("1X2", "1", None) and idx[1010] == ("OU", "O", 2.5) and 1991 not in idx
    changed = [{**MARKETS[0], "outcomes": MARKETS[0]["outcomes"][:2]}]
    assert oddspapi.market_index(changed) == {}


def test_another_bookmakers_block_is_never_returned_as_admiralbet():
    x = {"fixtureId": "a", "statusId": 0, "bookmakerOdds": {"admiralbet.ba": {"bookmakerIsActive": True}}}
    assert oddspapi.parse_odds(x, oddspapi.market_index(MARKETS)) is None


def test_tournaments_are_matched_inside_their_country():
    r = oddspapi.resolve_tournaments(TOURNAMENTS, ["E0", "D1"])
    assert r["map"]["E0"]["id"] == 17 and "D1" in r["unresolved"]
    assert oddspapi.resolve_tournaments(TOURNAMENTS, ["D1"], ["D1=99"])["map"]["D1"]["id"] == 99
    assert "D1" in oddspapi.resolve_tournaments(TOURNAMENTS, ["D1"], ["D1=5"])["unresolved"]


# ------------------------------------------------------------------------------------------- refresh and archive
def test_refresh_stores_changes_once_and_marks_withdrawn_prices(db, svc):
    connect(db)
    a = feed.refresh(db, client=client(db), now=NOW)
    assert (a["matches"], a["new_events"], a["new_prices"]) == (1, 1, 5)
    b = feed.refresh(db, client=client(db), now=NOW + timedelta(minutes=10))
    assert (b["new_events"], b["linked"], b["new_prices"], b["unchanged_prices"]) == (0, 1, 0, 5)
    svc.prices["id17"]["admiralbet.rs"].update({101: 2.20, 1010: None, 1011: None})
    c = feed.refresh(db, client=client(db), now=NOW + timedelta(minutes=20))
    assert (c["new_prices"], c["withdrawn"]) == (1, 2)
    eid = db.one("SELECT id FROM events")["id"]
    now_on_offer = {(o.market, o.selection): o.odds for o in latest_odds(db, eid)}
    assert now_on_offer == {("1X2", "1"): 2.20, ("1X2", "X"): 3.40, ("1X2", "2"): 3.60}
    h = archive.line_history(db, eid)
    one = next(s for m in h["markets"] if m["market"] == "1X2" for s in m["selections"] if s["selection"] == "1")
    assert (one["opening"], one["last"], one["changes"], one["closing"]) == (2.10, 2.20, 1, None)
    r = db.one("SELECT * FROM odds_snapshots ORDER BY id LIMIT 1")
    assert (r["bookmaker"], r["provider"], r["validation_status"]) == ("admiralbet.rs", "oddspapi", "valid")
    assert r["source_ts"] < r["captured_at"]


def test_suspended_offer_is_not_a_price(db, svc):
    connect(db)
    svc.suspended = True
    r = feed.refresh(db, client=client(db), now=NOW)
    assert r["new_prices"] == 0 and db.one("SELECT COUNT(*) n FROM odds_snapshots")["n"] == 0


def test_contradicting_prices_are_kept_out(db, svc):
    connect(db)
    svc.prices["id17"]["admiralbet.rs"].update({101: 4.0, 102: 5.0, 103: 6.0})       # a sure profit: not believable
    r = feed.refresh(db, client=client(db), now=NOW)
    assert r["rejected"] == 3 and r["new_prices"] == 2
    d = db.one("SELECT * FROM data_points WHERE kind='rejected_odds'")
    assert d["validation_status"] == "invalid" and "admiralbet.rs" in d["payload_json"]


def test_a_failed_refresh_degrades_the_feed_and_keeps_old_prices(db, svc):
    connect(db)
    feed.refresh(db, client=client(db), now=NOW)
    svc.fail["/odds-by-tournaments"] = [err("MAINTENANCE", 503)]
    with pytest.raises(base.ProviderError):
        feed.refresh(db, client=client(db), now=NOW + timedelta(hours=8))
    st = feed.status(db)
    assert st["state"] == "DEGRADED" and "maintenance" in st["reason"]
    assert db.one("SELECT COUNT(*) n FROM odds_snapshots WHERE withdrawn_at IS NULL")["n"] == 5


def test_a_failing_reference_bookmaker_does_not_stop_the_feed(db, svc):
    connect(db)
    db.set_settings({"providers.oddspapi.reference_bookmakers": ["pinnacle"]})
    svc.fail["/odds-by-tournaments"] = []
    real = svc.r_odds_by_tournaments

    def only_ours(p):
        if p["bookmaker"] != "admiralbet.rs":
            raise oddspapi.requests.Timeout("x")
        return real(p)
    svc.r_odds_by_tournaments = only_ours
    r = feed.refresh(db, client=client(db), now=NOW)
    assert r["new_prices"] == 5 and any("pinnacle" in i for i in r["issues"])


def test_feed_task_turns_a_provider_failure_into_a_notice(db, svc):
    from app.pipeline import tasks
    connect(db)
    svc.fail["/account"] = [err("INVALID_API_KEY", 401)]
    out = tasks.feed_fn("refresh")(lambda m: None)
    assert "not valid" in out["error"]
    assert db.one("SELECT COUNT(*) n FROM alerts WHERE kind='provider'")["n"] == 1


def test_budget_paces_the_month_and_keeps_a_reserve(db, svc):
    connect(db)
    first = NOW.replace(day=1, hour=1)
    s = db.get_settings()
    db.execute("DELETE FROM provider_cache WHERE key='account'")
    b = oddspapi.budget(db, s, first)
    assert b["reserve"] == 30 and b["allowance_today"] <= 250 // 28
    assert not oddspapi.may_spend(b, b["allowance_today"] + 1, "refresh")[0]
    assert oddspapi.may_spend(b, b["allowance_today"] + 1, "manual")[0]


def test_account_count_includes_requests_made_elsewhere(db, svc):
    svc.count = 240
    connect(db)
    b = oddspapi.budget(db, db.get_settings())
    assert b["used"] >= 240 and b["remaining"] <= 10


def test_closing_refresh_is_due_only_for_open_paper_bets(db, svc):
    svc.start = NOW + timedelta(minutes=45)
    connect(db)
    feed.refresh(db, client=client(db), now=NOW - timedelta(hours=3))
    s = db.get_settings()
    assert feed.closing_targets(db, s, NOW) == []
    ev = db.one("SELECT * FROM events")
    assert paper.insert_bet(db, _bet(ev), NOW - timedelta(hours=2))
    assert len(feed.closing_targets(db, s, NOW)) == 1 and feed.due(db, s, NOW)[0] == "closing"
    feed.refresh(db, purpose="closing", client=client(db), now=NOW)
    assert feed.closing_targets(db, s, NOW + timedelta(minutes=5)) == []


# ------------------------------------------------------------------------------------------- database rules
def test_the_two_price_stores_cannot_be_mixed(db):
    eid = db.upsert_event("football", "England - Premier League", archive.iso(NOW + timedelta(days=1)), "A", "B", "t", "1")
    base_row = dict(event_id=eid, market="1X2", selection="1", odds=2.0, captured_at=archive.iso(NOW))
    with pytest.raises(sqlite3.Error):
        db.insert("market_odds", dict(base_row, provider="x", bookmaker="admiralbet.rs", last_seen_at=archive.iso(NOW)))
    with pytest.raises(sqlite3.Error):
        db.insert("odds_snapshots", dict(base_row, source="x", bookmaker="bet365"))
    with pytest.raises(ValueError):
        archive.store_market(db, eid, provider="x", bookmaker="AdmiralBet", prices=[], seen_at="x")
    with pytest.raises(ValueError):
        archive.store_admiralbet(db, eid, "A - B", [], provider="x", bookmaker="bet365", captured_at="x", start=NOW)


def test_archive_rows_cannot_be_rewritten_or_deleted(db):
    eid = _market_event(db, {"bet365": (2.0, 3.4, 4.0)})
    for sql in ("UPDATE market_odds SET odds=9", "DELETE FROM market_odds",
                "UPDATE market_odds SET last_seen_at='2000-01-01T00:00:00+00:00'"):
        with pytest.raises(sqlite3.Error):
            db.execute(sql)
    assert db.one("SELECT COUNT(*) n FROM market_odds WHERE event_id=?", (eid,))["n"] == 3


# ------------------------------------------------------------------------------------------- names and discovery
@pytest.mark.parametrize("text,code", [("2. Bundesliga", "D2"), ("Premier League", "E0"), ("Serie A Brazil", None),
                                       ("Austrian Bundesliga", None), ("Scottish Championship", "SC1"),
                                       ("Premier League 2026/27", "E0"), ("E0", "E0")])
def test_league_names_are_matched_whole(text, code):
    assert names.league_code(text) == code


def _csv(start: datetime, extra="") -> bytes:
    from zoneinfo import ZoneInfo
    uk = start.astimezone(ZoneInfo("Europe/London"))
    return ("Div,Date,Time,HomeTeam,AwayTeam,B365H,B365D,B365A,BWH,BWD,BWA,PPH,PPD,PPA,AvgH,AvgD,AvgA\n"
            f"E0,{uk:%d/%m/%Y},{uk:%H:%M},Arsenal,Chelsea,2.0,3.5,4.0,2.05,3.4,3.9,1.95,3.6,4.1,2.0,3.5,4.0\n"
            f"E0,{uk:%d/%m/%Y},,Leeds,Everton,2.0,3.5,4.0,,,,,,,,,\n" + extra).encode()


def test_fixtures_need_a_kickoff_time_and_uk_time_is_converted():
    start = datetime(2026, 7, 4, 14, 0, tzinfo=timezone.utc)                 # 15:00 in the UK in summer
    p = discovery.parse_fixtures(_csv(start), ["E0"], start - timedelta(days=2))
    assert len(p["fixtures"]) == 1 and p["fixtures"][0]["start"] == start
    assert p["skipped"] == {"no kick-off time in the file": 1}


class _FD:
    def __init__(self, raw):
        self.raw, self.http = raw, self

    def get(self, url, max_age_s=0):
        return self.raw

    def last_modified(self, url, params=None):
        return NOW - timedelta(hours=1)


def test_the_same_match_from_two_sources_is_one_event(db, svc):
    start = NOW + timedelta(hours=30)
    svc.start = start = start.replace(second=0, minute=0)
    d = discovery.discover_football(db, ["E0"], fd=_FD(_csv(start)), now=NOW, log=lambda m: None)
    assert d["new_events"] == 1 and d["new_prices"] == 12
    # a price from the file is never younger than the file: its time is the time of publication, not of the download (V21)
    assert db.query("SELECT DISTINCT last_seen_at, origin FROM market_odds") == [{"last_seen_at": archive.iso(NOW - timedelta(hours=1)), "origin": "file"}]
    again = discovery.discover_football(db, ["E0"], fd=_FD(_csv(start)), now=NOW, log=lambda m: None)
    assert again["new_events"] == 0 and again["new_prices"] == 0
    connect(db)
    r = feed.refresh(db, client=client(db), now=NOW)
    assert r["linked"] == 1 and db.one("SELECT COUNT(*) n FROM events")["n"] == 1
    assert db.one("SELECT COUNT(*) n FROM event_links")["n"] == 2
    c = archive.consensus(db, db.one("SELECT id FROM events")["id"], now=NOW)
    assert sorted(c["books"]) == ["bet365", "bwin", "paddypower"]            # the average is not a bookmaker


def test_missing_admiralbet_price_is_reported_once_a_day(db):
    from app.pipeline import tasks
    discovery.discover_football(db, ["E0"], fd=_FD(_csv(NOW + timedelta(hours=20))), now=NOW, log=lambda m: None)
    assert len(tasks.missing_prices(db)) == 1
    st = feed.status(db)
    for _ in range(2):
        tasks._missing_prices_alert(db, db.get_settings(), st)
    assert db.one("SELECT COUNT(*) n FROM alerts WHERE kind='price_missing'")["n"] == 1


def test_analysis_covers_matches_without_an_admiralbet_price_but_never_qualifies_them(db):
    from app.pipeline.daily import run_daily_analysis
    discovery.discover_football(db, ["E0"], fd=_FD(_csv(NOW + timedelta(hours=20))), now=NOW, log=lambda m: None)
    s = run_daily_analysis(db, 72, log=lambda m: None)
    assert not s.get("error") and s["qualified_bets"] == 0 and s["no_bet"]
    a = db.one("SELECT * FROM event_analyses")
    rows = {r["selection"]: r for r in json.loads(a["payload_json"])["rows"]}
    assert a["price_status"] == "ADMIRALBET PRICE MISSING" and rows["1"]["consensus_books"] == 3
    assert abs(sum(r["consensus_prob"] for r in rows.values()) - 1) < 1e-3
    run_daily_analysis(db, 72, log=lambda m: None)
    assert db.one("SELECT COUNT(*) n FROM event_analyses")["n"] == 1          # nothing changed: no second row
    with pytest.raises(sqlite3.Error):
        db.execute("DELETE FROM event_analyses")
    assert db.one("SELECT COUNT(*) n FROM predictions WHERE qualified=1")["n"] == 0


# ------------------------------------------------------------------------------------------- consensus paper strategy
def _market_event(db, books: dict, start=None, seen=None) -> int:
    start = start or NOW + timedelta(hours=20)
    eid = db.upsert_event("football", "England - Premier League", archive.iso(start), "Arsenal", "Chelsea", "t", "m1")
    for b, o in books.items():
        archive.store_market(db, eid, provider="sim", bookmaker=b, seen_at=archive.iso(seen or NOW),
                             prices=[{"market": "1X2", "selection": s, "line": None, "odds": x}
                                     for s, x in zip(("1", "X", "2"), o)])
    return eid


def confirmed(db):
    """A passed contract test (SIMULATED): without it the prices of the feed are UNVERIFIED and never used."""
    if not db.one("SELECT 1 FROM provider_contracts WHERE provider='oddspapi' AND ok=1"):
        db.insert("provider_contracts", dict(at=archive.iso(NOW), provider="oddspapi", kind="contract", ok=1, app_version="sim",
                                             report_json="{}"))


def _admiral(db, eid, odds, at=None):
    confirmed(db)
    archive.store_admiralbet(db, eid, "A - B", [{"market": "1X2", "selection": s, "line": None, "odds": x}
                                               for s, x in zip(("1", "X", "2"), odds)],
                             provider="oddspapi", bookmaker="admiralbet.rs", captured_at=archive.iso(at or NOW),
                             start=NOW + timedelta(hours=20))


def _bet(ev, strategy=paper.MODEL_VALUE):
    return {"event_id": ev["id"], "sport": "football", "league": ev["league"], "event_label": "A - B",
            "start_time": ev["start_time"], "market": "1X2", "selection": "1", "line": None, "odds_taken": 2.2,
            "model_version": "t", "model_prob": 0.5, "adjusted_prob": 0.5, "fair_market_prob": 0.48, "ev": 0.1,
            "confidence": 70.0, "data_quality": 80.0, "kelly_fraction": 0.01, "source": "auto_qualified",
            "conservative_prob": 0.47, "devig_method": "power", "fair_odds": 2.0, "strategy": strategy,
            "context_json": None}


THREE = {"bet365": (2.0, 3.5, 4.0), "bwin": (2.0, 3.5, 4.0), "paddypower": (2.0, 3.5, 4.0)}


def _ev(db):
    return {**db.one("SELECT * FROM events"), "priced": True}


@pytest.mark.parametrize("odds,books,at,reason", [
    ((2.0, 3.5, 4.0), THREE, NOW, "no price above the consensus"),
    ((2.12, 3.5, 4.0), THREE, NOW, None),
    ((2.12, 3.5, 4.0), dict(list(THREE.items())[:2]), NOW, "fewer than 3"),
    ((2.6, 3.0, 3.4), THREE, NOW, "too large"),
    ((2.12, 3.5, 4.0), THREE, NOW - timedelta(hours=7), "older than the rule"),
])
def test_consensus_rule(db, odds, books, at, reason):
    eid = _market_event(db, books)
    _admiral(db, eid, odds, at)
    r = consensus_strategy.evaluate(db, _ev(db), NOW)
    assert (r["bet"] is not None) == (reason is None), r
    if reason:
        assert reason in r["reason"]
    else:
        assert r["bet"]["selection"] == "1" and 0.02 <= r["bet"]["ev"] <= 0.15
        assert json.loads(r["bet"]["context_json"])["rule"]["version"] == "consensus-2"


def test_strategies_are_separate_and_the_chain_covers_the_strategy(db):
    eid = _market_event(db, THREE)
    _admiral(db, eid, (2.12, 3.5, 4.0))
    ev = _ev(db)
    assert consensus_strategy.record(db, [ev], {}, NOW)["new"] == 1
    assert consensus_strategy.record(db, [ev], {}, NOW)["new"] == 0          # once per match
    assert paper.insert_bet(db, _bet(ev), NOW)                              # the other strategy may still bet
    assert paper.verify_chain(db)["ok"]
    assert paper.paper_stats(db)["n_total"] == 1
    assert paper.paper_stats(db, strategy=paper.CONSENSUS_PRICE)["n_total"] == 1
    with pytest.raises(sqlite3.Error):
        db.execute("UPDATE paper_bets SET strategy='model_value'")
    r = db.one("SELECT * FROM paper_bets WHERE strategy='consensus_price'")
    assert paper.record_hash({**r, "strategy": "model_value"}) != r["hash"]


def test_consensus_bets_settle_from_the_result_and_never_validate_the_model(db, monkeypatch):
    eid = _market_event(db, THREE)
    _admiral(db, eid, (2.12, 3.5, 4.0))
    consensus_strategy.record(db, [_ev(db)], {}, NOW)
    assert paper.settle_paper(db) == 0                                       # no result, nothing is settled
    db.execute("UPDATE events SET status='finished', home_score=2, away_score=0 WHERE id=?", (eid,))
    assert paper.settle_paper(db) == 1 and paper.settle_paper(db) == 0
    b = db.one("SELECT * FROM paper_bets")
    assert b["status"] == "won" and abs(b["pnl_flat"] - 1.12) < 1e-9
    monkeypatch.setattr(paper, "VALIDATION_MIN_BETS", 1)
    monkeypatch.setattr(paper, "validation_status", lambda s: {"status": "PASSED MINIMUM CRITERIA"})
    assert paper.strategy_validated(db) is False


def test_open_bet_without_result_is_shown_as_awaiting(db):
    row = {"status": "open", "start_time": archive.iso(NOW - timedelta(hours=5))}
    assert paper.shown_status(row, NOW) == "AWAITING VERIFIED RESULT"
    assert paper.shown_status({**row, "start_time": archive.iso(NOW - timedelta(hours=1))}, NOW) == "open"
    assert paper.shown_status({**row, "status": "won"}, NOW) == "won"


# ------------------------------------------------------------------------------------------- API
def test_feed_endpoints(db, svc):
    from fastapi.testclient import TestClient

    from app.api.main import app
    with TestClient(app) as c:
        assert c.get("/api/feed").json()["text"] == "ADMIRALBET AUTOMATED FEED UNAVAILABLE"
        assert c.post("/api/feed/refresh").status_code == 409
        r = c.post("/api/feed/contract-test", json={}).json()
        assert r["ok"] and r["status"]["state"] == "CONNECTED" and KEY not in json.dumps(r)
        assert db.get_settings()["providers.oddspapi.enabled"] is True
        assert c.post("/api/feed/confirm", json={"contract_id": 999, "matches": True}).status_code == 409
        assert c.post("/api/feed/confirm", json={"contract_id": r["id"], "matches": True}).json()["state"] == "CONFIRMED"
        feed.refresh(db, client=client(db), now=NOW)
        eid = db.one("SELECT id FROM events")["id"]
        assert c.get(f"/api/odds/archive/{eid}").json()["bookmaker"] == "admiralbet.rs"
        assert c.get("/api/odds/archive/99999").status_code == 404
        m = c.get("/api/matches").json()[0]
        assert m["price_status"] == "VERIFIED" and m["n_odds"] == 5
        o = c.get("/api/overview").json()
        assert o["feed"]["state"] == "CONFIRMED" and o["upcoming_priced_72h"] == 1
        actions = [a["action"] for a in c.get("/api/audit-log").json()]
        assert {"feed.contract_test", "feed.confirm"} <= set(actions)
        assert c.put("/api/settings", json={"sources.admiralbet_web_enabled": True}).status_code == 400
