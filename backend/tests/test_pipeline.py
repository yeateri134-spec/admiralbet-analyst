"""End-to-end pipeline on SIMULATED data (test-only; never shown in the app)."""
import json
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from app.backtesting.football import run_football_backtest
from app.data_collection.admiralbet.providers import ManualImportProvider
from app.data_collection.store import store_offers
from app.db import Database
from app.learning import settlement
from app.learning.registry import active_version, register, save_artifact
from app.learning.reports import INSUFFICIENT, performance
from app.pipeline import context, daily
from test_backtesting import simulate_with_odds


@pytest.fixture
def env(tmp_path, monkeypatch):
    import app.learning.registry as reg
    monkeypatch.setattr(reg, "model_dir", lambda sport: (tmp_path / sport).mkdir(exist_ok=True) or tmp_path / sport)
    db = Database(tmp_path / "db.sqlite3")
    # simulated history ends shortly before 'now' so fixtures are upcoming
    df = simulate_with_odds(seed=1, noise=0.35, seasons=("2021", "2122", "2223", "2324", "2425"))
    shift = (pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None) - pd.Timedelta(days=3)) - df["date"].max()
    df["date"] = df["date"] + pd.Timedelta(days=shift.days)
    data = {"football": df, "tennis": pd.DataFrame(), "basketball": pd.DataFrame()}
    monkeypatch.setattr(context, "load_datasets", lambda force=False: data)
    res = run_football_backtest(df, ["2122", "2223", "2324", "2425"], kinds=("lr",), log=lambda *a: None)
    save_artifact("football", res.artifact.version, res.artifact)
    register(db, "football", res.artifact.version, {"log_loss": res.artifact.metrics["1x2_log_loss"], "n_eval": 1500})
    return db, df, res


def test_full_daily_run(env):
    db, df, res = env
    assert active_version(db, "football") is not None
    start = (datetime.now(timezone.utc) + timedelta(days=1)).astimezone(timezone(timedelta(hours=1)))
    teams = sorted(set(df["home"]))
    rows = ["sport,league,start_time,home,away,market,selection,line,odds"]
    for i in range(0, 12, 2):
        h, a = teams[i], teams[i + 1]
        for sel, o in (("1", 2.30), ("X", 3.30), ("2", 3.20), ("3+", 1.95), ("0-2", 1.85)):
            rows.append(f"football,SIM League,{start.strftime('%Y-%m-%d %H:%M')},{h},{a},,{sel},,{o}")
    rows.append(f"football,Unknown League,{start.strftime('%Y-%m-%d %H:%M')},Nobody FC,Ghost United,,1,,2.0")
    p = ManualImportProvider()
    rep = p.import_text("\n".join(rows))
    assert not rep.errors
    store_offers(db, p.fetch_offers())
    summary = daily.run_daily_analysis(db, log=lambda *a: None)
    assert "error" not in summary, summary
    assert summary["events_found"] == 7
    assert summary["events_analysed"] == 6
    assert any("Nobody FC" in s["event"] for s in summary["skipped"])
    if summary["qualified_bets"] == 0:
        assert summary["message"] == "NO QUALIFIED BETS TODAY."
    preds = db.query("SELECT * FROM predictions")
    assert len(preds) >= 6 * 5
    # rerun does not duplicate predictions
    daily.run_daily_analysis(db, log=lambda *a: None)
    assert len(db.query("SELECT * FROM predictions")) == len(preds)
    perf = performance(db)
    assert perf["status"] == INSUFFICIENT


def test_settlement_flow(env):
    db, df, res = env
    eid = db.upsert_event("football", "SIM", (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
                          "A", "B", "test", "x1")
    db.execute("INSERT INTO event_mapping(event_id, dataset, league, home, away) VALUES (?,?,?,?,?)",
               (eid, "fd", "SIM", "T0", "T1"))
    # closing price: last seen 30 minutes before the start (a 24h-old price would NOT count as closing)
    db.add_odds_snapshot(eid, "test", "OU", "O", 2.5, 1.9,
                         (datetime.now(timezone.utc) - timedelta(days=1, minutes=30)).isoformat())
    db.insert("predictions", dict(event_id=eid, created_at="x", sport="football", league="SIM", event_label="A - B",
                                  start_time=(datetime.now(timezone.utc) - timedelta(days=1)).isoformat(), market="OU",
                                  selection="O", line=2.5, odds=1.95, implied_prob=0.51, fair_market_prob=0.5,
                                  model_prob=0.56, adjusted_prob=0.54, ev=0.05, confidence=80, data_quality=80,
                                  risk_score=30, value_score=50, qualified=1, model_version="t"))
    db.insert("tickets", dict(created_at="x", category="conservative", total_odds=1.95, est_prob=0.54, est_ev=0.05,
                              legs_json=json.dumps([{"event_id": eid, "market": "OU", "selection": "O", "line": 2.5}])))
    results = pd.DataFrame([{"league": "SIM", "home": "T0", "away": "T1", "hg": 2.0, "ag": 1.0,
                             "date": pd.Timestamp((datetime.now(timezone.utc) - timedelta(days=1)).date())}])
    out = settlement.settle(db, results, None, log=lambda *a: None)
    assert out == {"events": 1, "predictions": 1, "tickets": 1, "paper_bets": 0, "tips": 0}
    p = db.one("SELECT * FROM predictions WHERE event_id=?", (eid,))
    assert p["result"] == "won" and p["closing_odds"] == 1.9
    assert db.one("SELECT result FROM tickets")["result"] == "won"


@pytest.mark.parametrize("m,s,l,hg,ag,exp", [
    ("1X2", "1", None, 2, 1, True), ("1X2", "X", None, 1, 1, True), ("DC", "X2", None, 0, 0, True),
    ("OU", "U", 2.5, 2, 1, False), ("BTTS", "N", None, 0, 3, True), ("ML", "2", None, 0, 1, True),
    ("SPREAD", "1", -5.5, 100, 96, False), ("TOTAL", "O", 200.0, 100, 100, None)])
def test_outcomes(m, s, l, hg, ag, exp):
    assert settlement.outcome_won(m, s, l, hg, ag) is exp


# ---------------------------------------------------------------- audit phase 5: repeated runs (SIMULATED data)
def _rerun_offer(df):
    start = (datetime.now(timezone.utc) + timedelta(days=1)).astimezone(timezone(timedelta(hours=1)))
    teams = sorted(set(df["home"]))
    rows = ["sport,league,start_time,home,away,market,selection,line,odds"]
    for i in range(0, 16, 2):
        for sel, o in (("1", 2.60), ("X", 3.40), ("2", 2.90), ("3+", 2.05), ("0-2", 1.80)):
            rows.append(f"football,SIM League,{start.strftime('%Y-%m-%d %H:%M')},{teams[i]},{teams[i + 1]},,{sel},,{o}")
    p = ManualImportProvider()
    assert not p.import_text("\n".join(rows)).errors
    return p.fetch_offers()


def test_rerun_supersedes_the_earlier_proposals_and_keeps_one_live_set(env):
    db, df, _ = env
    store_offers(db, _rerun_offer(df))
    first = daily.run_daily_analysis(db, log=lambda *a: None)
    # a SIMULATED proposal of the first run on two of the offered matches (whether the model qualifies anything
    # on simulated data is not the point here)
    evs = db.query("SELECT id, start_time FROM events ORDER BY id LIMIT 2")
    run1 = db.one("SELECT MAX(id) id FROM analysis_runs")["id"]
    db.insert("tickets", dict(run_id=run1, created_at="sim", category="balanced", total_odds=6.0, est_prob=0.2,
                              est_ev=0.05, legs_json=json.dumps([{"event_id": e["id"], "market": "1X2", "selection": "1",
                                                                  "line": None, "start_time": e["start_time"]}
                                                                 for e in evs])))
    second = daily.run_daily_analysis(db, log=lambda *a: None)
    assert second["events_analysed"] >= 8
    assert "error" not in first and "error" not in second
    runs = [r["id"] for r in db.query("SELECT id FROM analysis_runs ORDER BY id")]
    by_run = {rid: db.query("SELECT status FROM tickets WHERE run_id=?", (rid,)) for rid in runs}
    # the first run's proposals (if it made any) were all replaced: every leg was re-evaluated by run 2
    assert by_run[runs[0]] and all(t["status"] == "superseded" for t in by_run[runs[0]])
    assert all(t["status"] == "proposed" for t in by_run[runs[-1]])
    live = db.one("SELECT COUNT(*) n FROM tickets WHERE status IN ('proposed','accepted_by_user')")["n"]
    assert live == len(by_run[runs[-1]])
    step = db.one("SELECT output_json FROM agent_steps WHERE agent='ticket_optimizer' ORDER BY id DESC LIMIT 1")
    assert step is not None
    from app.learning.reports import performance
    assert performance(db)["tickets"] == []        # nothing settled yet, and superseded ones never will be
    # predictions are not duplicated by the rerun either (one row per event/market/selection/line)
    dup = db.one("SELECT COUNT(*) n FROM (SELECT event_id, market, selection, IFNULL(line,-999) l, COUNT(*) c "
                 "FROM predictions GROUP BY 1,2,3,4 HAVING c > 1)")["n"]
    assert dup == 0
    # and paper bets stay one per event
    assert db.one("SELECT COUNT(*) n FROM paper_bets")["n"] == db.one("SELECT COUNT(DISTINCT event_id) n FROM paper_bets")["n"]
    print(json.dumps({"tickets_run1": len(by_run[runs[0]]), "tickets_run2": len(by_run[runs[-1]]),
                      "qualified": [first.get("qualified_bets"), second.get("qualified_bets")]}))
