"""Ticket intelligence 0.5.0: market probability of a ticket, simulation, quality score, the experimental research mode and the
check of the user's own combination. All prices and probabilities are SIMULATED: the tests prove the rules, not an edge."""
from __future__ import annotations

import json
import math
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.agents.base import Agent, Contract, StepResult
from app.agents.orchestrator import Orchestrator
from app.agents.pipeline import PIPELINE
from app.db import Database, set_db, utcnow
from app.learning.settlement import settle
from app.research.studies import store_study
from app.risk_management.risk import RiskManager
from app.ticket_builder import quality
from app.ticket_builder.builder import (NO_TICKET_MESSAGE, RESEARCH_LABEL, build_research_tickets, build_tickets, open_exposure,
                                        research_pool)
from app.ticket_builder.check import CheckError, check
from app.value_detection.engine import evaluate_event
from test_phase4_value_tickets import LOW_MARGIN, S, cand, ev_sig, event, home, pred, study, tickets
import test_quant_feed
from test_quant_feed import THREE, _market_event
from test_quant_feed import NOW as FEED_NOW

db = test_quant_feed.db          # the same database fixture

DAY2 = "2026-12-23T15:00:00+00:00"


def two_legs(**k):
    return [cand(1, league="E0", **k), cand(2, league="SP1", start=DAY2, **k)]


# --------------------------------------------------------------------------------------------- analysis of a ticket
def test_ticket_shows_market_view_weakest_leg_and_reasons():
    a, b = two_legs()
    b = replace(b, conservative_prob=0.60, ev_conservative=0.60 * 1.9 - 1)
    t = next(t for t in tickets(build_tickets([a, b], S, correlation=study(0.0, 0.02))) if len(t.legs) == 2)
    x = t.analysis
    assert x["market_prob"] == pytest.approx(0.58 ** 2, abs=1e-3) and x["market_prob"] < t.est_prob
    assert x["market_ev"] == pytest.approx(x["market_prob"] * t.total_odds - 1, abs=1e-3)
    assert x["weakest_leg"]["event"] == "T2a - T2b" and x["correlation_risk"] == "low"
    for leg in t.legs:
        assert leg["for"] and leg["against"] and any("No injury report" in r for r in leg["against"])


def test_rejected_alternatives_are_shown_with_numbers():
    a, b = two_legs()
    c = cand(3, league="I1", start="2026-12-25T15:00:00+00:00", p=0.60, cons=0.40)
    rep = build_tickets([a, b, c], S, correlation=study())["report"]["profiles"]["balanced"]
    alt = rep["alternatives"]
    assert alt and all(x["reason"] in rep["rejected"] for x in alt)
    x = next(x for x in alt if x["reason"] == "conservative_ev_not_positive")
    assert x["ev_conservative"] < 0 < x["ev"] and x["total_odds"] > 1 and 0 < x["market_prob"] < 1


def test_no_ticket_message():
    r = build_tickets([], S)
    assert r["message"].startswith(NO_TICKET_MESSAGE) and not tickets(r)
    r = build_tickets([cand(1, p=0.31, cons=0.30, odds=3.6)], S)          # qualified alone, too unlikely for every profile
    assert r["message"].startswith(NO_TICKET_MESSAGE) and not tickets(r)


# --------------------------------------------------------------------------------------------- Monte Carlo
def test_simulation_agrees_with_the_exact_probability():
    s = quality.simulate([0.6, 0.5], [1.9, 2.2])
    assert abs(s["p_all"] - 0.30) < 4 * s["p_all_se"] + 1e-4 and sum(s["winning_legs"]) == pytest.approx(1, abs=1e-3)
    assert s["ticket"]["expected_return"] == pytest.approx(0.30 * 4.18 - 1, abs=0.03)
    assert s["singles"]["expected_return"] == pytest.approx((0.6 * 1.9 + 0.5 * 2.2) / 2 - 1, abs=0.02)
    assert s["ticket"]["p_lose_everything"] > s["singles"]["p_lose_everything"] and s["ticket"]["std"] > s["singles"]["std"]
    pos = quality.simulate([0.6, 0.5], [1.9, 2.2], np.array([[1, 0.4], [0.4, 1]]))
    neg = quality.simulate([0.6, 0.5], [1.9, 2.2], np.array([[1, -0.4], [-0.4, 1]]))
    assert neg["p_all"] < s["p_all"] < pos["p_all"]
    assert quality.simulate([0.6, 0.5], [1.9, 2.2]) == s                          # fixed seed: the same ticket, the same numbers
    small, big = (quality.simulate([0.5], [2.1], stake=f)["series"]["max_drawdown_p95"] for f in (0.01, 0.05))
    assert big > small


# --------------------------------------------------------------------------------------------- quality score
def test_quality_score_shows_every_weakness():
    legs = [replace(c, validation_status="validated", details={"evidence_n": 5000, "market": {
        "reference_prob": 0.62, "ev_vs_reference": 0.14, "reference_books": 5, "reference_fair_odds": 1.61, "reference_age_hours": 1,
        "model_minus_reference": 0.0}, "price": {"status": "VERIFIED"}}, data_quality=100) for c in two_legs()]
    e = {"ev_pess": 0.10}
    d = [{"basis": "measured", "note": "measured"}]
    good = quality.quality_score(legs, e, d, True)
    assert good["total"] >= 98 and "not the probability" in good["note"] and good["verdict"] == "EVERY PART HAS EVIDENCE"
    paper = quality.quality_score(legs, e, d, False)
    assert paper["weakest"] == "Strategy validation" and paper["verdict"].startswith("EVIDENCE INCOMPLETE: nothing supports strategy validation") and paper["weakest_score"] == 0 and paper["total"] < good["total"]
    bad = quality.quality_score([replace(legs[0], validation_status="not_significant"), legs[1]], {"ev_pess": -0.02}, [{"basis": "unmeasured", "note": "x"}], False)
    by = {x["key"]: x["score"] for x in bad["components"]}
    assert set(by) == set(quality.WEIGHTS) and by["model"] == 0 and by["conservative_ev"] == 0 and by["correlation"] == 0
    assert sum(quality.WEIGHTS.values()) == pytest.approx(1) and bad["total"] < 50
    none = quality.quality_score([replace(c, details={}) for c in legs], e, d, True)
    got = {x["key"]: x["score"] for x in none["components"]}
    assert got["disagreement"] == 0 and got["data"] == 0                             # not compared, origin not recorded: not good


# --------------------------------------------------------------------------------------------- research mode
def unproven(eid=1, p=0.55, **k):
    return home(evaluate_event(event(eid, **k), LOW_MARGIN, pred(p), S, evidence=None, now=datetime(2026, 12, 20, 12, tzinfo=timezone.utc)))


def with_market(c, prob, books=5, age=1.0):
    c.details["market"] = {"reference_prob": prob, "reference_books": books, "reference_fair_odds": 1 / prob, "ev_vs_reference": prob * c.odds - 1,
                           "model_minus_reference": c.adjusted_prob - prob, "reference_age_hours": age}
    return c


def test_research_pool_takes_only_selections_that_fail_evidence_checks():
    c = unproven()
    assert not c.qualified and [x.details["research_basis"] for x in research_pool([c])] == ["model"]
    assert not c.qualified and "research_basis" not in c.details                     # the original is untouched
    assert research_pool([c], exclude=lambda x: True) == []
    assert research_pool([unproven(p=0.60)]) == []                                    # market comparison failed
    ok = home(evaluate_event(event(), LOW_MARGIN, pred(0.55), S, evidence=ev_sig(0.6, 0.4, 0.8), now=datetime(2026, 12, 20, 12, tzinfo=timezone.utc)))
    assert ok.qualified and research_pool([ok]) == []


def test_research_pool_uses_prices_above_the_consensus_without_the_model():
    low = unproven(p=0.47)                                                            # the model sees no value
    assert research_pool([low]) == []
    p = research_pool([with_market(low, 0.50)])
    assert p[0].details["research_basis"] == "price" and p[0].adjusted_prob == 0.50 and p[0].ev == pytest.approx(0.05)
    assert research_pool([with_market(unproven(p=0.47), 0.50, books=2)]) == []        # fewer than 3 bookmakers
    assert research_pool([with_market(unproven(p=0.47), 0.57)]) == []                 # above 15%: a price error is more likely
    assert research_pool([with_market(unproven(p=0.47), 0.50, age=9)]) == []


def test_research_tickets_never_have_a_stake_and_are_labelled():
    a = with_market(unproven(1), 0.50)
    b = with_market(unproven(2, league="SP1", hours=50), 0.50)
    r = build_research_tickets([a, b], S, study())
    ts = r["tickets"]["research"]
    assert ts and any(len(t.legs) == 2 for t in ts)
    for t in ts:
        assert t.suggested_stake_fraction == 0 and t.stake_label == RESEARCH_LABEL and "Not a recommendation" in t.stake_label
        assert "no proven value" in " ".join(t.risks) and t.pessimistic_ev < t.est_ev and "not proven" in " ".join(t.why)
        assert t.analysis["quality"]["weakest_score"] == 0
    assert build_tickets([a, b], S, correlation=study())["message"].startswith(NO_TICKET_MESSAGE)       # never in the other modes
    assert build_research_tickets([], S)["message"].startswith("No experimental combination")


def test_pipeline_stores_research_tickets_separately_and_settles_them(tmp_path):
    db = Database(tmp_path / "r.sqlite3")
    now = datetime.now(timezone.utc)
    evs = []
    for eid, league, h in ((1, "E0", 30), (2, "SP1", 54)):
        e = event(eid, hours=h, league=league, now=now)
        db.insert("events", dict(id=eid, sport="football", league=league, home=e["home"], away=e["away"], start_time=e["start_time"],
                                 status="scheduled", source="test", created_at=utcnow()))
        evs.append(e)

    def feed(ctx):   # simulated model output without evidence
        return StepResult(output={"events": evs, "risk_status": RiskManager(ctx.db).status(), "preds:football": [
            {"event": e, "pred": pred(0.55), "evidence": None, "offered": LOW_MARGIN} for e in evs]})

    by_name = {a.contract.name: a for a in PIPELINE}
    agents = [Agent(Contract(name="feed", title="feed", role="test (simulated input)", provides=("events", "risk_status", "preds:football")), feed)]
    agents += [by_name[n] for n in ("value_detection", "final_decision", "ticket_optimizer", "report")]
    Orchestrator(db, agents).run()
    rows = db.query("SELECT * FROM tickets")
    assert rows and {r["category"] for r in rows} == {"research"} and {r["status"] for r in rows} == {"research"}
    assert all(not r["suggested_stake"] for r in rows) and open_exposure(db)["tickets"] == 0
    run = db.one("SELECT * FROM analysis_runs ORDER BY id DESC LIMIT 1")
    s = json.loads(run["summary_json"])
    assert s["tickets"] == 0 and s["qualified_bets"] == 0 and s["no_bet"]                 # a research ticket is not a result of the day
    Orchestrator(db, agents).run()
    assert db.one("SELECT COUNT(*) n FROM tickets WHERE status='superseded'")["n"] == len(rows)
    past = now - timedelta(days=1)
    db.execute("UPDATE events SET start_time=?", (past.isoformat(),))
    for e in evs:
        db.execute("INSERT INTO event_mapping(event_id, dataset, league, home, away) VALUES (?,?,?,?,?)", (e["id"], "fd", e["league"], e["home"], e["away"]))
    res = pd.DataFrame([{"league": e["league"], "home": e["home"], "away": e["away"], "hg": 2.0, "ag": 0.0, "date": pd.Timestamp(past.date())} for e in evs])
    settle(db, res, None, log=lambda *a: None)
    assert {r["result"] for r in db.query("SELECT result FROM tickets WHERE status='research'")} == {"won"}
    set_db(db)
    from app.api.main import app
    with TestClient(app) as c:
        t = c.get("/api/tickets").json()
        assert t["labels"]["research"] == RESEARCH_LABEL and t["research"]["tickets"] >= 1
        i = t["tickets"]["research"][0]["id"]
        db.execute("UPDATE tickets SET result=NULL WHERE id=?", (i,))
        assert c.post(f"/api/tickets/{i}/decision", json={"decision": "accepted_by_user"}).status_code == 409      # never a real ticket


# --------------------------------------------------------------------------------------------- the user's own combination
def _goals(db, eid, over=1.80, under=2.05):
    from app.data_collection import archive
    for b in THREE:
        archive.store_market(db, eid, provider="sim", bookmaker=b, seen_at=archive.iso(FEED_NOW),
                             prices=[{"market": "OU", "selection": s, "line": 2.5, "odds": x} for s, x in (("O", over), ("U", under))])


def test_same_match_selections_get_a_joint_probability(db):
    eid = _market_event(db, THREE)
    sel = [{"event_id": eid, "market": "OU", "selection": "O", "line": 2.5, "odds": 1.85}, {"event_id": eid, "market": "BTTS", "selection": "Y", "odds": 1.80}]
    r = check(db, sel)
    assert r["status"] == "CANNOT BE EVALUATED" and "depend on each other" in r["refused"][0] and "market_prob" not in r
    _goals(db, eid)
    r = check(db, sel)
    a, b = (x["market_prob"] for x in r["legs"])
    assert a * b < r["market_prob"] < min(a, b)                       # over 2.5 and both teams to score go together
    assert r["market_prob"] - r["product_if_independent"] > 0.05 and r["is_recommendation"] is False
    fav = check(db, [{"event_id": eid, "market": "1X2", "selection": "1", "odds": 2.0}, {"event_id": eid, "market": "OU", "selection": "O", "line": 2.5, "odds": 1.8}])
    assert fav["market_prob"] > fav["product_if_independent"]
    no = check(db, [{"event_id": eid, "market": "1X2", "selection": "1", "odds": 2.0}, {"event_id": eid, "market": "1X2", "selection": "2", "odds": 4.0}])
    assert no["status"] == "CANNOT BE EVALUATED" and "cannot all win" in no["refused"][0]


def test_check_of_different_matches_and_bad_input(db):
    a = _market_event(db, THREE)
    from app.data_collection import archive
    b = db.upsert_event("football", "Spain - La Liga", archive.iso(FEED_NOW + timedelta(hours=60)), "Sevilla", "Betis", "t", "m2")
    for k, o in THREE.items():
        archive.store_market(db, b, provider="sim", bookmaker=k, seen_at=archive.iso(FEED_NOW),
                             prices=[{"market": "1X2", "selection": s, "line": None, "odds": x} for s, x in zip("1X2", o)])
    leg = lambda e, s="1", **k: {"event_id": e, "market": "1X2", "selection": s, "odds": 2.0, **k}
    r = check(db, [leg(a), leg(b)])
    pa, pb = (x["market_prob"] for x in r["legs"])
    assert r["status"] == "CANNOT BE EVALUATED" and "Independence is not assumed" in r["refused"][0] and "market_prob" not in r
    assert r["market_prob_bounds"] == pytest.approx([max(0, pa + pb - 1), min(pa, pb)], abs=1e-3)      # true for any dependence
    store_study(db, "correlation", "football", study(0.0, 0.02)["football"])
    r = check(db, [leg(a), leg(b)])
    p = math.prod(x["market_prob"] for x in r["legs"])
    assert r["market_prob"] == pytest.approx(p, abs=1e-3) and r["ev_against_market"] < 0 and r["status"] == "NO VALUE AGAINST THE MARKET"
    assert check(db, [leg(a, odds=2.6)])["status"].endswith("NOT PROVEN")
    for bad, msg in [([], "choose"), ([leg(a), leg(a)], "twice"), ([leg(999)], "does not exist"), ([leg(a, "7")], "cannot be checked"),
                     ([{"event_id": a, "market": "OU", "selection": "O", "line": 2.25, "odds": 2}], "ending in .5"),
                     ([{"event_id": a, "market": "1X2", "selection": "1"}], "enter the odds"), ([{"market": "1X2"}], "needs a match")]:
        with pytest.raises(CheckError, match=msg):
            check(db, bad)
