"""Audit phase 4: value and ticket engine (conservative probabilities, EV uncertainty, the seven gates, evidence
grade, conservative ranking, dependence-aware stakes, exposure limits, explanations).

All inputs here are SIMULATED (marked as such): they prove the rules, never that a model has an edge on real data.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.agents.base import Agent, Contract, StepResult
from app.agents.orchestrator import Orchestrator
from app.agents.pipeline import PIPELINE, contradiction_items, contradictions
from app.config import DEFAULT_SETTINGS
from app.core import migrations
from app.db import Database, utcnow
from app.domain import ModelPrediction, OfferedOdd
from app.pipeline.daily import upsert_prediction
from app.research import correlation_study
from app.research.studies import store_study
from app.risk_management.risk import RiskManager
from app.ticket_builder.builder import REJECT_REASONS, build_tickets, evaluate_combo, pair_dependence
from app.value_detection.devig import fair_probabilities_ex
from app.value_detection.engine import (GATES, BetCandidate, best_per_event, evaluate_event, evidence_grade,
                                        fail_gate, kelly_growth, probability_interval, rank_candidates)

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
S = dict(DEFAULT_SETTINGS)
# a low-margin 1X2 offer (overround ~1%), simulated
LOW_MARGIN = [OfferedOdd("1X2", "1", None, 2.10), OfferedOdd("1X2", "X", None, 3.60),
              OfferedOdd("1X2", "2", None, 3.90)]


def ev_sig(w, lo, hi):
    return {"1X2": {"n": 5000, "optimal_blend_weight": w, "w_ci95": [lo, hi], "significant": True,
                    "holdout": {"passed": True}}}


def event(eid=1, hours=24, league="E0", now=NOW):
    return {"id": eid, "label": f"H{eid} - A{eid}", "sport": "football", "league": league, "home": f"H{eid}",
            "away": f"A{eid}", "start_time": (now + timedelta(hours=hours)).isoformat()}


def pred(p_home, conf=90, dq=85):
    return ModelPrediction(sport="football", model_version="sim", probs={("1X2", "1", None): p_home},
                           confidence=conf, data_quality=dq)


def home(c_list):
    return [c for c in c_list if c.selection == "1"][0]


# ----------------------------------------------------------------------------- uncertainty interval
def test_interval_brackets_the_estimate_and_the_conservative_is_its_lower_end():
    c = home(evaluate_event(event(), LOW_MARGIN, pred(0.55), S, evidence=ev_sig(0.6, 0.4, 0.8), now=NOW))
    lo, hi = c.prob_interval
    assert lo <= c.adjusted_prob <= hi
    assert c.conservative_prob == pytest.approx(lo)
    assert c.ev_interval[0] == pytest.approx(c.ev_conservative) == pytest.approx(lo * c.odds - 1)
    assert c.ev_interval[1] == pytest.approx(hi * c.odds - 1)
    assert c.fair_prob_range[0] <= c.fair_market_prob <= c.fair_prob_range[1]
    assert c.model_weight_lo <= c.model_weight <= c.model_weight_hi
    # the probability interval is bilinear: the extremes are at the corners
    w_grid = [c.model_weight_lo + i * (c.model_weight_hi - c.model_weight_lo) / 10 for i in range(11)]
    f_grid = [c.fair_prob_range[0] + i * (c.fair_prob_range[1] - c.fair_prob_range[0]) / 10 for i in range(11)]
    vals = [w * c.model_prob + (1 - w) * f for w in w_grid for f in f_grid]
    assert min(vals) == pytest.approx(lo) and max(vals) == pytest.approx(hi)


def test_conservative_probability_uses_the_lowest_fair_price_across_devig_methods():
    odds = [1.30, 4.80, 11.0]      # favourite-longshot shape: the methods disagree on the favourite (simulated)
    offered = [OfferedOdd("1X2", s, None, o) for s, o in zip(("1", "X", "2"), odds)]
    c = home(evaluate_event(event(), offered, pred(0.80), S, evidence=ev_sig(0.6, 0.4, 0.8), now=NOW))
    by_method = [fair_probabilities_ex(odds, m)[0][0] for m in ("power", "shin", "multiplicative")]
    assert c.fair_prob_range[0] == pytest.approx(min(by_method))
    assert c.fair_prob_range[1] == pytest.approx(max(by_method))
    assert max(by_method) - min(by_method) > 1e-3                      # the spread is real here
    expected = c.model_weight_lo * c.model_prob + (1 - c.model_weight_lo) * min(by_method)
    assert c.conservative_prob == pytest.approx(expected)


def test_probability_interval_and_kelly_growth_helpers():
    assert probability_interval(0.6, 0.2, 0.5, 0.45, 0.47) == pytest.approx((0.2 * 0.6 + 0.8 * 0.45,
                                                                             0.5 * 0.6 + 0.5 * 0.47))
    # model below the market: more weight lowers the probability
    assert probability_interval(0.40, 0.2, 0.5, 0.45, 0.45)[0] == pytest.approx(0.5 * 0.40 + 0.5 * 0.45)
    assert kelly_growth(0.45, 2.0) == 0.0                              # no edge, no growth
    assert kelly_growth(0.55, 2.0) > 0 and kelly_growth(0.55, 2.0) < kelly_growth(0.60, 2.0)


# ----------------------------------------------------------------------------- the seven gates
def test_qualified_exactly_when_no_gate_fails():
    for evid, p in ((ev_sig(0.6, 0.4, 0.8), 0.55), (None, 0.55), (ev_sig(0.6, 0.4, 0.8), 0.40)):
        for c in evaluate_event(event(), LOW_MARGIN, pred(p), S, evidence=evid, now=NOW):
            assert set(c.gates) == set(GATES)
            failed = [g for g, v in c.gates.items() if v["status"] == "fail"]
            assert c.qualified == (not failed)
            # every flat reason belongs to exactly one failed gate
            for r in c.reasons:
                assert sum(r in c.gates[g]["detail"] for g in failed) == 1


def test_each_check_fails_its_own_gate():
    def gate_of(c, text):
        return [g for g, v in c.gates.items() if any(text in d for d in v["detail"]) and v["status"] == "fail"]

    c = home(evaluate_event(event(), LOW_MARGIN, pred(0.55), S, evidence=None, now=NOW))
    assert gate_of(c, "UNVALIDATED") == ["model_validation"]
    c = home(evaluate_event(event(), LOW_MARGIN, pred(0.55, dq=40), S, evidence=ev_sig(0.6, 0.4, 0.8), now=NOW))
    assert gate_of(c, "Data quality") == ["data_quality"]
    c = home(evaluate_event(event(hours=0.05), LOW_MARGIN, pred(0.55), S, evidence=ev_sig(0.6, 0.4, 0.8), now=NOW))
    assert gate_of(c, "starts in") == ["freshness"]
    c = home(evaluate_event(event(), LOW_MARGIN, pred(0.55), dict(S, **{"filter.max_odds": 2.0}),
                            evidence=ev_sig(0.6, 0.4, 0.8), now=NOW))
    assert gate_of(c, "outside") == ["risk"]
    c = home(evaluate_event(event(), LOW_MARGIN, pred(0.75), S, evidence=ev_sig(0.6, 0.4, 0.8), now=NOW))
    assert gate_of(c, "disagrees with market") == ["market_comparison"]
    # value that does not survive the lower 95% bound of the weight fails the uncertainty gate
    c = home(evaluate_event(event(), LOW_MARGIN, pred(0.52), S, evidence=ev_sig(0.9, 0.02, 0.95), now=NOW))
    assert c.ev > S["filter.min_ev"] and c.ev_conservative <= 0
    assert gate_of(c, "lower end of the uncertainty interval") == ["uncertainty"] and not c.qualified
    # no value at all: the uncertainty gate is not evaluated (not a pass)
    c = home(evaluate_event(event(), LOW_MARGIN, pred(0.40), S, evidence=ev_sig(0.6, 0.4, 0.8), now=NOW))
    assert c.gates["uncertainty"]["status"] == "not_evaluated" and c.gates["ev_threshold"]["status"] == "fail"


def test_final_decision_findings_fail_the_right_gate():
    c = home(evaluate_event(event(), LOW_MARGIN, pred(0.55), S, evidence=ev_sig(0.6, 0.4, 0.8), now=NOW))
    assert c.qualified
    quality = {"events": {c.event_id: {"stale_odds": True, "odds_age_hours": 30.0}},
               "datasets": {"football": {"stale": True, "age_days": 40}}}
    c.details["market"] = {"reference_prob": 0.40, "reference_books": 5, "reference_fair_odds": 2.5,
                           "ev_vs_reference": -0.16, "model_minus_reference": 0.12}
    items = contradiction_items(c, S, quality, {})
    assert [g for g, _ in items] == ["freshness", "freshness", "market_comparison", "market_comparison"]
    assert contradictions(c, S, quality, {}) == [t for _, t in items]          # the old interface is unchanged
    fail_gate(c, "freshness", "stale")
    assert c.gates["freshness"]["status"] == "fail"


# ----------------------------------------------------------------------------- evidence grade
def test_grade_is_never_derived_from_the_size_of_the_probability():
    for p in (0.52, 0.60, 0.95):
        c = home(evaluate_event(event(), LOW_MARGIN, pred(p), S, evidence=None, now=NOW))
        assert c.evidence_grade == "NOT VALIDATED"
    c = home(evaluate_event(event(), LOW_MARGIN, pred(0.55), S, evidence=ev_sig(0.6, 0.4, 0.8), now=NOW))
    assert c.qualified and c.evidence_grade == "LOW"            # the price age is not checked at this stage
    g, _ = evidence_grade(c, S, price_age_checked=True)
    assert g == "MEDIUM"
    # even a complete market check cannot give HIGH while the paper strategy is not validated
    g, notes = evidence_grade(c, S, price_age_checked=True, reference_agrees=True, paper_validated=False)
    assert g == "MEDIUM" and any("NOT VALIDATED" in n for n in notes)
    assert evidence_grade(c, S, price_age_checked=True, reference_agrees=True, paper_validated=True)[0] == "HIGH"
    c.qualified = False
    assert evidence_grade(c, S, price_age_checked=True, reference_agrees=True, paper_validated=True)[0] == \
        "NOT QUALIFIED"


# ----------------------------------------------------------------------------- ranking
def test_ranking_uses_the_conservative_probability_not_the_point_ev():
    a = home(evaluate_event(event(1), LOW_MARGIN, pred(0.55), S, evidence=ev_sig(0.9, 0.25, 0.95), now=NOW))
    b = home(evaluate_event(event(2), LOW_MARGIN, pred(0.53), S, evidence=ev_sig(0.6, 0.55, 0.65), now=NOW))
    assert a.qualified and b.qualified
    assert a.ev > b.ev and a.ev_conservative < b.ev_conservative          # the simulated set-up
    assert rank_candidates([a, b])[0] is b
    assert a.rank_score == pytest.approx(kelly_growth(a.conservative_prob, a.odds) * 1e4, abs=1e-3)
    # within one event the conservative ranking also picks the selection
    b.event_id = 1
    assert best_per_event([a, b]) == [b]


# ----------------------------------------------------------------------------- tickets
def cand(eid, league="E0", start="2026-12-21T15:00:00+00:00", p=0.62, cons=None, odds=1.9, sel="1"):
    cons = p - 0.01 if cons is None else cons
    c = BetCandidate(event_id=eid, event_label=f"T{eid}a - T{eid}b", sport="football", league=league,
                     start_time=start, market="1X2", selection=sel, line=None, selection_label=sel, odds=odds,
                     implied_prob=1 / odds, fair_market_prob=p - 0.04, market_margin=0.05, model_prob=p + 0.02,
                     model_weight=0.4, adjusted_prob=p, ev_raw=0.1, ev=p * odds - 1, edge=0.04, confidence=85,
                     data_quality=90, probability_score=60, value_score=50, risk_score=20,
                     rank_score=kelly_growth(cons, odds) * 1e4, odds_movement_pct=None, model_version="sim",
                     qualified=True, conservative_prob=cons, ev_conservative=cons * odds - 1,
                     home=f"T{eid}a", away=f"T{eid}b")
    return c


def study(lo=-0.01, hi=0.01):
    e = {"phi": (lo + hi) / 2, "ci95": [lo, hi], "n_pairs": 50000, "sufficient": True}
    tab = {f"{a}|{b}": e for a in correlation_study.ALL_TYPES for b in correlation_study.ALL_TYPES}
    return {"football": {"relations": {r: tab for r in correlation_study.RELATIONS}}}


def tickets(res, k=None):
    return [t for ts in res["tickets"].values() for t in ts if k is None or len(t.legs) == k]


def test_a_leg_is_added_only_if_it_raises_the_conservative_growth():
    a = cand(1, league="E0")
    b = cand(2, league="SP1", start="2026-12-23T15:00:00+00:00", p=0.62, cons=0.535)   # thin conservative value
    single_a, double = evaluate_combo([a]), evaluate_combo([a, b])
    # what the old rule (point growth) would have done: keep the double
    assert double["growth"] > single_a["growth"] and double["growth"] > evaluate_combo([b])["growth"]
    # the conservative measure says the extra leg only adds odds
    assert double["growth_cons"] < single_a["growth_cons"] and double["ev_pess"] > 0
    res = build_tickets([a, b], S, correlation=study())
    assert not tickets(res, 2)
    assert res["report"]["profiles"]["balanced"]["rejected"].get("not_better_than_smaller", 0) >= 1
    assert any("bp" in e for e in res["report"]["profiles"]["balanced"]["examples"]["not_better_than_smaller"])


def test_league_concentration_limit():
    a, b = cand(1), cand(2, start="2026-12-24T15:00:00+00:00")       # same league, different days
    with_two = build_tickets([a, b], dict(S, **{"tickets.max_legs_per_league": 2}), correlation=study())
    assert tickets(with_two, 2)
    with_one = build_tickets([a, b], dict(S, **{"tickets.max_legs_per_league": 1}), correlation=study())
    assert not tickets(with_one, 2)
    assert sum(p["rejected"].get("league_concentration", 0) for p in with_one["report"]["profiles"].values()) >= 1


def test_exposure_caps_per_event_league_and_day():
    singles = dict(S, **{"tickets.conservative_max_legs": 1, "tickets.balanced_max_legs": 1})
    pool = [cand(i, league="E0" if i <= 3 else f"L{i}") for i in range(1, 7)]        # all on one day
    res = build_tickets(pool, singles, max_tickets_per_profile=6)
    exp = res["report"]["exposure"]
    caps = res["report"]["caps"]
    assert all(v <= caps["max_stake_pct_per_event"] + 1e-9 for v in exp["event"].values())
    assert all(v <= caps["max_league_exposure_pct"] + 1e-9 for v in exp["league"].values())
    assert all(v <= caps["max_daily_exposure_pct"] + 1e-9 for v in exp["day"].values())
    assert exp["league"]["E0"] == pytest.approx(caps["max_league_exposure_pct"])       # the league cap binds
    assert sum(exp["day"].values()) == pytest.approx(caps["max_daily_exposure_pct"])  # the day cap binds
    notes = [r for t in tickets(res) for r in t.risks if "exposure limit" in r]
    assert any("the league" in r for r in notes) and any("the day" in r for r in notes)
    zero = [t for t in tickets(res) if t.suggested_stake_fraction == 0]
    assert zero and all(any("exposure limit" in r for r in t.risks) for t in zero)


def test_cap_below_a_narrower_cap_is_raised_to_it():
    res = build_tickets([cand(1)], dict(S, **{"risk.max_stake_pct": 5.0, "risk.max_league_exposure_pct": 1.0,
                                              "risk.max_daily_exposure_pct": 0.5}))
    assert res["report"]["caps"]["max_league_exposure_pct"] == 5.0
    assert res["report"]["caps"]["max_daily_exposure_pct"] == 5.0


def test_no_combination_when_the_dependence_is_not_measured():
    a, b = cand(1, league="E0"), cand(2, league="SP1")                      # same day, different leagues
    assert pair_dependence(a, b, None)["basis"] == "unmeasured"
    res = build_tickets([a, b], S)
    singles = tickets(res, 1)
    assert singles and not tickets(res, 2) and any(t.suggested_stake_fraction > 0 for t in singles)
    assert res["report"]["profiles"]["balanced"]["rejected"]["dependence"] == 1
    # the report shows the limits that hold for any dependence: 0.62 + 0.62 - 1 and 0.62
    assert "between 24.0% and 62.0%" in res["report"]["profiles"]["balanced"]["examples"]["dependence"][0]
    # measured cross-league correlation: the stake is allowed
    wide = {"risk.max_stake_pct": 5.0, "risk.max_league_exposure_pct": 20.0, "risk.max_daily_exposure_pct": 30.0}
    res = build_tickets([a, b], dict(S, **wide), correlation=study())
    assert tickets(res, 2)
    assert all("measured" in t.stake_basis and not t.stake_basis.startswith("No stake") for t in tickets(res, 2))
    assert any(t.suggested_stake_fraction > 0 for t in tickets(res, 2))   # (the singles use most of the event cap)
    # different days have their own measurement; a study without it (before 0.5.2) does not count
    c = cand(3, league="I1", start="2026-12-24T15:00:00+00:00")
    assert pair_dependence(a, c, study())["relation"] == "cross_league_near_days"
    old = {"football": {"relations": {k: v for k, v in study()["football"]["relations"].items() if k.endswith("same_day")}}}
    assert pair_dependence(a, b, old)["ok"] and not pair_dependence(a, c, old)["ok"]


def test_tickets_explain_themselves_and_rejections_are_counted():
    a, b, c = cand(1), cand(2, league="SP1"), cand(3, start="2026-12-21T17:00:00+00:00")   # c: same league/day as a
    res = build_tickets([a, b, c], S, correlation=None)
    assert res["rejected_pairs"] and res["report"]["rejected_pairs"] == res["rejected_pairs"]
    for t in tickets(res):
        assert t.why and any(w.startswith("Ranked #") for w in t.why)
        assert t.pessimistic_prob <= t.est_prob
        assert t.exposure["events"] and t.exposure["unit"]
        assert {d["basis"] for d in t.dependence} <= {"measured"}
    for name, p in res["report"]["profiles"].items():
        assert p["considered"] >= p["passed_limits"] >= p["accepted"]
        assert set(p["rejected"]) <= set(REJECT_REASONS)
    assert sum(p["rejected"].get("dependence", 0) for p in res["report"]["profiles"].values()) >= 1


def test_profile_limits_are_reported_with_examples():
    long_shot = cand(1, p=0.44, cons=0.43, odds=2.6)          # eligible only for the balanced profile
    res = build_tickets([long_shot], S)
    prof = res["report"]["profiles"]
    assert set(prof) == {"conservative", "balanced"}
    assert any("profile minimum" in x for x in prof["conservative"]["ineligible_legs"])
    assert prof["balanced"]["eligible_legs"] == 1


# ----------------------------------------------------------------------------- storage
def test_migration_v8_and_the_history_keeps_the_conservative_values(tmp_path):
    db = Database(tmp_path / "p4.sqlite3")
    cols = {r["name"] for r in db.query("PRAGMA table_info(predictions)")}
    hcols = {r["name"] for r in db.query("PRAGMA table_info(prediction_history)")}
    assert {"conservative_prob", "ev_conservative"} <= cols and {"conservative_prob", "ev_conservative"} <= hcols
    assert migrations.LATEST >= 8 and 8 in {v for v, _ in migrations.MIGRATIONS}
    db.insert("events", dict(id=1, sport="football", league="E0", home="H1", away="A1",
                             start_time=(NOW + timedelta(days=1)).isoformat(), status="scheduled", source="test",
                             created_at=utcnow()))
    c = home(evaluate_event(event(), LOW_MARGIN, pred(0.55), S, evidence=ev_sig(0.6, 0.4, 0.8), now=NOW))
    upsert_prediction(db, None, c)
    p = db.one("SELECT * FROM predictions")
    assert p["conservative_prob"] == pytest.approx(c.conservative_prob, abs=1e-6)
    assert p["ev_conservative"] == pytest.approx(c.ev_conservative, abs=1e-6)
    r = json.loads(p["reasons_json"])
    assert r["evidence_grade"] == "LOW" and set(r["gates"]) == set(GATES)
    assert r["uncertainty"]["ev_interval"][0] == pytest.approx(c.ev_conservative, abs=1e-6)
    h = db.one("SELECT conservative_prob, ev_conservative FROM prediction_history")
    assert h["conservative_prob"] == pytest.approx(c.conservative_prob, abs=1e-6)


# ----------------------------------------------------------------------------- pipeline + API
def test_pipeline_stores_ticket_explanations_and_the_rejection_report(tmp_path, monkeypatch):
    db = Database(tmp_path / "p4run.sqlite3")
    now = datetime.now(timezone.utc)
    evs = []
    for eid, league in ((1, "E0"), (2, "SP1")):
        e = event(eid, hours=30, league=league, now=now)
        db.insert("events", dict(id=eid, sport="football", league=league, home=e["home"], away=e["away"],
                                 start_time=e["start_time"], status="scheduled", source="test", created_at=utcnow()))
        evs.append(e)

    def feed(ctx):   # simulated model output for two events
        return StepResult(output={"events": evs, "risk_status": RiskManager(ctx.db).status(), "preds:football": [
            {"event": e, "pred": pred(0.55), "evidence": ev_sig(0.6, 0.4, 0.8), "offered": LOW_MARGIN}
            for e in evs]})

    by_name = {a.contract.name: a for a in PIPELINE}
    agents = [Agent(Contract(name="feed", title="feed", role="test (simulated input)",
                             provides=("events", "risk_status", "preds:football")), feed)]
    agents += [by_name[n] for n in ("value_detection", "final_decision", "ticket_optimizer", "report")]
    out = Orchestrator(db, agents).run()
    run_id = db.one("SELECT id FROM analysis_runs ORDER BY id DESC LIMIT 1")["id"]
    rows = db.query("SELECT * FROM tickets WHERE run_id=?", (run_id,))
    assert rows, out
    for r in rows:
        risks = json.loads(r["risks_json"])
        assert risks["why"] and risks["stake_basis"] and "pessimistic_prob" in risks and risks["exposure"]
    assert all(len(json.loads(r["legs_json"])) == 1 for r in rows)                     # no study stored: nothing is combined
    store_study(db, "correlation", "football", study()["football"])
    Orchestrator(db, agents).run()
    run_id = db.one("SELECT id FROM analysis_runs ORDER BY id DESC LIMIT 1")["id"]
    doubles = [json.loads(r["risks_json"]) for r in db.query("SELECT * FROM tickets WHERE run_id=?", (run_id,)) if len(json.loads(r["legs_json"])) == 2]
    assert doubles and all(d["dependence"][0]["basis"] == "measured" and d["dependence"][0]["n_pairs"] == 50000 for d in doubles)
    preds = db.query("SELECT reasons_json FROM predictions WHERE qualified=1")
    assert preds and all(json.loads(p["reasons_json"])["evidence_grade"] == "LOW" for p in preds)

    from app.api.main import app
    from app.db import set_db
    from app.pipeline import context
    import pandas as pd
    set_db(db)
    empty = {"football": pd.DataFrame(), "tennis": pd.DataFrame(), "basketball": pd.DataFrame()}
    monkeypatch.setattr(context, "load_datasets", lambda force=False: empty)
    with TestClient(app) as client:
        t = client.get(f"/api/tickets?run_id={run_id}").json()
        assert t["report"] and set(t["report"]["profiles"]) == {"conservative", "balanced"}
        assert t["research"]["tickets"] == 0 and t["tickets"]["research"] == []        # both selections qualified: nothing experimental
        vb = client.get("/api/value-bets").json()["items"]
        assert vb and all(v["ev_conservative"] is not None for v in vb)
        ex = client.get(f"/api/explain/{vb[0]['id']}").json()
        assert ex["evidence_grade"] == "LOW" and ex["gates"] and any("Uncertainty" in p for p in ex["points"])
