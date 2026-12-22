"""Elite Quant Engine, phases 7 to 9: visible rejection reasons, exposure over earlier runs, results that never came."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.agents import pipeline as ap
from app.config import DEFAULT_SETTINGS
from app.db import Database, set_db, utcnow
from app.learning.settlement import why_no_result
from app.ticket_builder.builder import build_tickets, open_exposure
from tests.test_phase4_value_tickets import S, cand


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "risk.sqlite3")
    set_db(d)
    return d


def _ticket(db, start, fraction=0.02, status="proposed", event_id=900, league="E0", result=None, risks=None):
    legs = [{"event_id": event_id, "league": league, "start_time": start, "market": "1X2", "selection": "1", "line": None}]
    r = {"stake_fraction": fraction} if risks is None else risks
    return db.insert("tickets", dict(created_at=utcnow(), category="conservative", legs_json=json.dumps(legs), total_odds=2.0,
                                     est_prob=.5, est_ev=.05, risks_json=json.dumps(r), status=status, result=result))


def _tickets(res):
    return [t for v in res["tickets"].values() for t in v]


def test_open_tickets_of_earlier_runs_use_up_the_limits(db):
    c = cand(1, start=(datetime.now(timezone.utc) + timedelta(hours=6)).isoformat())
    free = build_tickets([c], S)
    want = max(t.suggested_stake_fraction for t in _tickets(free))
    assert want > 0
    _ticket(db, c.start_time, 0.04, league=c.league)                 # the league limit (4%) is already used
    ex = open_exposure(db)
    assert ex["tickets"] == 1 and ex["league"][c.league] == pytest.approx(0.04) and ex["open"]["all"] == pytest.approx(0.04)
    full = build_tickets([c], S, open_exposure=ex)
    assert all(t.suggested_stake_fraction == 0 for t in _tickets(full))
    assert any("open earlier tickets" in r for t in _tickets(full) for r in t.risks)
    assert full["report"]["open_before"] == {"tickets": 1, "stake_pct": 4.0}


def test_the_limit_over_all_days_binds_even_when_every_day_is_below_its_own(db):
    c = cand(1, start=(datetime.now(timezone.utc) + timedelta(hours=6)).isoformat())
    base = datetime.fromisoformat(c.start_time.replace("Z", "+00:00"))
    for i in range(1, 6):                                            # five other days and leagues, 2% each
        _ticket(db, (base + timedelta(days=i)).isoformat(), 0.02, event_id=900 + i, league=f"L{i}")
    t = _tickets(build_tickets([c], S, open_exposure=open_exposure(db)))
    assert t and all(x.suggested_stake_fraction == 0 for x in t)
    assert any("all open tickets" in r for x in t for r in x.risks)


def test_only_open_tickets_count(db):
    now = datetime.now(timezone.utc)
    soon, past = (now + timedelta(hours=5)).isoformat(), (now - timedelta(hours=9)).isoformat()
    for kw in (dict(status="superseded"), dict(status="rejected_by_user"), dict(result="won")):
        _ticket(db, soon, **kw)
    _ticket(db, past)                                                 # finished, waits for a result
    _ticket(db, soon, 0.0)
    assert open_exposure(db)["tickets"] == 0
    _ticket(db, soon, status="accepted_by_user")
    assert open_exposure(db)["tickets"] == 1
    _ticket(db, soon, risks={"risks": []})                            # stored by an older version: assume the most it can be
    assert open_exposure(db)["open"]["all"] == pytest.approx(0.02 + db.get_settings()["risk.max_stake_pct"] / 100)


def test_an_old_price_is_a_visible_reason_also_when_something_else_failed(db, monkeypatch):
    c = cand(1)
    c.qualified, c.reasons, c.gates = False, ["Model weight not validated"], {}
    monkeypatch.setattr(ap, "upsert_prediction", lambda *a: None)
    values = {"candidates": [c], "analysis_run_id": 1}
    quality = {"events": {c.event_id: {"stale_odds": True, "odds_age_hours": 40.0}}}
    ctx = SimpleNamespace(settings=dict(DEFAULT_SETTINGS), db=db, check=lambda: None, get=values.get,
                          opt=lambda k, d=None: quality if k == "quality" else d)
    getattr(ap.final_decision, "fn", ap.final_decision)(ctx)
    assert c.reasons[0] == "Model weight not validated" and "40.0h exceeds" in c.reasons[1]
    assert c.gates["freshness"]["status"] == "fail" and c.qualified is False


@pytest.mark.parametrize("age,confirmed", [(2.0, True), (30.0, False), (None, False)])
def test_an_old_consensus_of_other_bookmakers_never_confirms(age, confirmed):
    c = cand(1)
    c.gates = {}
    c.details = {"market": {"reference_prob": c.adjusted_prob, "ev_vs_reference": 0.05, "model_minus_reference": 0.01,
                            "reference_books": 6, "reference_fair_odds": 1.9, "reference_age_hours": age}}
    _, agrees = ap._final_checks(c, dict(DEFAULT_SETTINGS), {})
    assert agrees is confirmed
    text = " ".join(c.gates["market_comparison"]["detail"])
    assert ("not counted as confirmation" in text) is (not confirmed)


def test_a_missing_result_is_explained_and_never_invented(db):
    now = datetime.now(timezone.utc)

    def ev(i, sport="football", days=1, league=None):
        e = {"id": i, "sport": sport, "start_time": (now - timedelta(days=days)).isoformat()}
        db.insert("events", dict(id=i, sport=sport, start_time=e["start_time"], home="A", away="B", status="scheduled",
                                 source="test", source_event_id=str(i), created_at=utcnow()))
        if league:
            db.insert("event_mapping", dict(event_id=i, dataset="football", league=league, home="A", away="B"))
        return e
    assert "no result source" in why_no_result(db, ev(1, "basketball"))
    assert "could not be matched" in why_no_result(db, ev(2))
    assert "not among the downloaded" in why_no_result(db, ev(3, league="EC"))
    assert "within a few days" in why_no_result(db, ev(4, league="E0"))
    assert "postponed" in why_no_result(db, ev(5, league="E0", days=9))
    from app.api.routes_ui import event_board
    rows = {e["id"]: e for e in event_board()["awaiting_result"]}
    assert set(rows) == {2, 3, 4, 5} and all(e["awaiting_reason"] and e["status"] == "scheduled" for e in rows.values())
    assert [e["id"] for e in event_board(sport="basketball")["awaiting_result"]] == [1]      # kept, not on the football board
    assert db.one("SELECT COUNT(*) n FROM events WHERE home_score IS NOT NULL")["n"] == 0


def test_settlement_checks_the_paper_record_and_reports_a_change(db, monkeypatch):
    from app.pipeline import context, tasks
    monkeypatch.setattr(tasks, "settlement_due", lambda _db: {"events": 0, "football_events": 0, "open_paper_bets": 1})
    monkeypatch.setattr(context, "load_datasets", lambda: {"football": None, "tennis": None})
    monkeypatch.setattr("app.learning.settlement.settle", lambda *a, **k: {"events": 0, "predictions": 0, "tickets": 0, "paper_bets": 0})
    assert tasks.settlement_fn(print)["paper_ledger_ok"] is True
    monkeypatch.setattr("app.learning.paper.verify_chain", lambda _db: {"ok": False, "broken_at_id": 3, "reason": "record content changed"})
    assert tasks.settlement_fn(print)["paper_ledger_ok"] is False
    a = db.one("SELECT level, message FROM alerts WHERE kind='integrity'")
    assert a["level"] == "critical" and "Entry 3" in a["message"]
