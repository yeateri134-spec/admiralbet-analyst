"""Football-only scope, dashboard counts, proven-edge status and market prices for goal markets (0.5.0).
All events and prices here are SIMULATED test data."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from app.api import dashboard
from app.data_collection import archive
from app.db import utcnow
from app.learning import paper
from app.probability_engine.football import market_goals
from app.research.holdout import evaluate as holdout
from app.ticket_builder.check import check
import test_quant_feed
from test_quant_feed import NOW, THREE, _admiral, _market_event

db = test_quant_feed.db          # the same database fixture


def _goals(db, eid, books):
    for b, (o, u) in books.items():
        archive.store_market(db, eid, provider="sim", bookmaker=b, seen_at=archive.iso(NOW),
                             prices=[{"market": "OU", "selection": s, "line": 2.5, "odds": x} for s, x in (("O", o), ("U", u))])


def _tennis(db):
    return db.upsert_event("tennis", "ATP", archive.iso(NOW + timedelta(hours=20)), "Player A", "Player B", "t", "ten1")


def _prediction(db, eid, sport, result=None):
    return db.insert("predictions", dict(event_id=eid, created_at=utcnow(), sport=sport, league="L", event_label="A - B",
                                         start_time=archive.iso(NOW + timedelta(hours=20)), market="1X2" if sport == "football" else "ML", selection="1",
                                         line=None, odds=2.1, implied_prob=0.476, fair_market_prob=0.46, model_prob=0.5, adjusted_prob=0.49, ev=0.029,
                                         confidence=70, data_quality=80, risk_score=30, value_score=55, qualified=1, model_version="t", result=result,
                                         reasons_json="{}", details_json="{}"))


def test_match_page_compares_admiralbet_with_the_archive(db):
    """Without The Odds API the other bookmakers come from the odds archive, and the page must not say that they are missing."""
    from app.data_collection.coverage import source_comparison
    eid = _market_event(db, THREE)
    _admiral(db, eid, (2.1, 3.4, 3.6))
    r = source_comparison(db, eid)
    one = [x for x in r["rows"] if x["market"] == "1X2"]
    assert r["reference"]["source"] == "odds archive" and len(one) == 3
    assert all(x["status"] in ("agree", "conflict") and x["reference_books"] == 3 for x in one)
    assert abs(sum(x["reference_prob"] for x in one) - 1) < 1e-9


def test_market_average_fills_goal_markets_but_never_the_consensus(db):
    eid = _market_event(db, THREE)
    _goals(db, eid, {"bet365": (1.9, 1.95)})
    c = archive.consensus(db, eid)
    assert archive.complete_market(db, eid, c) == {"1X2": "books", "OU 2.5": None, "all": False}
    assert market_goals.derive(archive.goal_prices(db, eid, c)) is None
    _goals(db, eid, {"market_average": (1.9, 1.95)})
    c = archive.consensus(db, eid)
    assert ("OU", "O", 2.5) not in c["consensus"]                     # one bookmaker and an average are not a consensus
    g = archive.goal_prices(db, eid, c)
    row = g[("OU", "O", 2.5)]
    assert row["n_books"] == 0 and row["basis"] == "published market average"
    assert row["prob"] + g[("OU", "U", 2.5)]["prob"] == pytest.approx(1)
    assert g[("1X2", "1", None)] == c["consensus"][("1X2", "1", None)]  # single bookmakers stay the first choice
    assert archive.complete_market(db, eid, c) == {"1X2": "books", "OU 2.5": "average", "all": True}
    assert market_goals.derive(g)["markets"]


def test_an_incomplete_average_is_not_used(db):
    eid = _market_event(db, THREE)
    archive.store_market(db, eid, provider="sim", bookmaker="market_average", seen_at=archive.iso(NOW),
                         prices=[{"market": "OU", "selection": "O", "line": 2.5, "odds": 1.9}])
    assert archive.complete_market(db, eid, archive.consensus(db, eid))["OU 2.5"] is None


def test_two_selections_of_one_match_use_the_joint_distribution(db):
    eid = _market_event(db, THREE)
    leg = [{"event_id": eid, "market": "1X2", "selection": "1", "odds": 2.0}, {"event_id": eid, "market": "OU", "selection": "O", "line": 2.5, "odds": 1.9}]
    r = check(db, leg)
    assert r["status"] == "CANNOT BE EVALUATED" and r["refused"]       # no goals price: refused, not multiplied
    _goals(db, eid, {"market_average": (1.9, 1.95)})
    r = check(db, leg)
    assert r["market_prob"] > r["product_if_independent"] + 0.01       # home win and many goals go together
    assert r["is_recommendation"] is False and r["legs"][1]["market_prob_basis"] == "published market average"


def test_dashboard_counts_come_from_stored_football_rows_only(db):
    f = dashboard.football_counts(db, None)
    assert f["matches_found"] == f["with_admiralbet"] == f["complete_market"] == 0
    assert f["selections_analysed"] is f["selections_qualified"] is f["tickets_qualified"] is None      # no run: unknown, not zero
    _tennis(db)
    eid = _market_event(db, THREE)
    f = dashboard.football_counts(db, {"selections_evaluated": 5, "qualified_bets": 0, "tickets": 0})
    assert (f["matches_found"], f["with_admiralbet"], f["complete_market"], f["complete_1x2_books"]) == (1, 0, 0, 1)
    assert (f["selections_analysed"], f["selections_qualified"], f["tickets_qualified"]) == (5, 0, 0)
    _goals(db, eid, {"market_average": (1.9, 1.95)})
    _admiral(db, eid, (2.1, 3.5, 4.0))
    f = dashboard.football_counts(db, None)
    assert (f["with_admiralbet"], f["complete_market"], f["complete_goals_books"], f["complete_both"]) == (1, 1, 0, 1)
    from app.intelligence import players
    players.add_report(db, eid, "home", "X Y", "out", "injury", "community", "Forum", now=NOW)
    f = dashboard.football_counts(db, None)
    assert f["information"] == {"confirmed": 0, "probable": 0, "rumour": 1, "unknown": 0} and f["matches_with_information"] == 1
    names = [s["name"] for s in f["sources_unavailable"]]
    assert names and len(names) == len(set(names))


def test_an_edge_is_proven_only_by_validated_paper_bets(db, monkeypatch):
    e = dashboard.edge_status(db)
    assert e["proven"] is False and e["model"] is None and e["model_beats_market"] is False
    assert {s["status"] for s in e["strategies"]} == {"NOT VALIDATED"} and len(e["strategies"]) == 3
    assert e["study"]["market_validated"] == 0 and e["study"]["proven_profit"] is False
    db.insert("model_versions", dict(sport="football", version="v9", created_at=utcnow(), status="active", metrics_json="{}", params_json="{}",
                                     validation_json=json.dumps({"status": "MARKET-VALIDATED"})))
    assert dashboard.edge_status(db)["model_beats_market"] is False    # a stored status without the test on future matches does not count
    monkeypatch.setattr(holdout, "proofs", lambda d, version: {"1X2": {"passed": True}} if version == "v9" else {})
    e = dashboard.edge_status(db)
    assert e["model_beats_market"] is True and e["proven"] is False    # a better forecast alone is not a proven profit
    real = paper.paper_stats
    monkeypatch.setattr(dashboard, "paper_stats", lambda d, strategy=None: {**real(d, strategy=strategy), "validation": {
        "status": "PASSED MINIMUM CRITERIA" if strategy == paper.CONSENSUS_PRICE else "NOT VALIDATED"}})
    e = dashboard.edge_status(db)
    assert e["proven"] is True and e["proven_by"] == ["Price above the market consensus"]


def test_only_football_is_active_and_the_archive_stays_readable(db):
    from fastapi.testclient import TestClient

    from app.api.main import app
    ten, foot = _tennis(db), _market_event(db, THREE)
    p_ten, p_foot = _prediction(db, ten, "tennis", "won"), _prediction(db, foot, "football")
    with TestClient(app) as c:
        m = c.get("/api/matches?hours=168").json()
        assert [x["id"] for x in m] == [foot] and m[0]["complete_market"]["1X2"] == "books" and m[0]["reference_books"] == 3
        assert [x["id"] for x in c.get("/api/event-board").json()["upcoming"]] == [foot]
        assert [x["id"] for x in c.get("/api/event-board?sport=tennis").json()["upcoming"]] == [ten]
        assert [x["id"] for x in c.get("/api/predictions").json()] == [p_foot]
        assert {x["id"] for x in c.get("/api/predictions?sport=all").json()} == {p_ten, p_foot}
        assert [x["id"] for x in c.get("/api/value-bets").json()["items"]] == [p_foot]
        assert [x["id"] for x in c.get("/api/odds/intel?hours=72").json()["events"]] == [foot]
        assert c.get("/api/sports/tennis").json()["tracked"]["settled"] == 1
        o = c.get("/api/overview").json()
        assert o["football"]["matches_found"] == 1 and o["football"]["edge"]["proven"] is False
        arch = {e["key"]: e["archived"] for e in c.get("/api/lab").json()["experiments"]}
        assert arch["tennis_features"] is True and not any(v for k, v in arch.items() if k != "tennis_features")


def test_catalogue_calls_a_keyed_source_connected_only_after_a_successful_request(db, monkeypatch):
    from app.api import routes_intel
    from app.providers import registry
    from app.providers.base import log_request
    state = lambda: next(s["status"] for s in routes_intel.intel_catalogue()["sources"] if s["id"] == "oddspapi")
    real = registry.status

    def keyed(d):
        return [{**p, "configured": True, "enabled": True} if p["key"] == "oddspapi" else p for p in real(d)]
    monkeypatch.setattr(registry, "status", lambda d: [{**p, "configured": False} if p["key"] == "oddspapi" else p for p in real(d)])
    assert state() == "NEEDS YOUR KEY"
    monkeypatch.setattr(registry, "status", keyed)
    assert state() == "KEY ENTERED, NOT CONFIRMED"
    log_request(db, "oddspapi", "/account", status=401, ok=False, error_code="bad_key")
    assert state() == "KEY ENTERED, NOT CONFIRMED"
    log_request(db, "oddspapi", "/account", status=200, ok=True)
    assert state() == "CONNECTED"
