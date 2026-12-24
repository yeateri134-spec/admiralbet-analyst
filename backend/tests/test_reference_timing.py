"""Prices of other bookmakers at the time of AdmiralBet's price, the plan for the monthly quota, and what the app says about both
(0.5.4). All prices, matches and answers here are SIMULATED: they prove the mechanics only."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
import test_quant_feed as qf

from app.data_collection import archive
from app.learning import consensus_strategy as cs
from app.learning import paper
from app.pipeline import autopilot, tasks
from app.providers import admiralbet_feed as feed
from app.providers import oddspapi

db, svc, NOW = qf.db, qf.svc, qf.NOW
FAIR = (2.0, 3.5, 4.0)
OLD = {b: (1.80, 3.7, 4.9) for b in ("bet365", "bwin", "betfred", "betvictor", "paddypower", "skybet")}
FRESH = {b: FAIR for b in ("pinnacle", "bet365", "bwin", "unibet")}
VALUE = (2.12, 3.5, 4.0)


def _store(db, eid, books, seen, provider):
    for b, o in books.items():
        archive.store_market(db, eid, provider=provider, bookmaker=b, seen_at=archive.iso(seen),
                             prices=[{"market": "1X2", "selection": s, "line": None, "odds": x} for s, x in zip(("1", "X", "2"), o)])


# ------------------------------------------------------------------------------------------------ which prices are compared
def test_an_old_file_no_longer_hides_bookmakers_read_in_the_same_minute(db):
    eid = qf._market_event(db, {})
    _store(db, eid, OLD, NOW - timedelta(hours=17), "football_data_uk")
    qf._admiral(db, eid, VALUE)
    r = cs.evaluate(db, qf._ev(db), NOW)
    assert r["bet"] is None and "17 h apart" in r["reason"]
    _store(db, eid, FRESH, NOW, "oddspapi")
    r = cs.evaluate(db, qf._ev(db), NOW)
    c = json.loads(r["bet"]["context_json"])
    assert c["books"] == sorted(FRESH) and c["rule"]["version"] == "consensus-3"              # not one price of the old file
    alone = archive.consensus(db, eid, now=NOW, near=NOW)["consensus"][("1X2", "1", None)]
    assert r["bet"]["adjusted_prob"] == alone["prob"] and alone["n_books"] == 4 and alone["spread"] == 0
    whole = archive.consensus(db, eid, now=NOW)                                               # everybody else still sees all prices
    assert whole["consensus"][("1X2", "1", None)]["n_books"] == 8 and whole["age_hours"] == 17.0


def test_two_fresh_bookmakers_are_not_filled_up_with_old_ones(db):
    eid = qf._market_event(db, {})
    _store(db, eid, OLD, NOW - timedelta(hours=17), "football_data_uk")
    _store(db, eid, dict(list(FRESH.items())[:2]), NOW, "oddspapi")
    qf._admiral(db, eid, VALUE)
    r = cs.evaluate(db, qf._ev(db), NOW)
    assert r["bet"] is None and "h apart" in r["reason"]


def test_the_limits_of_the_rule_are_those_of_version_2():
    same = {"market": "1X2", "min_books": 3, "min_ev": 0.02, "max_ev": 0.15, "max_odds": 5.0, "max_gap_hours": 6.0,
            "max_price_age_hours": 6.0, "one_bet_per_match": True, "stake": "1 unit"}
    assert {k: v for k, v in cs.RULE.items() if k != "version"} == same
    assert {k: v for k, v in cs.CLOSE_RULE.items() if k not in ("version", "min_quoted_books")} == same


@pytest.mark.parametrize("hours,bet", [(1, True), (5.9, True), (6.5, False)])
def test_the_consensus_of_the_analysis_counts_only_inside_the_hours(db, hours, bet):
    eid = qf._market_event(db, {})
    qf._admiral(db, eid, VALUE)
    p = {"1": 0.5, "X": 0.27, "2": 0.23}
    given = {"consensus": {("1X2", s, None): {"prob": v, "n_books": 5, "spread": 0.01} for s, v in p.items()},
             "books": ["a", "b", "c", "d", "e"], "as_of": archive.iso(NOW - timedelta(hours=hours)), "source": "The Odds API"}
    r = cs.evaluate(db, qf._ev(db), NOW, given)
    assert (r["bet"] is not None) == bet, r["reason"]


def test_the_expected_closing_price_still_needs_a_fresh_file(db):
    eid = qf._market_event(db, {})
    books = {**OLD, "betfair_exchange": (1.85, 3.7, 4.6), "market_average": FAIR}
    _store(db, eid, books, NOW - timedelta(hours=17), "football_data_uk")
    _store(db, eid, FRESH, NOW, "oddspapi")
    qf._admiral(db, eid, (2.14, 3.5, 4.0))
    r = cs.evaluate_close(db, qf._ev(db), NOW)
    assert r["bet"] is None and "17 h apart" in r["reason"]              # its average exists only in the file
    out = cs.record(db, [qf._ev(db)], {}, NOW)
    assert out["new"] == 1 and out["predicted_close"]["new"] == 0 and paper.verify_chain(db)["ok"]


# ------------------------------------------------------------------------------------------------ the monthly quota
def _spend(db, n, at):
    for _ in range(n):
        db.insert("provider_requests", dict(provider="oddspapi", endpoint="/odds-by-tournaments", at=at.isoformat(), status=200, ok=1,
                                            billable=1))


def _month(db, need, every_h=8.0):
    """Refreshes of a whole 31-day month that cost `need` requests each; the schedule asks every half hour."""
    s, t, runs = db.get_settings(), datetime(2027, 1, 1, tzinfo=timezone.utc), []
    while t.month == 1:
        if not runs or t - runs[-1] >= timedelta(hours=every_h):
            if oddspapi.may_spend(oddspapi.budget(db, s, t), need, "refresh")[0]:
                _spend(db, need, t)
                runs.append(t)
        t += timedelta(minutes=30)
    return runs


@pytest.mark.parametrize("need,least,longest_h", [(3, 55, 24), (9, 23, 40), (11, 19, 48)])
def test_a_month_of_refreshes_is_even_and_leaves_the_reserve(db, need, least, longest_h):
    runs = _month(db, need)
    assert runs[0].day == 1 and len(runs) >= least and len(runs) * need <= 250 - 30
    assert max(b - a for a, b in zip(runs, runs[1:])) <= timedelta(hours=longest_h)


def test_an_expensive_refresh_says_when_the_next_one_is_possible(db):
    s, t = db.get_settings(), datetime(2027, 1, 1, 6, tzinfo=timezone.utc)
    _spend(db, 11, t - timedelta(hours=1))
    ok, why = oddspapi.may_spend(oddspapi.budget(db, s, t), 11, "refresh")
    assert not ok and "possible from 2027-01-02 13:" in why
    assert oddspapi.may_spend(oddspapi.budget(db, s, t), 11, "manual")[0]                    # the user may always decide
    assert oddspapi.may_spend(oddspapi.budget(db, s, t + timedelta(hours=32)), 11, "refresh")[0]
    _spend(db, 200, t)                                                                       # 39 left, 30 of them reserved
    late = datetime(2027, 1, 31, 20, tzinfo=timezone.utc)
    ok, why = oddspapi.may_spend(oddspapi.budget(db, s, late), 11, "refresh")
    assert not ok and "kept for closing prices" in why
    assert oddspapi.may_spend(oddspapi.budget(db, s, late), 1, "closing")[0]


# ------------------------------------------------------------------------------------------------ the feed
def test_waiting_for_the_plan_is_not_a_fault_but_a_late_refresh_is(db, svc, monkeypatch):
    qf.connect(db)
    feed.refresh(db, client=qf.client(db), now=NOW)
    later = NOW + timedelta(hours=30)
    st = feed.status(db, now=later)
    assert st["state"] == "DEGRADED" and st["waiting"] is None                               # nothing prevented a refresh
    monkeypatch.setattr(oddspapi, "may_spend", lambda b, n, p="refresh": (False, "OddsPapi pacing: simulated"))
    st = feed.status(db, now=later)
    assert st["state"] == "CONNECTED" and "30 h ago" in st["reason"] and st["waiting"] == "OddsPapi pacing: simulated"
    assert feed.status(db, now=NOW + timedelta(hours=1))["waiting"] is None
    svc.fail["/odds-by-tournaments"] = [qf.err("MAINTENANCE", 503)]
    with pytest.raises(qf.base.ProviderError):
        feed.refresh(db, client=qf.client(db), now=later)
    assert feed.status(db, now=later)["state"] == "DEGRADED"                                 # a failure is never called waiting


def _plan(svc, *books):
    real = svc.r_account

    def account(p):
        a = real(p)
        a["subscriptions"][0]["bookmakers"] = {b: {} for b in ("admiralbet.rs", *books)}
        return a
    svc.r_account = account


def test_no_request_is_spent_on_a_bookmaker_outside_the_plan(db, svc):
    _plan(svc, "bet365", "pinnacle+30")
    qf.connect(db)
    db.set_settings({"providers.oddspapi.reference_bookmakers": ["bet365", "pinnacle", "pinnacle+30"]})
    svc.prices["id17"]["bet365"] = {101: 2.0, 102: 3.5, 103: 4.0}
    svc.calls.clear()
    r = feed.refresh(db, client=qf.client(db), now=NOW)
    assert [p["bookmaker"] for path, p in svc.calls if path == "/odds-by-tournaments"] == ["admiralbet.rs", "bet365", "pinnacle+30"]
    assert r["books"] == {"bet365": 1, "pinnacle+30": 0} and "pinnacle: not covered by your OddsPapi plan" in r["book_issues"][0]
    st = feed.status(db)
    assert st["plan_bookmakers"] == ["bet365", "pinnacle+30"] and st["last_refresh"]["books"]["bet365"] == 1
    assert feed.refresh_cost(db, db.get_settings()) == 3                                     # one group of leagues, three bookmakers


def test_admiralbet_is_read_for_every_league_before_any_other_bookmaker(db, svc, monkeypatch):
    qf.connect(db)
    db.set_settings({"providers.oddspapi.reference_bookmakers": ["bet365", "bwin"]})
    monkeypatch.setattr(feed, "_targets", lambda fx, now, h: [17, 1, 2, 3, 4, 5])
    real = svc.r_odds_by_tournaments
    svc.r_odds_by_tournaments = lambda p: real(p) if "17" in p["tournamentIds"].split(",") else []
    svc.calls.clear()
    r = feed.refresh(db, client=qf.client(db, limit=4), now=NOW)                              # the limit is reached at the second bookmaker
    order = [p["bookmaker"] for path, p in svc.calls if path == "/odds-by-tournaments"]
    assert order[:2] == ["admiralbet.rs"] * 2 and r["matches"] == 1
    assert any(x.startswith("bwin: ") for x in r["book_issues"]) and feed.status(db)["last_refresh"]["ok"]


def test_the_page_shows_the_next_refresh_and_the_plan_but_never_the_key(db, svc):
    from fastapi.testclient import TestClient

    from app.api.main import app
    _plan(svc, "bet365")
    with TestClient(app) as c:
        assert c.get("/api/feed").json()["next"] is None
        c.post("/api/feed/contract-test", json={})
        feed.refresh(db, client=qf.client(db), now=NOW)
        f = c.get("/api/feed").json()
        assert f["plan_bookmakers"] == ["bet365"] and "next refresh in" in f["next"] and qf.KEY not in json.dumps(f)
        db.set_settings({"automation.paused": True})
        assert "paused" in c.get("/api/feed").json()["next"]


# ------------------------------------------------------------------------------------------------ Autopilot
def test_autopilot_does_not_say_works_while_other_bookmakers_are_missing(db):
    def row():
        return next(x for x in autopilot.status(db)["steps"] if x["key"] == "matches")
    assert row()["state"] == "wait"
    eid = qf._market_event(db, dict(list(FRESH.items())[:2]))
    assert tasks.upcoming_events_n(db) == 1 and tasks.upcoming_with_reference(db) == 0
    assert row()["state"] == "wait" and "1 match(es) in the next 72 h, none with prices" in row()["detail"]
    _store(db, eid, FRESH, NOW, "oddspapi")
    assert row()["state"] == "ok" and "1 with prices of at least 3 other bookmakers" in row()["detail"]


def test_autopilot_says_that_prices_wait_for_the_quota(db, svc, monkeypatch):
    qf.connect(db)
    real = feed.status
    monkeypatch.setattr(feed, "status", lambda *a, **k: {**real(*a, **k), "waiting": "OddsPapi pacing: simulated"})
    p = next(x for x in autopilot.status(db)["steps"] if x["key"] == "prices")
    assert p["state"] == "wait" and "OddsPapi pacing" in p["detail"]
