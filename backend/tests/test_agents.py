"""Agent orchestration, contracts, invariants, budgets and provider connectors (no network)."""
import time

import pytest
import requests

from app.agents.base import Agent, AgentSkip, Contract, StepResult
from app.agents.orchestrator import Orchestrator, run_detail
from app.agents.pipeline import contradictions
from app.db import Database
from app.providers import api_football, the_odds_api
from app.providers.base import CallMeter, ProviderError, QuotaExceeded, get_json
from app.value_detection.engine import BetCandidate


def cand(**kw):
    base = dict(event_id=1, event_label="A - B", sport="football", league="E0", start_time="2026-12-21T15:00:00+00:00",
                market="1X2", selection="1", line=None, selection_label="Home win", odds=2.2, implied_prob=0.4545,
                fair_market_prob=0.44, market_margin=0.05, model_prob=0.5, model_weight=0.3, adjusted_prob=0.47,
                ev_raw=0.1, ev=0.034, edge=0.03, confidence=70, data_quality=80, probability_score=50,
                value_score=50, risk_score=30, rank_score=1.0, odds_movement_pct=None, model_version="t",
                qualified=True)
    base.update(kw)
    return BetCandidate(**base)


SETTINGS = {"decision.max_odds_age_hours": 24.0, "decision.require_value_vs_reference": True,
            "decision.max_reference_disagreement": 0.10, "decision.injury_review_min_missing": 2}


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "a.sqlite3")


def mk(name, fn, **kw):
    return Agent(Contract(name=name, title=name, role="test", **kw), fn)


def test_llm_agent_can_never_set_probabilities():
    with pytest.raises(ValueError):
        Contract(name="x", title="x", role="x", uses_llm=True, sets_probabilities=True)


def test_timeout_missing_input_and_continuation(db):
    def slow(ctx):
        while True:
            ctx.check()
            time.sleep(0.01)

    agents = [mk("slow", slow, provides=("a",), timeout_s=0.2),
              mk("needs_a", lambda ctx: StepResult(output={"b": ctx.get("a")}), requires=("a",), provides=("b",)),
              mk("fine", lambda ctx: StepResult(output={"summary": {"ok": True}}), provides=("summary",))]
    out = Orchestrator(db, agents).run()
    d = run_detail(db, out["agent_run_id"])
    st = {s["agent"]: s["status"] for s in d["steps"]}
    assert st == {"slow": "timeout", "needs_a": "skipped", "fine": "ok"}
    assert d["progress"] == {"done": 3, "total": 3, "current": None}


def test_only_value_agent_may_qualify_or_change_probabilities(db):
    c = cand(qualified=False)

    def rogue(ctx):
        for x in ctx.get("candidates"):
            x.qualified = True
            x.adjusted_prob = 0.9
        return StepResult(output={"x": 1})

    agents = [mk("make", lambda ctx: StepResult(output={"candidates": [c]}), provides=("candidates",),
                 sets_probabilities=True),
              mk("rogue", rogue, requires=("candidates",), provides=("x",))]
    out = Orchestrator(db, agents).run()
    d = run_detail(db, out["agent_run_id"])
    rogue_step = [s for s in d["steps"] if s["agent"] == "rogue"][0]
    assert rogue_step["status"] == "failed" and "contract violation" in rogue_step["error"]
    assert c.qualified is False and c.adjusted_prob == 0.47


def test_demotion_is_allowed(db):
    c = cand(qualified=True)

    def demote(ctx):
        ctx.get("candidates")[0].qualified = False
        return StepResult(output={"x": 1})

    agents = [mk("make", lambda ctx: StepResult(output={"candidates": [c]}), provides=("candidates",),
                 sets_probabilities=True),
              mk("demote", demote, requires=("candidates",), provides=("x",))]
    d = run_detail(db, Orchestrator(db, agents).run()["agent_run_id"])
    assert [s["status"] for s in d["steps"]] == ["ok", "ok"]


def test_critical_failure_stops_run_fail_safe(db):
    agents = [mk("gate", lambda ctx: StepResult("failed", error="stopped"), provides=("g",), critical=True),
              mk("after", lambda ctx: StepResult(output={"summary": {}}), provides=("summary",))]
    out = Orchestrator(db, agents).run()
    assert out["error"] == "stopped" and out["no_bet"] is True
    d = run_detail(db, out["agent_run_id"])
    assert d["status"] == "failed" and d["steps"][1]["status"] == "skipped"


def test_contract_output_validation_and_skip(db):
    agents = [mk("liar", lambda ctx: StepResult(output={"undeclared": 1}), provides=("y",)),
              mk("skipper", lambda ctx: (_ for _ in ()).throw(AgentSkip("not configured")), provides=("z",))]
    d = run_detail(db, Orchestrator(db, agents).run()["agent_run_id"])
    assert d["steps"][0]["status"] == "failed" and "contract violation" in d["steps"][0]["error"]
    assert d["steps"][1]["status"] == "skipped" and d["steps"][1]["output"]["reason"] == "not configured"


def test_kill_switch_stops_real_pipeline(db):
    db.set_settings({"risk.system_stopped": True})
    out = Orchestrator(db).run()
    assert "kill switch" in out["error"] and out["no_bet"]
    assert db.one("SELECT COUNT(*) n FROM tickets")["n"] == 0


def test_call_meter_child_and_parent_caps():
    parent = CallMeter(limit=3)
    a, b = parent.child(2), parent.child(5)
    a.take("p"), a.take("p")
    with pytest.raises(QuotaExceeded):
        a.take("p")
    b.take("q")
    with pytest.raises(QuotaExceeded):
        b.take("q")
    assert parent.used == 3


def test_contradictions():
    assert contradictions(cand(), SETTINGS, {}, {}) == []
    q = {"events": {1: {"stale_odds": True, "odds_age_hours": 30.0}}, "datasets": {"football": {"stale": True,
                                                                                               "age_days": 40}}}
    w = contradictions(cand(), SETTINGS, q, {})
    assert len(w) == 2 and "30.0h" in w[0] and "40 days" in w[1]
    c = cand()
    c.details["market"] = {"reference_prob": 0.47, "reference_books": 5, "reference_fair_odds": 1 / 0.47,
                           "ev_vs_reference": 0.47 * 2.2 - 1, "model_minus_reference": 0.0}
    assert contradictions(c, SETTINGS, {}, {}) == []            # +EV vs consensus, small gap
    c.details["market"].update(ev_vs_reference=-0.02, model_minus_reference=0.15)
    w = contradictions(c, SETTINGS, {}, {})
    assert any("no value" in x for x in w) and any("differ by 15" in x for x in w)
    inj = {1: {"status": "ok", "home_missing": ["P1", "P2"], "away_missing": []}}
    assert any("2 missing" in x for x in contradictions(cand(), SETTINGS, {}, inj))
    assert contradictions(cand(selection="2", selection_label="Away win"), SETTINGS, {}, inj) == []


ODDS_EVENT = {"id": "e1", "commence_time": "2026-12-21T15:00:00Z", "home_team": "Arsenal", "away_team": "Chelsea",
              "bookmakers": [
                  {"key": "b1", "title": "Book One", "markets": [
                      {"key": "h2h", "outcomes": [{"name": "Arsenal", "price": 2.0}, {"name": "Draw", "price": 3.6},
                                                  {"name": "Chelsea", "price": 3.9}]},
                      {"key": "totals", "outcomes": [{"name": "Over", "price": 1.9, "point": 2.5},
                                                     {"name": "Under", "price": 1.95, "point": 2.5}]}]},
                  {"key": "b2", "title": "Book Two", "markets": [
                      {"key": "h2h", "outcomes": [{"name": "Arsenal", "price": 2.1}, {"name": "Chelsea", "price": 3.7},
                                                  {"name": "Draw", "price": "bad"}]}]}]}


def test_odds_api_normalize_and_consensus():
    n = the_odds_api.normalize_event(ODDS_EVENT)
    assert n and len(n["books"]) == 2
    cons = the_odds_api.consensus(n, "football")
    assert cons[("1X2", "1", None)]["n_books"] == 1            # book two's h2h is incomplete -> excluded
    assert abs(sum(cons[("1X2", s, None)]["prob"] for s in "1X2") - 1) < 1e-9
    assert abs(cons[("OU", "O", 2.5)]["prob"] + cons[("OU", "U", 2.5)]["prob"] - 1) < 1e-9
    assert the_odds_api.normalize_event({**ODDS_EVENT, "commence_time": None}) is None
    assert the_odds_api.normalize_event({"home_team": "x"}) is None


class FakeResp:
    def __init__(self, status=200, data=None, headers=None):
        self.status_code, self._d, self.headers = status, data, headers or {}

    def json(self):
        return self._d


def test_get_json_never_leaks_key_and_records_health(db, monkeypatch):
    def boom(url, params=None, headers=None, timeout=None):
        raise requests.ConnectionError(f"failed {url}?api_key={params['api_key']}")
    monkeypatch.setattr(requests, "get", boom)
    with pytest.raises(ProviderError) as e:
        get_json(db, "the_odds_api", "https://x/v4/sports", params={"api_key": "SECRET123"})
    assert "SECRET123" not in str(e.value)
    h = db.one("SELECT * FROM provider_health ORDER BY id DESC LIMIT 1")
    assert h["status"] == "down" and "SECRET123" not in h["message"]


def test_odds_api_request_and_quota(db, monkeypatch):
    seen = {}

    def fake(url, params=None, headers=None, timeout=None):
        seen.update(url=url, params=params)
        return FakeResp(200, [ODDS_EVENT, {"broken": True}], {"x-requests-remaining": "480", "x-requests-used": "20"})
    monkeypatch.setattr(requests, "get", fake)
    api = the_odds_api.TheOddsAPI(db, "K", CallMeter(limit=1))
    r = api.odds("soccer_epl", "eu", "h2h,totals")
    assert seen["url"].endswith("/v4/sports/soccer_epl/odds") and seen["params"]["oddsFormat"] == "decimal"
    assert r["discarded"] == 1 and r["quota"] == {"remaining": "480", "used": "20", "cost_estimate": 2}
    with pytest.raises(QuotaExceeded):
        api.odds("soccer_epl")
    with pytest.raises(ProviderError):
        the_odds_api.TheOddsAPI(db, "K").odds("../etc")


def test_api_football_envelope(db, monkeypatch):
    payload = {"errors": {"token": "Error/Missing application key"}, "response": []}
    monkeypatch.setattr(requests, "get", lambda *a, **k: FakeResp(200, payload))
    with pytest.raises(ProviderError, match="application key"):
        api_football.APIFootball(db, "K").fixtures_on("2026-12-21")
    good = {"errors": [], "response": [
        {"fixture": {"id": 7, "date": "2026-12-21T15:00:00+00:00"}, "teams": {"home": {"name": "Arsenal"},
                                                                             "away": {"name": "Chelsea"}}},
        {"fixture": {}}]}
    seen = {}

    def fake(url, params=None, headers=None, timeout=None):
        seen.update(headers=headers)
        return FakeResp(200, good)
    monkeypatch.setattr(requests, "get", fake)
    r = api_football.APIFootball(db, "K").fixtures_on("2026-12-21")
    assert r["fixtures"][0]["id"] == 7 and r["discarded"] == 1
    assert seen["headers"]["x-apisports-key"] == "K"


def test_user_stop_cancels_current_step_and_skips_the_rest(db):
    import threading

    from app.agents.orchestrator import request_stop
    started = threading.Event()

    def long(ctx):
        started.set()
        while True:
            ctx.check()
            time.sleep(0.01)

    agents = [mk("long", long, provides=("a",), timeout_s=30),
              mk("after", lambda ctx: StepResult(output={"summary": {"ok": True}}), provides=("summary",))]
    box = {}
    th = threading.Thread(target=lambda: box.setdefault("out", Orchestrator(db, agents).run()))
    th.start()
    assert started.wait(5)
    rid = db.one("SELECT id FROM agent_runs WHERE status='running'")["id"]
    t0 = time.monotonic()
    request_stop(rid)
    th.join(10)
    assert not th.is_alive() and time.monotonic() - t0 < 5
    d = run_detail(db, rid)
    st = {s["agent"]: s["status"] for s in d["steps"]}
    assert st == {"long": "cancelled", "after": "skipped"}
    assert d["status"] == "cancelled"
    assert "stopped by the user" in box["out"]["error"] and box["out"]["no_bet"] is True


def test_kill_switch_during_run_aborts_remaining_steps(db):
    def flip(ctx):
        ctx.db.set_settings({"risk.system_stopped": True})
        return StepResult(output={"a": 1})

    agents = [mk("flip", flip, provides=("a",)),
              mk("after", lambda ctx: StepResult(output={"summary": {"ok": True}}), provides=("summary",))]
    out = Orchestrator(db, agents).run()
    d = run_detail(db, out["agent_run_id"])
    assert {s["agent"]: s["status"] for s in d["steps"]} == {"flip": "ok", "after": "skipped"}
    assert "kill switch" in out["error"]


def test_runs_left_running_are_marked_interrupted(db):
    from app.agents.orchestrator import mark_interrupted
    from app.db import utcnow
    rid = db.insert("agent_runs", dict(started_at=utcnow(), status="running", trigger="manual"))
    db.insert("agent_steps", dict(run_id=rid, agent="x", seq=0, status="running"))
    assert mark_interrupted(db) == 1
    d = run_detail(db, rid)
    assert d["status"] == "interrupted" and d["steps"][0]["status"] == "interrupted"
    assert mark_interrupted(db) == 0
