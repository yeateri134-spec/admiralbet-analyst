"""The numbers of the dashboard (0.5.2, phase 8, finding V10): each has one origin and one definition, test data never adds to a
real number, and a match without a usable AdmiralBet price is never counted as one with it.

All matches, prices and bets here are SIMULATED by the test, also where the code under test has to call them real."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.api import dashboard, numbers as N
from app.data_collection import archive, odds_quality as Q
from app.data_collection.admiralbet import importer
from app.db import utcnow
from app.intelligence import players, sources
from app.pipeline import tasks
import test_odds_quality
from test_odds_quality import GOOD, NOW, SEL, START, add_event, contract, csv, iso, snap

db = test_odds_quality.db                     # the same database fixture
TEAMS = [("Leeds", "Burnley"), ("Everton", "Fulham"), ("Brighton", "Brentford"), ("Wolves", "Sunderland"), ("Barnsley", "Stockport"), ("Celta", "Getafe")]


def books(db, eid, n=3, origin="feed", hours_ago=0.1, markets=("1X2",)):
    for b in ("bet365", "pinnacle", "unibet", "bwin")[:n]:
        for m in markets:
            rows = [("1X2", s, None, o) for s, o in zip(SEL, (2.0, 3.5, 3.7))] if m == "1X2" else [("OU", s, 2.5, o) for s, o in (("O", 1.9), ("U", 1.95))]
            archive.store_market(db, eid, provider="football_data_uk", bookmaker=b, seen_at=iso(NOW - timedelta(hours=hours_ago)), origin=origin,
                                 prices=[{"market": a, "selection": s, "line": ln, "odds": o} for a, s, ln, o in rows])


def get(db, **k) -> dict:
    n = N.numbers(db, now=NOW, **k)
    return {x["key"]: x["value"] for g in n["groups"] for x in g["items"]} | {"_": n}


def value(db, key, **k):
    return get(db, **k)[key]


@pytest.fixture
def six(db):
    """One match of every kind: verified, entered by hand, old price, unconfirmed source, only other bookmakers, test import."""
    contract(db)
    ids = {}
    for (h, a), k in zip(TEAMS, ("verified", "manual", "stale", "unverified", "reference")):
        ids[k] = add_event(db, h, a, key=k)
    snap(db, ids["verified"], origin="feed")
    snap(db, ids["manual"])
    snap(db, ids["stale"], hours_ago=60)
    snap(db, ids["unverified"], origin="unknown")
    books(db, ids["reference"], markets=("1X2", "OU"))
    books(db, ids["manual"], hours_ago=50)
    importer.commit(db, csv(home=TEAMS[5][0], away=TEAMS[5][1]), now=NOW, simulated=True)
    ids["simulated"] = db.one("SELECT id FROM events WHERE source=?", (Q.SIM_SOURCE,))["id"]
    return ids


def test_every_number_has_one_origin_and_a_definition(db, six):
    n = get(db)["_"]
    items = [x for g in n["groups"] for x in g["items"]]
    assert [g["kind"] for g in n["groups"]] == ["REAL", "MANUAL", "SIMULATED", "HISTORICAL", "UNVERIFIED", "DECISION"]
    assert all(x["kind"] == g["kind"] for g in n["groups"] for x in g["items"]) and all(g["items"] and g["note"] for g in n["groups"])
    assert len({x["key"] for x in items}) == len(items) == len({x["label"] for x in items})
    assert all(len(x["definition"]) > 40 and x["definition"].endswith(".") for x in items)
    assert all(x["value"] is None or isinstance(x["value"], int) for x in items)


def test_all_matches_are_not_matches_with_admiralbet_prices(db, six):
    v = get(db)
    assert v["matches"] == 5                                                    # the test match is not one of them
    assert (v["admiralbet_verified"], v["admiralbet_manual"]) == (1, 1)
    assert v["stale_prices"] == 3 and v["unverified_prices"] == 3
    assert v["reference"] == 2 and v["reference_complete"] == 1
    assert (v["complete_verified"], v["complete_manual"]) == (1, 1)
    f = dashboard.football_counts(db, None)
    assert (f["matches_found"], f["with_admiralbet"], f["complete_market"], f["complete_both"]) == (5, 2, 1, 0)
    assert tasks.upcoming_priced_events(db) == 2                                # automation and Autopilot use the same definition


def test_reference_odds_never_count_as_admiralbet(db):
    books(db, add_event(db), n=4, markets=("1X2", "OU"))
    v = get(db)
    assert v["reference"] == v["reference_complete"] == 1
    assert v["admiralbet_verified"] == v["admiralbet_manual"] == v["complete_verified"] == v["complete_manual"] == 0


def test_test_data_moves_only_the_simulated_numbers(db, six):
    before = get(db)
    importer.commit(db, csv(home="Osasuna", away="Alaves"), now=NOW, simulated=True)
    books(db, six["stale"], n=4, origin="simulated")
    after = get(db)
    assert {k for k in before if k != "_" and before[k] != after[k]} == {"simulated_matches", "simulated_prices"}
    assert (before["simulated_matches"], after["simulated_matches"]) == (1, 2)
    assert after["simulated_prices"] - before["simulated_prices"] == 3 + 12


def test_a_simulated_price_does_not_make_a_real_match_priced(db):
    eid = add_event(db)
    snap(db, eid, origin="simulated")
    v = get(db)
    assert v["matches"] == 1 and v["admiralbet_manual"] == v["admiralbet_verified"] == 0 and tasks.upcoming_priced_events(db) == 0


def test_a_match_stored_twice_counts_once(db):
    a = add_event(db)
    snap(db, a)
    b = add_event(db, "Arsenal FC", "Chelsea FC", start=START + timedelta(minutes=5), source="the_odds_api", key="z")
    snap(db, b)
    db.execute("UPDATE events SET duplicate_of=? WHERE id=?", (a, b))
    assert get(db)["matches"] == get(db)["admiralbet_manual"] == 1


def test_a_market_with_a_missing_or_contradicting_price_is_not_complete(db):
    snap(db, add_event(db), odds=GOOD[:2], sels=SEL[:2])
    assert get(db)["admiralbet_manual"] == 1 and get(db)["complete_manual"] == 0
    eid = add_event(db, *TEAMS[0], key="k2")
    snap(db, eid, odds=(2.1,), sels=("1",), hours_ago=3)
    snap(db, eid, odds=(3.6, 3.8), sels=("X", "2"), hours_ago=0.1)             # seen three hours apart: not one offer
    assert get(db)["admiralbet_manual"] == 2 and get(db)["complete_manual"] == 0


# --------------------------------------------------------------------------------------------- what the app decided
def _run(db):
    return db.insert("analysis_runs", dict(started_at=utcnow(), finished_at=utcnow(), status="ok", summary_json="{}"))


def _pick(db, run, eid, odds=GOOD[0], qualified=1, sport="football"):
    return db.insert("predictions", dict(run_id=run, event_id=eid, created_at=utcnow(), sport=sport, league="L", event_label="A - B", start_time=iso(START),
                                         market="1X2", selection="1", line=None, odds=odds, implied_prob=1 / odds, model_prob=0.5, adjusted_prob=0.5, ev=0.05,
                                         confidence=70, data_quality=80, risk_score=30, value_score=55, qualified=qualified, model_version="t", reasons_json="[]",
                                         details_json="{}"))


def _ticket(db, run, eids, category="safe", status="proposed"):
    legs = [{"event_id": e, "market": "1X2", "selection": "1", "line": None, "odds": GOOD[0]} for e in eids]
    return db.insert("tickets", dict(run_id=run, created_at=utcnow(), category=category, status=status, legs_json=json.dumps(legs), total_odds=4.0, est_prob=0.3,
                                     est_ev=0.05, suggested_stake=0, risks_json="{}"))


def test_without_an_analysis_the_decision_is_unknown_and_not_zero(db):
    v = get(db)
    assert v["analysed"] is v["qualified"] is v["tickets"] is None
    _run(db)
    assert get(db)["qualified"] == get(db)["tickets"] == 0


def test_a_qualified_selection_counts_only_while_it_holds(db):
    a, b, c = add_event(db), add_event(db, *TEAMS[0], key="k2"), add_event(db, *TEAMS[1], key="k3")
    for e in (a, b, c):
        snap(db, e)
    _pick(db, _run(db), c)
    run = _run(db)                                                              # only the last analysis counts
    assert value(db, "qualified") == 0
    _pick(db, run, a)
    _pick(db, run, b, qualified=0)
    _ticket(db, run, [a])
    _ticket(db, run, [a], category="research", status="research")               # a research combination is not a ticket
    _ticket(db, run, [a, b])                                                    # one leg did not qualify
    assert (value(db, "qualified"), value(db, "tickets")) == (1, 1)
    summary = {"qualified_bets": 1, "tickets": 1, "selections_evaluated": 6}
    assert value(db, "analysed", last_run=summary) == 6
    snap(db, a, odds=(2.0, 3.6, 3.9), hours_ago=0.05)                           # the price fell: the reason for the pick is gone
    assert (value(db, "qualified"), value(db, "tickets")) == (0, 0)
    f = dashboard.football_counts(db, summary)
    assert f["selections_qualified"] == 1 and N.numbers(db, summary, now=NOW)["groups"][-1]["items"][1]["hint"] == "1 at the time of the analysis"


@pytest.mark.parametrize("how", ["old", "started", "simulated"])
def test_an_unusable_price_ends_a_qualified_selection(db, how):
    a = add_event(db)
    snap(db, a, origin="simulated" if how == "simulated" else "manual")
    _pick(db, _run(db), a)
    db.set_settings({"decision.max_odds_age_hours": 12.0})
    later = {"old": NOW + timedelta(hours=13), "started": START + timedelta(minutes=1)}.get(how, NOW)
    got = {x["key"]: x["value"] for g in N.numbers(db, now=later)["groups"] for x in g["items"]}
    assert got["qualified"] == 0


def test_paper_bets_are_counted_by_strategy_and_only_when_settled(db):
    n = get(db)["_"]["groups"][-1]["items"][-1]
    assert n["key"] == "paper_settled" and n["value"] == 0 and "500" in n["definition"]
    assert n["hint"].count(": 0") == 4                                          # three strategies and the open bets


# --------------------------------------------------------------------------------------------- other data
def test_reports_and_sources_are_split_by_how_they_are_known(db):
    eid = add_event(db)
    players.add_report(db, eid, "home", "A B", "out", "injury", "news", "Paper", now=NOW)
    players.add_report(db, eid, "home", "C D", "out", "injury", "community", "Forum", now=NOW)
    sources.add_source(db, "Forum X", "forum")
    v = get(db)
    assert (v["reports_manual"], v["weak_reports"], v["tip_sources"]) == (1, 1, 1) and "reports_feed" not in v
    players.from_provider(db, eid, [{"team": "Arsenal", "player": "E F", "type": "Missing Fixture", "reason": "Knee Injury"}], {"Arsenal": "home"}, "API-Football", iso(NOW))
    assert get(db)["reports_feed"] == 1 and get(db)["reports_manual"] == 1


def test_a_connector_counts_as_proven_only_after_its_own_check(db):
    assert get(db)["connectors"] == 3
    contract(db, ok=0)
    assert get(db)["connectors"] == 3
    contract(db)
    assert get(db)["connectors"] == 2


def test_the_pages_receive_the_numbers_the_locked_test_and_all_experiments(db, six):
    from app.api.main import app
    with TestClient(app) as c:
        f = c.get("/api/overview").json()["football"]
        assert {g["kind"] for g in f["numbers"]["groups"]} == set(N.KINDS) and "counts" not in f["numbers"]
        assert f["matches_found"] == 5 and f["with_admiralbet"] == 2
        assert f["sources_examined"] and not set(f["sources_examined"]) & {s["name"] for s in f["sources_unavailable"]}
        h = c.get("/api/holdout").json()
        assert h["evaluated"] == 0 and {v["status"] for v in h["verdicts"]} == {"NOT MARKET-VALIDATED"} and all(v["vs_market"] is None for v in h["verdicts"])
        e = c.get("/api/experiments-ae").json()
        assert e["passed"] == 0 and e["tests"] == sum(not r["control"] for r in e["rows"]) > 50 and any(r["control"] == "positive" for r in e["rows"])


# --------------------------------------------------------------------------------------------- test data outside the dashboard
def test_test_prices_do_not_enter_the_average_margin_or_the_match_counts(db):
    from app.api.main import app
    snap(db, add_event(db))                                                     # 2.10 / 3.60 / 3.80: margin 1.71%
    importer.commit(db, csv(odds=(1.9, 3.5, 4.4), home="Osasuna", away="Alaves"), now=NOW, simulated=True)      # margin 3.93%
    with TestClient(app) as c:
        s = c.get("/api/odds/intel?hours=72").json()
    assert s["summary"]["events"] == s["summary"]["test_events"] == s["summary"]["with_admiralbet"] == s["summary"]["markets_with_margin"] == 1
    assert s["summary"]["avg_margin"] == pytest.approx(sum(1 / x for x in GOOD) - 1) and len(s["events"]) == 2
    assert tasks.upcoming_events_n(db) == 1


def test_a_selection_on_a_test_price_never_enters_a_record(db):
    from app.learning.reports import performance
    a, b = add_event(db), add_event(db, *TEAMS[0], key="k2")
    run = _run(db)
    for e, status in ((a, "MANUAL"), (b, "SIMULATED")):
        i = _pick(db, run, e)
        db.execute("UPDATE predictions SET details_json=?, won=1, result='won' WHERE id=?", (json.dumps({"price": {"status": status}}), i))
    p = performance(db)
    assert (p["total_predictions"], p["qualified_predictions"], p["settled_qualified"], len(p["recent_results"])) == (1, 1, 1, 1)
