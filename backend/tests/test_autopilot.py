"""Autopilot and the price-rule study (0.5.1). All matches, prices and answers here are SIMULATED: they prove the mechanics only."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest
import test_quant_feed as qf
from fastapi.testclient import TestClient

from app.core import windows_task
from app.db import utcnow
from app.learning import consensus_strategy, paper
from app.pipeline import automation, autopilot, training
from app.providers import admiralbet_feed
from app.research import residual_data as rd
from app.research.quant import price_rule

db, svc = qf.db, qf.svc


def _step(st, key):
    return next(x for x in st["steps"] if x["key"] == key)


def _model(db):
    db.execute("INSERT INTO model_versions(sport, version, created_at, status, metrics_json, params_json) VALUES "
               "('football','sim-1',?,'active','{}','{}')", (utcnow(),))


@pytest.fixture
def fast(monkeypatch):
    """Every job is replaced by a recorder: no network, no training."""
    calls = []
    monkeypatch.setattr(autopilot, "POLL_S", 0.01)
    monkeypatch.setattr(automation, "job_fn", lambda key, trigger, day=None: lambda log: calls.append(key) or {})

    def train(db, download=True, log=print, **_):
        calls.append("model")
        _model(db)
        return {}
    monkeypatch.setattr(training, "train_football", train)
    monkeypatch.setattr(automation, "CURRENT", None)
    return calls


def test_status_says_what_only_the_user_can_do(db):
    st = autopilot.status(db)
    assert st["state"] == "NEEDS YOU" and st["needs"] == "prices" and st["can_start"] is True
    assert _step(st, "prices")["state"] == "you" and st["key_stored"] is True      # the fixture stores a simulated key
    assert "switched off" in _step(st, "prices")["detail"]
    assert _step(st, "proof")["state"] == "off" and "0 of at least 500" in _step(st, "proof")["detail"]
    assert "never places a bet" in st["never"]


def test_first_run_does_the_jobs_in_order_and_trains_only_without_a_model(db, fast):
    db.set_settings({"automation.paused": True})
    assert autopilot.status(db)["state"] == "OFF"
    assert autopilot.start(db)["state"] == "WORKING"
    automation.wait_all(15)
    assert fast == ["fixtures", "model", "analysis"]                    # no price job: there is no usable price source
    assert db.get_settings()["automation.paused"] is False
    st = autopilot.status(db)
    assert st["job"]["status"] == "done" and _step(st, "model")["state"] == "ok" and st["can_start"] is False
    fast.clear()
    autopilot.start(db)
    automation.wait_all(15)
    assert fast == ["fixtures", "data_refresh", "analysis"]
    assert db.one("SELECT COUNT(*) n FROM audit_log WHERE action='autopilot.start'")["n"] == 2


def test_prices_are_fetched_only_when_the_feed_is_due(db, fast, monkeypatch):
    _model(db)
    monkeypatch.setattr(admiralbet_feed, "due", lambda *a, **k: ("refresh", "simulated"))
    autopilot.start(db)
    automation.wait_all(15)
    assert fast == ["fixtures", "data_refresh", "admiralbet_feed", "analysis"]


def test_an_analysis_that_began_before_the_model_was_ready_is_followed_by_a_new_one(db, fast, monkeypatch):
    import threading

    from app.pipeline.jobs import RUNNER
    old = threading.Event()

    def train(db, download=True, log=print, **_):
        RUNNER.start("analysis", lambda log: fast.append("analysis without a model") or old.wait(5) and {}, trigger="scheduled")
        threading.Timer(0.3, old.set).start()
        fast.append("model")
        _model(db)
        return {}
    monkeypatch.setattr(training, "train_football", train)
    autopilot.start(db)
    automation.wait_all(15)
    assert sorted(fast[1:3]) == ["analysis without a model", "model"] and fast[3:] == ["analysis"]


def test_a_lost_connection_during_the_first_training_is_tried_again(db, fast, monkeypatch):
    from app.data_collection.http import SourceError
    from app.pipeline import jobs
    monkeypatch.setattr(jobs, "MAX_BACKOFF_S", 0.05)
    tries = []

    def train(db, download=True, log=print, **_):
        tries.append(1)
        if len(tries) < 3:
            raise SourceError("SIMULATED: connection lost")
        _model(db)
        return {}
    monkeypatch.setattr(training, "train_football", train)
    autopilot.start(db)
    automation.wait_all(15)
    st = autopilot.status(db)
    assert len(tries) == 3 and st["job"]["status"] == "done" and _step(st, "model")["state"] == "ok"


@pytest.mark.parametrize("refused", [True, False])
def test_a_failed_step_is_never_reported_as_done(db, fast, monkeypatch, refused):
    from app.data_collection.http import SourceBlocked
    tries = []

    def train(db, download=True, log=print, **_):
        tries.append(1)
        raise SourceBlocked("SIMULATED: HTTP 403") if refused else RuntimeError("SIMULATED: no data")
    monkeypatch.setattr(training, "train_football", train)
    autopilot.start(db)
    automation.wait_all(15)
    st = autopilot.status(db)
    assert len(tries) == 1                         # a refusal by the site is not repeated
    assert st["job"]["status"] == "failed" and "model:" in st["job"]["error"] and "SIMULATED" in st["job"]["error"]
    assert _step(st, "model")["state"] == "wait" and st["can_start"] is True


def test_kill_switch_is_never_cleared(db, fast):
    db.set_settings({"risk.system_stopped": True, "automation.paused": True})
    with pytest.raises(autopilot.Stopped):
        autopilot.start(db)
    s = db.get_settings()
    assert s["risk.system_stopped"] is True and s["automation.paused"] is True and fast == []
    st = autopilot.status(db)
    assert st["state"] == "STOPPED" and st["can_start"] is False


def test_kill_switch_during_the_first_run_stops_the_rest(db, fast, monkeypatch):
    def train(db, download=True, log=print, **_):
        fast.append("model")
        db.set_settings({"risk.system_stopped": True})
        return {}
    monkeypatch.setattr(training, "train_football", train)
    autopilot.start(db)
    automation.wait_all(15)
    assert fast == ["fixtures", "model"]
    r = json.loads(db.one("SELECT result_json FROM jobs WHERE kind='autopilot'")["result_json"])
    assert r["steps"]["analysis"] == "not started: kill switch"


def test_a_second_press_does_not_start_a_second_run(db, fast, monkeypatch):
    import threading
    hold = threading.Event()
    monkeypatch.setattr(autopilot, "_first_run", lambda log: hold.wait(10) and {})
    autopilot.start(db)
    try:
        assert autopilot.status(db)["can_start"] is False
        autopilot.start(db)
        assert db.one("SELECT COUNT(*) n FROM jobs WHERE kind='autopilot'")["n"] == 1
    finally:
        hold.set()
    automation.wait_all(10)


def test_start_turns_on_background_runs_only_where_windows_supports_them(db, fast, monkeypatch):
    autopilot.start(db)
    automation.wait_all(15)
    assert db.get_settings()["automation.background"] is False          # not Windows
    monkeypatch.setattr(windows_task, "supported", lambda: (True, ""))
    autopilot.start(db)
    automation.wait_all(15)
    assert db.get_settings()["automation.background"] is True


def test_no_setting_of_risk_or_thresholds_changes(db, fast):
    before = db.get_settings()
    autopilot.start(db)
    automation.wait_all(15)
    after = db.get_settings()
    assert {k for k in after if after[k] != before[k]} <= {"automation.paused", "automation.background"}


def test_autopilot_endpoints(db, fast):
    from app.api.main import app
    with TestClient(app) as c:
        assert c.get("/api/autopilot").json()["needs"] == "prices"
        assert c.post("/api/autopilot/start").status_code == 200
        automation.wait_all(15)
        c.post("/api/system/stop")
        assert c.post("/api/autopilot/start").status_code == 409


# ------------------------------------------------------------------------------------------------ paper rule, version 2
def test_paper_rules_ignore_odds_above_the_limit(db):
    long = {"bet365": (1.30, 5.5, 11.0), "bwin": (1.30, 5.5, 11.0), "pinnacle": (1.30, 5.5, 11.0)}
    eid = qf._market_event(db, long)
    qf._admiral(db, eid, (1.28, 5.4, 13.5))                             # only the 13.50 is above the fair price
    r = consensus_strategy.evaluate(db, qf._ev(db), qf.NOW)
    assert r["bet"] is None and r["best"]["odds"] <= consensus_strategy.MAX_ODDS
    unlimited = {**consensus_strategy.RULE, "max_odds": 1000.0}
    assert consensus_strategy.evaluate(db, qf._ev(db), qf.NOW, rule=unlimited)["bet"]["odds_taken"] == 13.5
    assert consensus_strategy.CLOSE_RULE["max_odds"] == consensus_strategy.RULE["max_odds"] == 5.0
    assert paper.strategy_validated(db) is False


# ------------------------------------------------------------------------------------------------ H10
def test_reference_excludes_the_checked_bookmaker_and_needs_three_others():
    f = {b: np.array([[0.5, 0.3, 0.2]]) for b in ("a", "b", "c", "pinnacle")}
    f["a"] = np.array([[0.9, 0.05, 0.05]])
    r = price_rule.references(f, "a")
    assert np.allclose(r["A"], [[0.5, 0.3, 0.2]]) and np.allclose(r["C"], r["A"])
    f["b"] = np.full((1, 3), np.nan)
    assert np.isnan(price_rule.references(f, "a")["A"]).all()


def test_picks_one_bet_per_match_within_the_limits():
    R = np.array([[0.5, 0.3, 0.2]] * 4)
    O = np.array([[2.10, 3.0, 4.0], [2.00, 3.0, 4.0], [2.40, 3.0, 4.0], [2.08, 3.0, 5.4]])
    i, k = price_rule.picks(O, R, 0.02)
    assert i.tolist() == [0, 3] and k.tolist() == [0, 2]                # row 2: 20% above fair is treated as an error
    i, k = price_rule.picks(O, R, 0.02, max_odds=5.0)
    assert i.tolist() == [0, 3] and k.tolist() == [0, 0]


def test_price_rule_finds_a_planted_edge_and_reports_none_without_it():
    rng, n = np.random.default_rng(1), 6000
    p = np.array([0.5, 0.28, 0.22])
    y = rng.choice(3, n, p=p)
    d = pd.DataFrame({"hg": 1.0, "y": y, "league": "SIM", "date": pd.date_range("2012-08-01", periods=n, freq="8h")})
    d["season"] = np.where(np.arange(n) < n // 2, "1415", "2223")
    for b in [*rd.BOOKS, *rd.SHARP, *rd.AGG]:
        for j, s in enumerate(price_rule.SEL):
            d[f"o_{b}_{s}"] = d[f"c_{b}_{s}"] = 0.95 / p[j]
    assert all(len(q) == 0 for q in price_rule.collect(d, 0.02).values())
    d["o_b365_1"] = 1.12 / p[0]                                          # SIMULATED bookmaker that pays too much
    q = price_rule.collect(d, 0.02)["C"]
    assert set(q["book"]) == {"b365"} and len(q) == n
    assert np.where(q["won"], q["odds"] - 1, -1).mean() == pytest.approx(0.12, abs=0.04)


# ------------------------------------------------------------------------------------------------ packaged build
def test_self_test_notices_a_missing_data_file(db, monkeypatch, tmp_path):
    from app.api.main import system_selftest
    from app.probability_engine.football import closing_model
    r = system_selftest()
    assert r["ok"], r
    assert {"data_files", "first_page"} <= {c["check"] for c in r["checks"]}
    monkeypatch.setattr(closing_model, "FILE", tmp_path / "missing.json")
    closing_model.load.cache_clear()
    try:
        r = system_selftest()
        assert r["ok"] is False and "closing price model" in next(c for c in r["checks"] if c["check"] == "data_files")["detail"]
    finally:
        monkeypatch.undo()
        closing_model.load.cache_clear()


def test_the_build_takes_every_data_file_of_the_package():
    """aba-backend.spec bundles these patterns. Another kind of data file must be added there first."""
    from pathlib import Path

    import app
    root = Path(app.__file__).resolve().parent
    files = [p for p in root.rglob("*") if p.is_file() and p.suffix not in (".py", ".pyc") and p.name != ".gitkeep"]
    assert {"catalogue.json", "closing_model.json", "football_quant.json"} <= {p.name for p in files}
    kinds = ("*.json", "locked/*/*.npz", "locked/*/*.json.gz")
    assert set(files) == {p for k in kinds for p in root.rglob(k)}
    assert f"for x in {kinds!r}".replace("'", '"') in (root.parent / "aba-backend.spec").read_text(encoding="utf-8")
