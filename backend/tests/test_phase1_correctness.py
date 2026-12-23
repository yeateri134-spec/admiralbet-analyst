"""Regression tests for the phase-1 correctness fixes of the quant audit (ELITE_AUDIT_REPORT.md).

Every test reproduces a finding with SIMULATED inputs (marked as such) and proves the fix. Simulated data
here is never evidence that a model or a provider works on real data.
"""
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.agents.base import Agent, Contract, StepResult
from app.agents.orchestrator import Orchestrator, run_detail
from app.agents.pipeline import PIPELINE
from app.config import DEFAULT_SETTINGS, SettingsError, validate_settings
from app.core import migrations
from app.data_collection.store import store_offers
from app.db import Database, utcnow
from app.domain import EventOffer, ModelPrediction, OfferedOdd
from app.learning import paper, registry
from app.learning.closing import closing_line
from app.risk_management.risk import AlreadySettled, RiskManager, local_date
from app.value_detection import engine
from app.value_detection.engine import evaluate_event, model_weight

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
# "holdout": what research/holdout attaches after a passed test on future matches (without it nothing is validated)
EV_SIG = {"n": 5000, "optimal_blend_weight": 0.6, "w_ci95": [0.4, 0.8], "significant": True, "holdout": {"passed": True}}
EVIDENCE = {k: dict(EV_SIG) for k in ("1X2", "DC", "OU:2.5")}


def event(eid=1, hours=24, now=NOW):
    return {"id": eid, "label": f"A{eid} - B{eid}", "sport": "football", "league": "E0",
            "start_time": (now + timedelta(hours=hours)).isoformat()}


def pred(probs, conf=90, dq=85):
    return ModelPrediction(sport="football", model_version="sim", probs=probs, confidence=conf, data_quality=dq)


P_1X2 = {("1X2", "1", None): 0.42, ("1X2", "X", None): 0.27, ("1X2", "2", None): 0.31}
O_1X2 = [OfferedOdd("1X2", "1", None, 3.00), OfferedOdd("1X2", "X", None, 3.40), OfferedOdd("1X2", "2", None, 2.30)]


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "p1.sqlite3")


# ----------------------------------------------------------------------------- C1 / M1: incomplete markets
def test_c1_double_chance_offer_no_longer_crashes_and_uses_1x2_fair():
    probs = {**P_1X2, ("DC", "1X", None): 0.69, ("DC", "X2", None): 0.58, ("DC", "12", None): 0.73}
    offered = O_1X2 + [OfferedOdd("DC", "1X", None, 1.60), OfferedOdd("DC", "X2", None, 1.40),
                       OfferedOdd("DC", "12", None, 1.30)]
    cands = evaluate_event(event(), offered, pred(probs), dict(DEFAULT_SETTINGS), evidence=EVIDENCE, now=NOW)
    dc = {c.selection: c for c in cands if c.market == "DC"}
    one = {c.selection: c for c in cands if c.market == "1X2"}
    assert set(dc) == {"1X", "X2", "12"}
    assert dc["1X"].fair_market_prob == pytest.approx(one["1"].fair_market_prob + one["X"].fair_market_prob)
    assert dc["1X"].fair_source == "derived from 1X2" and dc["1X"].market_margin is None
    assert "derived from 1X2" in dc["1X"].rationale            # build_rationale handles the missing margin


@pytest.mark.parametrize("offered", [
    [OfferedOdd("1X2", "1", None, 3.0), OfferedOdd("1X2", "2", None, 2.3)],                 # 1X2 without X
    [OfferedOdd("OU", "O", 2.5, 1.9)],                                                        # O/U without under
    [OfferedOdd("DC", "1X", None, 1.5)],                                                      # DC without 1X2
])
def test_c1_incomplete_market_is_not_evaluated_and_has_no_assumed_margin(offered):
    probs = {**P_1X2, ("OU", "O", 2.5): 0.55, ("DC", "1X", None): 0.69}
    unpriced = []
    cands = evaluate_event(event(), offered, pred(probs), dict(DEFAULT_SETTINGS), evidence=EVIDENCE, now=NOW,
                           unpriced=unpriced)
    assert cands == []
    assert unpriced and all("no assumed margin" in u["reason"] for u in unpriced)
    assert not hasattr(engine, "TYPICAL_MARGIN")


def test_c1_one_bad_event_does_not_abort_the_run(db, monkeypatch):
    """value_detection isolates a failing event; final_decision (critical) still runs."""
    vd = next(a for a in PIPELINE if a.contract.name == "value_detection")
    good, bad = event(1), event(2)

    def feed(ctx):
        return StepResult(output={"events": [good, bad], "preds:football": [
            {"event": good, "pred": pred(P_1X2), "evidence": EVIDENCE, "offered": O_1X2},
            {"event": bad, "pred": pred({("1X2", "1", None): "not-a-number"}), "evidence": EVIDENCE,
             "offered": O_1X2}]})

    agents = [Agent(Contract(name="feed", title="feed", role="test (simulated input)",
                             provides=("events", "preds:football")), feed), vd,
              Agent(Contract(name="after", title="after", role="test", requires=("candidates",), provides=("x",),
                             critical=True), lambda ctx: StepResult(output={"x": len(ctx.get("candidates"))}))]
    out = Orchestrator(db, agents).run()
    d = run_detail(db, out["agent_run_id"])
    st = {s["agent"]: s for s in d["steps"]}
    assert st["value_detection"]["status"] == "warning"
    assert st["after"]["status"] == "ok"
    assert st["value_detection"]["output"]["event_errors"][0]["event_id"] == 2
    assert any("A2 - B2" in w for w in st["value_detection"]["warnings"])


# ----------------------------------------------------------------------------- C2: the validation gate
def test_c2_gate_cannot_be_switched_off(db):
    # repro A1 of the audit: this offer qualified with require_backtest=False and no evidence
    s = dict(DEFAULT_SETTINGS, **{"filter.require_backtest": False})
    home = [c for c in evaluate_event(event(), O_1X2, pred(P_1X2), s, evidence=None, now=NOW) if c.selection == "1"][0]
    assert not home.qualified and any("UNVALIDATED" in r for r in home.reasons)
    with pytest.raises(KeyError):
        db.set_settings({"filter.require_backtest": False})
    # a value stored by an older version is ignored
    db.execute("INSERT INTO settings(key, value_json) VALUES ('filter.require_backtest', 'false')")
    assert "filter.require_backtest" not in db.get_settings()


@pytest.mark.parametrize("evid,status", [
    ({"n": 5000, "optimal_blend_weight": 0.3, "w_ci95": [0.0, 0.6], "significant": False}, "not_significant"),
    ({"n": 5000, "optimal_blend_weight": 0.3}, "no_interval"),
    ({"n": 100, "optimal_blend_weight": 0.3, "w_ci95": [0.1, 0.5], "significant": True}, "no_evidence"),
    ({"n": 5000, "optimal_blend_weight": 0.3, "w_ci95": [0.1, 0.5], "significant": True}, "backtest_only"),
])
def test_c2_only_significant_evidence_validates(evid, status):
    wi = model_weight(dict(DEFAULT_SETTINGS), {"1X2": evid}, "1X2", 100.0)
    assert wi.status == status and not wi.validated
    c = [c for c in evaluate_event(event(), O_1X2, pred(P_1X2), dict(DEFAULT_SETTINGS), evidence={"1X2": evid},
                                   now=NOW) if c.selection == "1"][0]
    assert not c.qualified and c.validation_status == status


# ----------------------------------------------------------------------------- H10: conservative probability
def test_h10_value_must_survive_the_lower_bound_of_the_weight():
    weak = {"1X2": {"n": 5000, "optimal_blend_weight": 0.6, "w_ci95": [0.01, 0.9], "significant": True,
                    "holdout": {"passed": True}}}
    c = [c for c in evaluate_event(event(), O_1X2, pred(P_1X2), dict(DEFAULT_SETTINGS), evidence=weak, now=NOW)
         if c.selection == "1"][0]
    assert c.ev > DEFAULT_SETTINGS["filter.min_ev"]              # the point estimate looks like value ...
    assert c.ev_conservative <= 0 and not c.qualified           # ... but not at the lower bound
    assert any("lower 95% bound" in r for r in c.reasons)
    strong = [c for c in evaluate_event(event(), O_1X2, pred(P_1X2), dict(DEFAULT_SETTINGS), evidence=EVIDENCE,
                                        now=NOW) if c.selection == "1"][0]
    assert strong.qualified and strong.ev_conservative > 0
    assert strong.conservative_prob < strong.adjusted_prob
    assert strong.fair_odds == pytest.approx(1 / strong.fair_market_prob) and strong.devig_method == "power"


# ----------------------------------------------------------------------------- C3: settings bounds
@pytest.mark.parametrize("bad", [
    {"risk.kelly_fraction": 5.0}, {"risk.max_stake_pct": 100}, {"filter.min_ev": 0}, {"filter.min_edge": 0},
    {"filter.prior_model_weight": 1.0}, {"filter.min_odds": 3.0, "filter.max_odds": 2.0},
    {"risk.system_stopped": "false"}, {"filter.devig_method": "magic"}, {"automation.refresh_minutes": 5},
    {"filter.max_odds": float("nan")}, {"sources.admiralbet_base_url": "http://example.com"},
])
def test_c3_out_of_range_settings_are_refused(bad):
    with pytest.raises(SettingsError):
        validate_settings(bad, dict(DEFAULT_SETTINGS))


def test_c3_api_refuses_and_audits(tmp_path, monkeypatch):
    import app.db as dbmod
    monkeypatch.setattr(dbmod, "_db", Database(tmp_path / "api.sqlite3"))
    from app.api.main import app
    client = TestClient(app)
    for bad in ({"risk.kelly_fraction": 5.0}, {"risk.max_stake_pct": 100}, {"filter.min_ev": 0},
                {"filter.prior_model_weight": 1.0}):
        assert client.put("/api/settings", json=bad).status_code == 400
    r = client.put("/api/settings", json={"risk.kelly_fraction": 0.2})
    assert r.status_code == 200 and r.json()["risk.kelly_fraction"] == 0.2
    log = client.get("/api/audit-log").json()
    assert log[0]["action"] == "settings.update"
    assert log[0]["payload"]["changed"]["risk.kelly_fraction"] == {"from": 0.25, "to": 0.2}
    b = client.get("/api/settings").json()
    assert b["bounds"]["risk.kelly_fraction"] == [0.0, 0.5]


def test_legacy_model_without_validation_record_is_not_market_validated(tmp_path, monkeypatch):
    """A model registered before validation was stored must never look validated (default-deny)."""
    import app.db as dbmod
    db = Database(tmp_path / "api.sqlite3")
    monkeypatch.setattr(dbmod, "_db", db)
    with db.tx() as c:
        c.execute("INSERT INTO model_versions (sport, version, created_at, status, metrics_json) "
                  "VALUES ('football', 'legacy-1', '2026-12-01T00:00:00Z', 'active', '{}')")
    from app.api.main import app
    client = TestClient(app)
    m = client.get("/api/models").json()
    assert m[0]["validation"]["status"] == "NOT MARKET-VALIDATED"
    o = client.get("/api/overview").json()
    assert o["active_models"][0]["validation"]["status"] == "NOT MARKET-VALIDATED"


# ----------------------------------------------------------------------------- H5: price last seen
def test_h5_unchanged_price_updates_last_seen(db):
    start = NOW + timedelta(hours=5)
    offer = EventOffer(source="manual", source_event_id="e1", sport="football", league="E0", start_time=start,
                       home="A", away="B", odds=[OfferedOdd("1X2", "1", None, 2.0)])
    store_offers(db, [offer], captured_at="2026-12-20T08:00:00+00:00")
    r = store_offers(db, [offer], captured_at="2026-12-20T11:00:00+00:00")
    assert r["new_odds_snapshots"] == 0 and r["unchanged_prices_seen"] == 1
    snap = db.one("SELECT * FROM odds_snapshots")
    assert snap["captured_at"] == "2026-12-20T08:00:00+00:00" and snap["last_seen_at"] == "2026-12-20T11:00:00+00:00"
    store_offers(db, [offer], captured_at="2026-12-20T09:00:00+00:00")       # an older import never moves it back
    assert db.one("SELECT last_seen_at FROM odds_snapshots")["last_seen_at"] == "2026-12-20T11:00:00+00:00"


# ----------------------------------------------------------------------------- H4: closing line and CLV
def _snap(db, eid, market, sel, line, odds, captured, last_seen=None):
    db.insert("odds_snapshots", dict(event_id=eid, source="manual", market=market, selection=sel, line=line, odds=odds,
                                     captured_at=captured, last_seen_at=last_seen or captured))


def _ev(db, eid=1, start="2026-12-20T15:00:00+00:00"):
    db.insert("events", dict(id=eid, sport="football", league="E0", home=f"A{eid}", away=f"B{eid}", start_time=start,
                             status="scheduled", source="test", created_at=utcnow()))


def test_h4_stale_price_is_not_a_closing_line(db):
    _ev(db)
    for sel, o in (("1", 2.0), ("X", 3.4), ("2", 3.9)):
        _snap(db, 1, "1X2", sel, None, o, "2026-12-19T15:00:00+00:00")          # a day before the start
    cl = closing_line(db, 1, "1X2", "1", None, "2026-12-20T15:00:00+00:00", 90)
    assert not cl["valid"] and cl["fair_prob"] is None and "not a closing line" in cl["reason"]
    # the same price re-confirmed 30 minutes before the start IS the closing line
    db.execute("UPDATE odds_snapshots SET last_seen_at='2026-12-20T14:30:00+00:00'")
    cl = closing_line(db, 1, "1X2", "1", None, "2026-12-20T15:00:00+00:00", 90)
    assert cl["valid"] and cl["fair_prob"] is not None and cl["fair_prob"] < 1 / 2.0


def test_h4_double_chance_closing_from_1x2(db):
    _ev(db)
    for sel, o in (("1", 2.0), ("X", 3.4), ("2", 3.9)):
        _snap(db, 1, "1X2", sel, None, o, "2026-12-20T14:40:00+00:00")
    _snap(db, 1, "DC", "1X", None, 1.25, "2026-12-20T14:40:00+00:00")
    cl = closing_line(db, 1, "DC", "1X", None, "2026-12-20T15:00:00+00:00", 90)
    one = closing_line(db, 1, "1X2", "1", None, "2026-12-20T15:00:00+00:00", 90)
    x = closing_line(db, 1, "1X2", "X", None, "2026-12-20T15:00:00+00:00", 90)
    assert cl["fair_prob"] == pytest.approx(one["fair_prob"] + x["fair_prob"])


# ----------------------------------------------------------------------------- H6 / M9 / M8: paper ledger
def pcand(eid, sel="1", start="2027-01-01T15:00:00+00:00", rank=1.0, qualified=True, league="E0", odds=2.2):
    return SimpleNamespace(event_id=eid, sport="football", league=league, event_label=f"A{eid} - B{eid}",
                           start_time=start, market="1X2", selection=sel, line=None, odds=odds, model_version="sim",
                           model_prob=0.52, adjusted_prob=0.5, fair_market_prob=0.47, ev=0.1, confidence=80.0,
                           data_quality=85.0, qualified=qualified, rank_score=rank, conservative_prob=0.48,
                           devig_method="power", fair_odds=1 / 0.47)


def test_h6_one_paper_bet_per_event(db):
    for i in (1, 2):
        _ev(db, i, "2027-01-01T15:00:00+00:00")
    n = paper.record_qualified(db, [pcand(1, "1", rank=1.0), pcand(1, "X", rank=2.0), pcand(2, "2")], {}, now=NOW)
    assert n == 2
    rows = db.query("SELECT event_id, selection FROM paper_bets ORDER BY event_id")
    assert rows == [{"event_id": 1, "selection": "X"}, {"event_id": 2, "selection": "2"}]   # best per event
    assert paper.record_qualified(db, [pcand(1, "2", rank=9.0)], {}, now=NOW) == 0
    row = dict(db.one("SELECT * FROM paper_bets WHERE event_id=1"))
    row.pop("id")
    row["selection"] = "1"
    with pytest.raises(sqlite3.IntegrityError):              # the database refuses it too
        db.insert("paper_bets", row)


def test_m9_no_paper_bet_close_to_or_after_the_start(db):
    _ev(db, 1, (NOW + timedelta(minutes=5)).isoformat())
    assert paper.record_qualified(db, [pcand(1, start=(NOW + timedelta(minutes=5)).isoformat())], {}, now=NOW) == 0
    row = {"created_at": NOW.isoformat(), "event_id": 1, "start_time": (NOW + timedelta(minutes=5)).isoformat(),
           "market": "1X2", "selection": "1", "odds_taken": 2.0, "prev_hash": "0" * 64, "hash": "x"}
    with pytest.raises(sqlite3.IntegrityError):
        db.insert("paper_bets", row)


def test_m8_settlement_chain_detects_altered_results(db):
    _ev(db, 1, "2027-01-01T15:00:00+00:00")
    paper.record_qualified(db, [pcand(1)], {}, now=NOW)
    db.insert("predictions", dict(event_id=1, created_at="x", sport="football", event_label="A1 - B1",
                                  start_time="2027-01-01T15:00:00+00:00", market="1X2", selection="1", odds=2.2,
                                  implied_prob=0.45, model_prob=0.5, adjusted_prob=0.5, ev=0.1, confidence=80,
                                  data_quality=85, risk_score=40, value_score=50, qualified=1, model_version="sim",
                                  result="lost", won=0))
    assert paper.settle_paper(db) == 1
    v = paper.verify_chain(db)
    assert v["ok"] and v["settlements"] == 1
    with pytest.raises(sqlite3.IntegrityError):              # never re-settled
        db.execute("UPDATE paper_bets SET status='won', pnl_flat=1.2 WHERE id=1")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE paper_settlements SET status='won'")
    db.execute("DROP TRIGGER paper_bets_settle_once")        # someone edits the file directly ...
    db.execute("UPDATE paper_bets SET status='won', pnl_flat=1.2 WHERE id=1")
    v = paper.verify_chain(db)
    assert not v["ok"] and "differs from the settlement chain" in v["reason"]


# ----------------------------------------------------------------------------- H7: validation status
def _settled(n, leagues=("E0", "D1", "SP1"), win_every=2, odds=2.3, clv=0.02, start="2024-01-06"):
    t0 = datetime.fromisoformat(start)
    return [{"odds_taken": odds, "status": "won" if i % win_every == 0 else "lost", "league": leagues[i % len(leagues)],
             "start_time": (t0 + timedelta(days=i // 3)).isoformat(), "clv": clv, "fair_market_prob": 0.42}
            for i in range(n)]


def test_h7_small_sample_is_not_validated():
    v = paper.validation_status(_settled(100))
    assert v["status"] == "NOT VALIDATED" and "sample" in v["failed"]


def test_h7_all_criteria_pass_only_with_a_clear_simulated_edge():
    v = paper.validation_status(_settled(600))      # SIMULATED: 50% wins at 2.30 = +15% yield, positive CLV
    assert v["status"] == "PASSED MINIMUM CRITERIA", v["failed"]
    assert "not a guarantee" in v["note"]


def test_h7_concentration_negative_clv_and_instability_fail():
    assert "not_concentrated_league" in paper.validation_status(_settled(600, leagues=("E0",)))["failed"]
    assert "clv_positive" in paper.validation_status(_settled(600, clv=-0.01))["failed"]
    rows = _settled(600)
    for r in rows[:300]:
        r["status"] = "lost"                                  # all the profit in the second half
    assert "stable_over_time" in paper.validation_status(rows)["failed"]


# ----------------------------------------------------------------------------- H9: real bets and daily limit
def test_h9_resettle_refused_and_correction_audited(db):
    rm = RiskManager(db)
    b = rm.record_user_bet(None, 10, 2.0)
    rm.settle_user_bet(b, "lost")
    with pytest.raises(AlreadySettled):
        rm.settle_user_bet(b, "won")                         # repro A4: lost -> won used to flip P&L silently
    with pytest.raises(ValueError):
        rm.correct_user_bet(b, "won", "")
    rm.correct_user_bet(b, "won", "entered the wrong result")
    assert db.one("SELECT pnl FROM user_bets WHERE id=?", (b,))["pnl"] == 10.0
    a = db.one("SELECT * FROM audit_log WHERE action='user_bet.correct'")
    assert a["reason"] == "entered the wrong result" and json.loads(a["payload_json"])["from"]["status"] == "lost"


def test_h9_daily_limit_counts_the_settlement_day(db):
    rm = RiskManager(db)
    db.set_settings({"risk.max_budget": 1000, "risk.daily_loss_limit": 5})
    b = rm.record_user_bet(None, 10, 2.0)
    db.execute("UPDATE user_bets SET created_at=? WHERE id=?",
               ((datetime.now(timezone.utc) - timedelta(days=1)).isoformat(), b))    # placed yesterday
    rm.settle_user_bet(b, "lost")                                                     # lost today
    st = rm.status()                                                                  # repro A5
    assert st["today_pnl"] == -10.0 and st["daily_limit_reached"] and rm.suggest_stake(0.05) is None
    assert st["stake_label"].startswith("EXPERIMENTAL")


def test_h9_api_returns_409_on_resettle(tmp_path, monkeypatch):
    import app.db as dbmod
    monkeypatch.setattr(dbmod, "_db", Database(tmp_path / "api2.sqlite3"))
    from app.api.main import app
    client = TestClient(app)
    bid = client.post("/api/bets", json={"stake": 10, "total_odds": 2.0}).json()["id"]
    assert client.post(f"/api/bets/{bid}/settle", json={"status": "lost"}).status_code == 200
    assert client.post(f"/api/bets/{bid}/settle", json={"status": "won"}).status_code == 409
    assert client.post(f"/api/bets/{bid}/correct", json={"status": "won", "reason": "x"}).status_code == 400
    assert client.post(f"/api/bets/{bid}/correct", json={"status": "won", "reason": "wrong button"}).status_code == 200


def test_h9_local_day_is_belgrade():
    assert local_date("2026-12-20T23:30:00+00:00").isoformat() == "2026-12-21"      # CET = UTC+1
    assert local_date("2026-07-01T22:30:00+00:00").isoformat() == "2026-07-02"      # CEST = UTC+2
    assert local_date("2026-07-01T21:30:00+00:00").isoformat() == "2026-07-01"


# ----------------------------------------------------------------------------- H3: model registry
def _scores(n, ll, seed=0, shift=0.0):
    rng = np.random.default_rng(seed)
    base = datetime(2024, 8, 1)
    return {f"m{i}": {"ll": float(ll + rng.normal(0, 0.05) + shift), "date": (base + timedelta(days=i // 10)).date().isoformat()}
            for i in range(n)}


def test_h3_registry_requires_significant_improvement(db, monkeypatch, tmp_path):
    monkeypatch.setattr(registry, "model_dir", lambda sport: tmp_path)
    no_sig = {"1X2": {"n": 5000, "significant": False}}
    first = registry.register(db, "football", "v1", {"log_loss": 0.9887, "n_eval": 2000},
                              oos_scores=_scores(2000, 0.99), evidence=no_sig)
    assert first["status"] == "active" and first["validation"] == "NOT MARKET-VALIDATED"
    # repro A7: a slightly WORSE model used to become active through the tolerance
    worse = registry.register(db, "football", "v2", {"log_loss": 0.9896, "n_eval": 2000},
                              oos_scores=_scores(2000, 0.99, seed=0, shift=0.0009), evidence=no_sig)
    assert worse["status"] == "candidate"
    better = registry.register(db, "football", "v3", {"log_loss": 0.97, "n_eval": 2000},
                               oos_scores=_scores(2000, 0.99, seed=0, shift=-0.02), evidence=no_sig)
    assert better["status"] == "active" and better["comparison"]["ci95"][1] < 0
    legacy = registry.register(db, "football", "v4", {"log_loss": 0.90, "n_eval": 2000})
    assert legacy["status"] == "candidate"                      # no per-match scores: no automatic promotion


def test_h3_manual_promotion_needs_a_reason(db, monkeypatch, tmp_path):
    monkeypatch.setattr(registry, "model_dir", lambda sport: tmp_path)
    registry.register(db, "tennis", "t1", {"log_loss": 0.6, "n_eval": 2000}, oos_scores=_scores(2000, 0.6))
    registry.register(db, "tennis", "t2", {"log_loss": 0.61, "n_eval": 2000}, oos_scores=_scores(2000, 0.61))
    with pytest.raises(ValueError):
        registry.promote(db, "tennis", "t2", "")
    registry.promote(db, "tennis", "t2", "reviewed the backtest report manually")
    assert registry.active_version(db, "tennis")["version"] == "t2"
    assert db.one("SELECT reason FROM audit_log WHERE action='model.promote'")["reason"].startswith("reviewed")


# ----------------------------------------------------------------------------- migration v5
def test_migration_v5_removes_the_old_switch(tmp_path):
    from app.db import SCHEMA
    p = tmp_path / "old.sqlite3"
    c = sqlite3.connect(p)
    c.executescript(SCHEMA)
    c.execute("INSERT INTO settings(key, value_json) VALUES ('filter.require_backtest', 'false')")
    c.commit()
    c.close()
    d = Database(p)
    assert 5 in d.applied_migrations and migrations.current_version(d._conn) >= 5
    assert d.one("SELECT 1 x FROM settings WHERE key='filter.require_backtest'") is None
    trig = {r["name"] for r in d.query("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert {"paper_bets_one_per_event", "paper_bets_pre_kickoff", "paper_bets_settle_once",
            "paper_settlements_immutable", "audit_log_immutable"} <= trig
    d.insert("audit_log", dict(created_at=utcnow(), action="x", payload_json="{}"))
    with pytest.raises(sqlite3.IntegrityError):
        d.execute("DELETE FROM audit_log")
    with pytest.raises(sqlite3.IntegrityError):
        d.execute("UPDATE audit_log SET action='y'")


# ----------------------------------------------------------------------------- H1 / H2: backtest = production policy
def test_h1_h2_backtest_uses_nested_selection_and_the_production_gate():
    from app.backtesting.football import run_football_backtest
    from tests.test_backtesting import simulate_with_odds
    df = simulate_with_odds(seed=3, noise=0.35, seasons=("2021", "2122", "2223", "2324", "2425"))   # SIMULATED
    res = run_football_backtest(df, ["2122", "2223", "2324", "2425"], kinds=("lr",), log=lambda *a: None)
    rep = res.report
    nested = rep["model_comparison_1x2"]["nested_selection"]
    first = sorted(nested["by_season"])[0]
    assert nested["by_season"][first] == "dc"                         # no earlier season to choose on
    assert res.artifact.metrics["1x2_log_loss"] == pytest.approx(nested["log_loss"])   # honest metric is stored
    for season, w in rep["betting"]["season_weights"].items():
        for m, wt in w.items():
            assert set(wt) >= {"w", "w_lo", "w_ci95", "significant"}
            if not wt["significant"]:
                assert wt["w"] == 0.0 and not [b for b in rep["bets_sample"]
                                                if b["season"] == season and b["market"] == m.split(":")[0]]
    assert res.oos_scores and len(res.oos_scores) == rep["n_eval_matches"]
