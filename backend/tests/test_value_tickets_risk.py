from datetime import datetime, timedelta, timezone

import pytest

from app.config import DEFAULT_SETTINGS
from app.db import Database
from app.domain import ModelPrediction, OfferedOdd
from app.odds_monitor.monitor import check_value_changes, detect_moves, first_seen_map, odds_history
from app.risk_management.risk import RiskManager
from app.ticket_builder.builder import NO_TICKET_MESSAGE, build_tickets, evaluate_combo
from app.value_detection.devig import (devig_multiplicative, devig_power, devig_shin, overround)
from app.value_detection.engine import best_per_event, evaluate_event


def test_formulas_from_spec():
    # Spec example: odds 2.00, model 58% -> implied 50%, EV +16%
    assert 1 / 2.0 == 0.5
    assert 0.58 * 2.0 - 1 == pytest.approx(0.16)


@pytest.mark.parametrize("fn", [devig_multiplicative, devig_power, devig_shin])
def test_devig_sums_to_one(fn):
    odds = [1.80, 3.60, 4.50]
    p = fn(odds)
    assert sum(p) == pytest.approx(1.0, abs=1e-9)
    assert p[0] > p[1] > p[2]


def test_overround():
    assert overround([1.90, 1.90]) == pytest.approx(2 / 1.9 - 1)


def test_power_devig_shifts_margin_to_longshot():
    odds = [1.25, 6.0, 12.0]
    pm, pp = devig_multiplicative(odds), devig_power(odds)
    assert pp[0] > pm[0] and pp[2] < pm[2]


def future(hours=24):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


def pred(probs, conf=80, dq=80):
    return ModelPrediction(sport="football", model_version="test", probs=probs, confidence=conf, data_quality=dq)


EVIDENCE = {m: {"n": 5000, "optimal_blend_weight": 0.6, "w_ci95": [0.4, 0.8], "significant": True, "holdout": {"passed": True}}
            for m in ("1X2", "OU:2.5", "BTTS", "ML", "DC")}
EVENT = {"id": 1, "label": "A - B", "sport": "football", "league": "E0", "start_time": future()}
ODDS_1X2 = [OfferedOdd("1X2", "1", None, 2.10), OfferedOdd("1X2", "X", None, 3.40), OfferedOdd("1X2", "2", None, 3.60)]


def test_value_bet_qualifies_only_with_real_edge():
    s = dict(DEFAULT_SETTINGS)
    p = {("1X2", "1", None): 0.56, ("1X2", "X", None): 0.24, ("1X2", "2", None): 0.20}
    cands = {c.selection: c for c in evaluate_event(EVENT, ODDS_1X2, pred(p), s, evidence=EVIDENCE)}
    home = cands["1"]
    assert home.implied_prob == pytest.approx(1 / 2.10)
    assert home.fair_market_prob < home.implied_prob             # margin removed
    assert home.fair_market_prob < home.adjusted_prob < home.model_prob   # shrinkage
    assert home.ev == pytest.approx(home.adjusted_prob * 2.10 - 1)
    assert home.qualified, home.reasons
    assert not cands["X"].qualified and not cands["2"].qualified


def test_positive_raw_ev_is_not_enough():
    s = dict(DEFAULT_SETTINGS)
    # model only slightly above market -> raw EV > 0 but shrunk EV < 3%
    p = {("1X2", "1", None): 0.50, ("1X2", "X", None): 0.27, ("1X2", "2", None): 0.23}
    home = [c for c in evaluate_event(EVENT, ODDS_1X2, pred(p), s, evidence=EVIDENCE) if c.selection == "1"][0]
    assert home.ev_raw > 0 and not home.qualified
    assert any("shrinkage" in r for r in home.reasons)


def test_suspicious_disagreement_and_low_quality_rejected():
    s = dict(DEFAULT_SETTINGS)
    p = {("1X2", "1", None): 0.75, ("1X2", "X", None): 0.15, ("1X2", "2", None): 0.10}
    home = [c for c in evaluate_event(EVENT, ODDS_1X2, pred(p), s, evidence=EVIDENCE) if c.selection == "1"][0]
    assert not home.qualified and any("disagrees with market" in r for r in home.reasons)
    p2 = {("1X2", "1", None): 0.56, ("1X2", "X", None): 0.24, ("1X2", "2", None): 0.20}
    home2 = [c for c in evaluate_event(EVENT, ODDS_1X2, pred(p2, dq=40), s, evidence=EVIDENCE) if c.selection == "1"][0]
    assert not home2.qualified and any("Data quality" in r for r in home2.reasons)


def test_kill_switch_and_started_events_block():
    s = dict(DEFAULT_SETTINGS, **{"risk.system_stopped": True})
    p = {("1X2", "1", None): 0.56, ("1X2", "X", None): 0.24, ("1X2", "2", None): 0.20}
    assert not any(c.qualified for c in evaluate_event(EVENT, ODDS_1X2, pred(p), s, evidence=EVIDENCE))
    started = dict(EVENT, start_time=future(-1))
    assert not any(c.qualified for c in evaluate_event(started, ODDS_1X2, pred(p), dict(DEFAULT_SETTINGS), evidence=EVIDENCE))


def test_adverse_odds_movement_blocks():
    s = dict(DEFAULT_SETTINGS)
    p = {("1X2", "1", None): 0.56, ("1X2", "X", None): 0.24, ("1X2", "2", None): 0.20}
    home = [c for c in evaluate_event(EVENT, ODDS_1X2, pred(p), s, evidence=EVIDENCE, first_seen_odds={("1X2", "1", None): 2.40})
            if c.selection == "1"][0]
    assert home.odds_movement_pct < -8 and not home.qualified


def make_cands(n, prob=0.6, odds=1.95, conf=80, dq=85):
    out = []
    for i in range(n):
        e = dict(EVENT, id=i + 1, label=f"T{i} - U{i}", league=f"L{i}")
        p = {("1X2", "1", None): prob, ("1X2", "X", None): (1 - prob) / 2, ("1X2", "2", None): (1 - prob) / 2}
        offered = [OfferedOdd("1X2", "1", None, odds), OfferedOdd("1X2", "X", None, 3.8),
                   OfferedOdd("1X2", "2", None, 4.2)]            # inverse odds above 1: below 1 there is no fair price
        out += evaluate_event(e, offered, pred(p, conf, dq), dict(DEFAULT_SETTINGS), evidence=EVIDENCE)
    return best_per_event(out)


def test_unvalidated_market_never_qualifies():
    p = {("1X2", "1", None): 0.56, ("1X2", "X", None): 0.24, ("1X2", "2", None): 0.20}
    home = [c for c in evaluate_event(EVENT, ODDS_1X2, pred(p), dict(DEFAULT_SETTINGS)) if c.selection == "1"][0]
    assert not home.qualified and any("backtest evidence" in r for r in home.reasons)


def test_no_bet_message_when_nothing_qualifies():
    r = build_tickets([], dict(DEFAULT_SETTINGS))
    assert r["message"].startswith(NO_TICKET_MESSAGE) and not any(r["tickets"].values())


def test_tickets_respect_profiles_and_never_repeat_events():
    cands = make_cands(5)
    assert all(c.qualified for c in cands)
    r = build_tickets(cands, dict(DEFAULT_SETTINGS))
    assert r["tickets"]["conservative"], r
    for prof, tickets in r["tickets"].items():
        for t in tickets:
            ids = [l["event_id"] for l in t.legs]
            assert len(ids) == len(set(ids))
            assert t.est_ev > 0
            assert t.est_prob == pytest.approx(
                __import__("math").prod(l["adjusted_prob"] for l in t.legs), rel=1e-3)
    for t in r["tickets"]["conservative"]:
        assert len(t.legs) <= 2 and t.est_prob >= 0.40


def test_combo_math():
    cands = make_cands(2)
    e = evaluate_combo(cands)
    assert e["odds"] == pytest.approx(1.95 ** 2)
    assert e["ev"] == pytest.approx(e["p"] * e["odds"] - 1)
    assert e["ev_pess"] < e["ev"]


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "t.sqlite3")


def test_risk_manager_limits(db):
    rm = RiskManager(db)
    assert rm.suggest_stake(0.05) is None            # budget not set
    db.set_settings({"risk.max_budget": 1000, "risk.max_stake_pct": 2.0, "risk.daily_loss_limit": 50})
    assert rm.suggest_stake(0.05) == 20.0            # capped at 2%
    b = rm.record_user_bet(None, 40, 2.0)
    rm.settle_user_bet(b, "lost")
    st = rm.status()
    assert st["staking_bankroll"] == 960 and st["realised_pnl"] == -40
    assert rm.suggest_stake(0.05) == 10.0            # remaining daily allowance 50-40
    b2 = rm.record_user_bet(None, 10, 2.0)
    rm.settle_user_bet(b2, "lost")
    assert rm.status()["daily_limit_reached"] and rm.suggest_stake(0.05) is None
    rm.set_stopped(True)
    assert not rm.status()["can_suggest"]


def test_stake_does_not_increase_after_loss(db):
    rm = RiskManager(db)
    db.set_settings({"risk.max_budget": 1000, "risk.max_stake_pct": 10.0})
    before = rm.suggest_stake(0.02)
    b = rm.record_user_bet(None, 100, 2.0)
    rm.settle_user_bet(b, "lost")
    assert rm.suggest_stake(0.02) < before


def test_odds_monitor_moves_and_value_gone(db):
    eid = db.upsert_event("football", "E0", future(48), "A", "B", "test", "1")
    db.add_odds_snapshot(eid, "test", "1X2", "1", None, 2.10, "2026-01-01T10:00:00+00:00")
    db.add_odds_snapshot(eid, "test", "1X2", "1", None, 1.90, "2026-01-01T12:00:00+00:00")
    h = odds_history(db, eid)
    assert h[0]["opening"] == 2.10 and h[0]["current"] == 1.90
    assert first_seen_map(db, eid)[("1X2", "1", None)] == 2.10
    assert detect_moves(db)[0]["since_open_pct"] < -5
    db.insert("predictions", dict(event_id=eid, created_at="x", sport="football", league="E0", event_label="A - B",
                                  start_time=future(48), market="1X2", selection="1", line=None, odds=2.10,
                                  implied_prob=1 / 2.1, fair_market_prob=0.45, model_prob=0.55, adjusted_prob=0.50,
                                  ev=0.05, confidence=80, data_quality=80, risk_score=30, value_score=50,
                                  qualified=1, model_version="t"))
    ch = check_value_changes(db, 0.03)
    assert ch and ch[0]["status"] == "value_gone"
    check_value_changes(db, 0.03)
    assert len(db.query("SELECT * FROM alerts WHERE kind='value_gone'")) == 1   # deduplicated


def test_stake_uses_pessimistic_kelly():
    cands = make_cands(2)
    e = evaluate_combo(cands[:1])
    assert e["kelly_pess"] < e["kelly"]
    r = build_tickets(cands, dict(DEFAULT_SETTINGS))
    for prof, tickets in r["tickets"].items():
        for t in tickets:
            assert t.suggested_stake_fraction <= 0.25 + 1e-9
            assert any("conservative probability" in a for a in t.assumptions)
            assert t.stake_label.startswith("EXPERIMENTAL")


def test_event_exposure_capped_across_profiles():
    cands = make_cands(5)
    s = dict(DEFAULT_SETTINGS)
    s["tickets.max_tickets_per_event"] = 1
    r = build_tickets(cands, s)
    seen = [l["event_id"] for ts in r["tickets"].values() for t in ts for l in t.legs]
    assert len(seen) == len(set(seen))
    s = dict(DEFAULT_SETTINGS)
    s["risk.max_stake_pct"] = 0.5          # 0.5% of budget per event across all tickets
    r = build_tickets(cands, s)
    exposure: dict = {}
    for ts in r["tickets"].values():
        for t in ts:
            for l in t.legs:
                exposure[l["event_id"]] = exposure.get(l["event_id"], 0) + t.suggested_stake_fraction
    assert all(v <= 0.005 + 1e-6 for v in exposure.values())
