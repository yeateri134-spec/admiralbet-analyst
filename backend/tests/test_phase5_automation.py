"""Audit phase 5: automation (persistent jobs, retry with backoff, timeouts, cancellation, restart recovery,
idempotency, the scheduler's gate, the daily external-call cap, notifications, daily reports, ticket superseding
and settling once).

All data here is SIMULATED (marked as such): it proves the mechanics, never that a provider or a model works.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import notifications
from app.agents.pipeline import supersede_open_proposals
from app.core import api_usage, migrations
from app.data_collection.http import SourceBlocked, SourceError
from app.db import Database, set_db, utcnow
from app.learning import daily_report, settlement
from app.pipeline import automation, tasks
from app.pipeline.jobs import JobRunner, Policy, RetryableError

EMPTY = {"football": pd.DataFrame(), "tennis": pd.DataFrame(), "basketball": pd.DataFrame()}


@pytest.fixture
def db(tmp_path, monkeypatch):
    from app.config import CONFIG
    from app.pipeline import context
    monkeypatch.setattr(type(CONFIG), "data_dir", property(lambda self: tmp_path), raising=False)
    monkeypatch.setattr(context, "load_datasets", lambda force=False: EMPTY)
    d = Database(tmp_path / "p5.sqlite3")
    set_db(d)
    yield d
    automation.wait_all(10)


def iso(dt: datetime) -> str:
    return dt.isoformat()


def now() -> datetime:
    return datetime.now(timezone.utc)


def quiet(*_a, **_k):
    return None


# ------------------------------------------------------------------------------------------- schema
def test_migration_adds_jobs_usage_reports_and_notification_columns(db):
    assert migrations.LATEST >= 9 and 9 in {v for v, _ in migrations.MIGRATIONS}
    tables = {r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"jobs", "api_usage", "daily_reports"} <= tables
    idx = {r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"ux_jobs_one_active_per_kind", "ux_jobs_idempotency", "ux_alerts_dedup"} <= idx
    cols = {r["name"] for r in db.query("PRAGMA table_info(alerts)")}
    assert {"title", "dedup_key", "delivered_at", "link"} <= cols


# ------------------------------------------------------------------------------------------- jobs
def test_job_is_persisted_with_log_and_result(db):
    r = JobRunner()

    def fn(log):
        log("working")
        return {"n": 1}
    j = r.start("unit", fn, trigger="manual")
    done = r.wait(j["id"], 10)
    assert done["status"] == "done" and done["result"] == {"n": 1} and done["attempt"] == 1
    assert any("working" in line for line in done["log"])
    row = db.one("SELECT * FROM jobs WHERE id=?", (j["id"],))
    assert row["finished_at"] and row["trigger"] == "manual"


def test_skipped_and_error_results_get_their_own_status(db):
    r = JobRunner()
    a = r.wait(r.start("unit-a", lambda log: {"skipped": "nothing to do"})["id"], 10)
    b = r.wait(r.start("unit-b", lambda log: {"error": "no data"})["id"], 10)
    assert a["status"] == "skipped" and b["status"] == "failed" and b["error"] == "no data"
    # an analysis summary lists the events it skipped: that is a finished run, not a skipped job (QA regression)
    c = r.wait(r.start("unit-c", lambda log: {"skipped": [{"event": "x"}], "qualified_bets": 0})["id"], 10)
    assert c["status"] == "done"


def test_one_active_job_per_kind_is_enforced_by_the_database(db):
    r = JobRunner()
    gate = threading.Event()
    j1 = r.start("exclusive", lambda log: gate.wait(10) and {"ok": True})
    j2 = r.start("exclusive", lambda log: {"second": True})
    assert j2["id"] == j1["id"] and "already active" in j2["deduplicated"]
    with pytest.raises(sqlite3.IntegrityError):        # the index itself, not only the code path
        db.insert("jobs", dict(id="x1", kind="exclusive", trigger="t", status="running", attempt=1, max_attempts=1,
                               created_at=utcnow()))
    gate.set()
    assert r.wait(j1["id"], 10)["status"] == "done"
    assert db.one("SELECT COUNT(*) n FROM jobs WHERE kind='exclusive'")["n"] == 1


def test_same_idempotency_key_runs_once(db):
    r = JobRunner()
    calls = []
    j = r.start("slot", lambda log: calls.append(1) or {"ok": True}, key="slot:1")
    r.wait(j["id"], 10)
    again = r.start("slot", lambda log: calls.append(1) or {"ok": True}, key="slot:1")
    assert again["id"] == j["id"] and "already ran" in again["deduplicated"]
    assert calls == [1]


def test_a_failed_key_can_be_tried_again_and_keeps_its_record(db):
    r = JobRunner()

    def boom(log):
        raise ValueError("bad input")
    j1 = r.wait(r.start("daily", boom, key="day:1")["id"], 10)
    assert j1["status"] == "failed" and "ValueError" in j1["error"]
    j2 = r.wait(r.start("daily", lambda log: {"ok": True}, key="day:1")["id"], 10)
    assert j2["id"] != j1["id"] and j2["status"] == "done"
    assert db.one("SELECT idempotency_key k FROM jobs WHERE id=?", (j1["id"],))["k"] == f"day:1#{j1['id']}"
    # and now that it succeeded, the key is taken for good
    assert "already ran" in r.start("daily", lambda log: {"ok": True}, key="day:1")["deduplicated"]


def test_retryable_error_is_retried_with_backoff_then_succeeds(db):
    r = JobRunner()
    calls = []

    def flaky(log):
        calls.append(log.attempt)
        if len(calls) < 3:
            raise RetryableError("source temporarily unavailable")
        return {"ok": True}
    j = r.start("flaky", flaky, policy=Policy(max_attempts=3, backoff_s=0.05, timeout_s=10))
    done = r.wait(j["id"], 10)
    assert done["status"] == "done" and done["attempt"] == 3 and calls == [1, 2, 3]
    assert sum("retry in" in line for line in done["log"]) == 2


def test_backoff_doubles_each_attempt(db):
    r = JobRunner()

    def fail(log):
        raise SourceError("timeout")
    j = r.start("backoff", fail, policy=Policy(max_attempts=3, backoff_s=10, timeout_s=10))
    for _ in range(100):
        row = db.one("SELECT status, next_retry_at FROM jobs WHERE id=?", (j["id"],))
        if row["status"] == "retry_wait":
            break
        time.sleep(0.02)
    assert row["status"] == "retry_wait"
    delay = (datetime.fromisoformat(row["next_retry_at"]) - now()).total_seconds()
    assert 8 < delay <= 10.5
    r.cancel(j["id"])
    assert r.get(j["id"])["status"] == "cancelled"


@pytest.mark.parametrize("exc", [ValueError("logic error"), SourceBlocked("HTTP 403 refused")])
def test_non_retryable_errors_fail_at_once(db, exc):
    r = JobRunner()
    calls = []

    def fn(log):
        calls.append(1)
        raise exc
    done = r.wait(r.start("nonretry", fn, policy=Policy(3, 0.05, 10))["id"], 10)
    assert done["status"] == "failed" and done["attempt"] == 1 and calls == [1]


def test_max_attempts_are_respected(db):
    r = JobRunner()
    calls = []

    def fn(log):
        calls.append(1)
        raise RetryableError("still down")
    done = r.wait(r.start("capped", fn, policy=Policy(2, 0.05, 10))["id"], 10)
    assert done["status"] == "failed" and done["attempt"] == 2 and len(calls) == 2


def test_timeout_closes_the_job_and_discards_a_late_result(db):
    r = JobRunner()
    finished = threading.Event()

    def slow(log):                                  # never logs, so it cannot be interrupted
        time.sleep(0.8)
        finished.set()
        return {"late": True}
    j = r.start("slow", slow, policy=Policy(1, 0, 0.2))
    t = r.wait(j["id"], 5)
    assert t["status"] == "timeout" and "time limit" in t["error"]
    assert finished.wait(5)
    time.sleep(0.2)
    assert r.get(j["id"])["status"] == "timeout" and r.get(j["id"])["result"] == {"error": t["error"]}


def test_timeout_stops_a_cooperative_job(db):
    r = JobRunner()
    ticks = []

    def loop(log):
        for i in range(200):
            ticks.append(i)
            log(f"tick {i}")
            time.sleep(0.02)
        return {"done": True}
    t = r.wait(r.start("coop", loop, policy=Policy(1, 0, 0.2))["id"], 5)
    assert t["status"] == "timeout"
    time.sleep(0.2)
    assert len(ticks) < 50                          # it stopped at its next log line


def test_cancel_a_running_job(db):
    r = JobRunner()

    def loop(log):
        for i in range(500):
            log(f"tick {i}")
            time.sleep(0.01)
        return {"done": True}
    j = r.start("cancel-me", loop)
    time.sleep(0.1)
    r.cancel(j["id"])
    c = r.wait(j["id"], 10)
    assert c["status"] == "cancelled" and c["cancel_requested"] is True


def test_cancel_uses_the_kinds_own_stop_mechanism(db):
    """Like an analysis run: the job does not raise on cancel, the kind's cancel hook asks it to stop."""
    r = JobRunner()
    stop = threading.Event()
    r.set_cancel_hook("hooked", stop.set)

    def run(log):
        while not stop.wait(0.01):
            log("still running")
        return {"stopped_cleanly": True}
    j = r.start("hooked", run, policy=Policy(1, 0, 30, raise_on_cancel=False))
    time.sleep(0.05)
    r.cancel(j["id"])
    assert r.wait(j["id"], 10)["status"] == "cancelled" and stop.is_set()


def test_a_retry_does_not_run_after_cancel_or_the_kill_switch(db):
    r = JobRunner()
    calls = []

    def fn(log):
        calls.append(1)
        raise RetryableError("down")
    # audit phase 7: the backoff was 0.2 s, shorter than thread start-up jitter on a loaded machine (a full run
    # once saw one job retry before the other reached retry_wait). 1.5 s leaves the test about timing-free.
    a = r.start("retry-cancel", fn, policy=Policy(3, 1.5, 10))
    b = r.start("retry-stop", fn, policy=Policy(3, 1.5, 10))
    for _ in range(300):
        if {r.get(a["id"])["status"], r.get(b["id"])["status"]} == {"retry_wait"}:
            break
        time.sleep(0.01)
    assert {r.get(a["id"])["status"], r.get(b["id"])["status"]} == {"retry_wait"} and len(calls) == 2
    r.cancel(a["id"])
    db.set_settings({"risk.system_stopped": True})
    time.sleep(2.0)                                 # past both retry times
    assert r.get(a["id"])["status"] == "cancelled"
    assert r.get(b["id"])["status"] == "cancelled" and "kill switch" in r.get(b["id"])["error"]
    assert len(calls) == 2                          # one attempt each, no retry ran


def test_a_kill_switch_written_while_a_retry_starts_still_stops_it(db, monkeypatch):
    """Audit phase 7: the stop can be committed between the retry's kill-switch check and its move to 'running'
    (the move waits on the write lock of the stop itself). Simulated deterministically: the check reads a running
    system and the stop is written right after it. No attempt may start."""
    r = JobRunner()
    calls = []

    def fn(log):
        calls.append(1)
        raise RetryableError("down")
    pol = Policy(3, 30, 10)                       # the real timer never fires during the test
    j = r.start("retry-race", fn, policy=pol)
    for _ in range(300):
        if r.get(j["id"])["status"] == "retry_wait":
            break
        time.sleep(0.01)
    assert r.get(j["id"])["status"] == "retry_wait" and len(calls) == 1
    real = db.get_settings
    seen = []

    def racing_get_settings():
        st = real()
        seen.append(bool(st.get("risk.system_stopped")))
        if len(seen) == 1:
            db.set_settings({"risk.system_stopped": True})    # committed just after the check read it
        return st
    monkeypatch.setattr(db, "get_settings", racing_get_settings)
    r._retry(j["id"], fn, pol, 10)
    time.sleep(0.3)
    row = r.get(j["id"])
    assert seen[0] is False and row["status"] == "cancelled" and "kill switch" in row["error"]
    assert len(calls) == 1                          # the retry never ran


def test_cancel_all_for_the_kill_switch(db):
    r = JobRunner()
    gate = threading.Event()

    def loop(log):
        while not gate.is_set():
            log("waiting")
            time.sleep(0.01)
        return {}
    ids = [r.start(f"k{i}", loop)["id"] for i in range(3)]
    assert r.cancel_all("system stopped (kill switch)") == 3
    assert {r.wait(i, 10)["status"] for i in ids} == {"cancelled"}
    gate.set()


# ------------------------------------------------------------------------------------------- restart
def _orphan(db, jid, kind, key=None, attempt=1, max_attempts=3):
    """A job row left 'running' by a process that ended (simulated crash)."""
    db.insert("jobs", dict(id=jid, kind=kind, trigger="scheduled", status="running", attempt=attempt,
                           max_attempts=max_attempts, idempotency_key=key, created_at=utcnow(),
                           started_at=utcnow(), heartbeat_at=utcnow(), timeout_s=60, log="12:00:00 started"))


def test_restart_marks_running_jobs_interrupted_and_resumes_only_resumable_kinds(db):
    _orphan(db, "s1", "settlement", key="settlement:1x21600")
    _orphan(db, "a1", "analysis", key="analysis:1x3600", max_attempts=1)
    _orphan(db, "s2", "daily_report", key="daily_report:2026-12-21", attempt=3, max_attempts=3)
    r = JobRunner()
    calls = []
    r.register("settlement", lambda row: (lambda log: calls.append(row["id"]) or {"settled": 0}))
    r.register("daily_report", lambda row: (lambda log: calls.append(row["id"]) or {"day": "x"}))
    rec = r.recover()
    assert rec["interrupted"] == 3 and rec["resumed"] == ["s1"]
    s1 = r.wait("s1", 10)
    assert s1["status"] == "done" and s1["attempt"] == 2 and s1["trigger"] == "resume"
    assert any("resumed after the app restarted" in line for line in s1["log"])
    assert r.get("a1")["status"] == "interrupted"            # an analysis run is not resumed
    assert r.get("s2")["status"] == "interrupted"            # no attempts left
    assert calls == ["s1"]
    # the resumed job keeps its slot key: the same slot cannot start a second job
    again = r.start("settlement", lambda log: {"x": 1}, key="settlement:1x21600")
    assert again["id"] == "s1" and again["deduplicated"]


def test_restart_rearms_a_waiting_retry(db):
    db.insert("jobs", dict(id="w1", kind="settlement", trigger="scheduled", status="retry_wait", attempt=1,
                           max_attempts=3, created_at=utcnow(), next_retry_at=iso(now() - timedelta(seconds=5)),
                           timeout_s=60, log=""))
    r = JobRunner()
    r.register("settlement", lambda row: (lambda log: {"settled": 0}))
    assert r.recover()["retries_rearmed"] == 1
    w = r.wait("w1", 10)
    assert w["status"] == "done" and w["attempt"] == 2


def _finished_event(db, ext="x1", hours_ago=26):
    """A SIMULATED finished match with a qualified prediction and a one-leg ticket."""
    start = iso(now() - timedelta(hours=hours_ago))
    eid = db.upsert_event("football", "SIM", start, "A", "B", "test", ext)
    db.execute("INSERT INTO event_mapping(event_id, dataset, league, home, away) VALUES (?,?,?,?,?)",
               (eid, "fd", "SIM", "T0", "T1"))
    db.insert("predictions", dict(event_id=eid, created_at="x", sport="football", league="SIM", event_label="A - B",
                                  start_time=start, market="OU", selection="O", line=2.5, odds=1.95, implied_prob=0.51,
                                  fair_market_prob=0.5, model_prob=0.56, adjusted_prob=0.54, ev=0.05, confidence=80,
                                  data_quality=80, risk_score=30, value_score=50, qualified=1, model_version="t"))
    tid = db.insert("tickets", dict(created_at="x", category="conservative", total_odds=1.95, est_prob=0.54,
                                    est_ev=0.05, legs_json=json.dumps([{"event_id": eid, "market": "OU",
                                                                        "selection": "O", "line": 2.5}])))
    results = pd.DataFrame([{"league": "SIM", "home": "T0", "away": "T1", "hg": 2.0, "ag": 1.0,
                             "date": pd.Timestamp((now() - timedelta(hours=hours_ago)).date())}])
    return eid, tid, results


def test_settling_twice_or_concurrently_settles_once(db):
    eid, tid, results = _finished_event(db)
    outs = []
    th = [threading.Thread(target=lambda: outs.append(settlement.settle(db, results, None, log=quiet)))
          for _ in range(2)]
    [t.start() for t in th]
    [t.join(30) for t in th]
    assert sum(o["events"] for o in outs) == 1
    assert sum(o["predictions"] for o in outs) == 1 and sum(o["tickets"] for o in outs) == 1
    assert settlement.settle(db, results, None, log=quiet) == {"events": 0, "predictions": 0, "tickets": 0,
                                                               "paper_bets": 0}
    assert db.one("SELECT result FROM tickets WHERE id=?", (tid,))["result"] == "won"


def test_interrupted_settlement_resumes_without_settling_twice(db, monkeypatch):
    eid, tid, results = _finished_event(db)
    first = settlement.settle(db, results, None, log=quiet)    # the crashed run had already settled this event
    assert first["predictions"] == 1
    from app.pipeline import context
    monkeypatch.setattr(context, "load_datasets", lambda force=False: {**EMPTY, "football": results})
    from app.data_collection.sports_data import football_data_uk
    monkeypatch.setattr(football_data_uk.FootballDataUK, "download",
                        lambda self, *a, **k: pytest.fail("no download: nothing is due any more"))
    _orphan(db, "st1", "settlement", key="settlement:7x21600")
    r = JobRunner()
    r.register("settlement", lambda row: automation.job_fn("settlement", "resume"))
    assert r.recover()["resumed"] == ["st1"]
    out = r.wait("st1", 20)
    assert out["status"] == "skipped"                               # nothing left to settle
    assert db.one("SELECT COUNT(*) n FROM predictions WHERE result IS NOT NULL")["n"] == 1


# ------------------------------------------------------------------------------------------- settlement job
def test_settlement_job_skips_and_makes_no_call_when_nothing_is_due(db, monkeypatch):
    from app.data_collection.sports_data import football_data_uk
    monkeypatch.setattr(football_data_uk.FootballDataUK, "download",
                        lambda self, *a, **k: pytest.fail("must not download"))
    out = tasks.settlement_fn(quiet)
    assert "skipped" in out and api_usage.used(db) == 0


class _Log:
    def __init__(self, last):
        self.is_last_attempt, self.trigger, self.lines = last, "scheduled", []

    def __call__(self, m):
        self.lines.append(m)


def test_settlement_job_asks_for_a_retry_on_a_source_error_but_not_on_the_last_attempt(db, monkeypatch):
    _finished_event(db)
    from app.data_collection.sports_data import football_data_uk

    def down(self, *a, **k):
        raise SourceError("connection reset")
    monkeypatch.setattr(football_data_uk.FootballDataUK, "download", down)
    with pytest.raises(RetryableError):
        tasks.settlement_fn(_Log(last=False))
    log = _Log(last=True)
    out = tasks.settlement_fn(log)                                # settles with the files already on disk
    assert out["downloaded_files"] == 0 and any("failed again" in m for m in log.lines)


def test_settlement_job_does_not_retry_a_refused_source(db, monkeypatch):
    _finished_event(db)
    from app.data_collection.sports_data import football_data_uk

    def refused(self, *a, **k):
        raise SourceBlocked("HTTP 403")
    monkeypatch.setattr(football_data_uk.FootballDataUK, "download", refused)
    log = _Log(last=False)
    tasks.settlement_fn(log)
    assert any("refused" in m for m in log.lines)


# ------------------------------------------------------------------------------------------- scheduler gate
def test_gate_order_kill_switch_pause_cap_then_work(db):
    s = db.get_settings()
    assert automation.gate("analysis", db, s) == (False, "no upcoming event with AdmiralBet prices: import the "
                                                         "offer first")
    db.set_settings({"providers.the_odds_api.enabled": True, "agents.max_api_calls_per_run": 10,
                     "automation.max_api_calls_per_day": 5})
    ok, why = automation.gate("analysis", db, db.get_settings())
    assert not ok and "cap" in why
    db.set_settings({"automation.paused": True})
    assert automation.gate("analysis", db, db.get_settings()) == (False, "automation paused")
    db.set_settings({"risk.system_stopped": True})
    assert automation.gate("analysis", db, db.get_settings()) == (False, "system stopped (kill switch)")
    # a manual run passes everything but the kill switch
    assert automation.gate("odds_watch", db, db.get_settings(), scheduled=False)[0] is False
    db.set_settings({"risk.system_stopped": False})
    assert automation.gate("odds_watch", db, db.get_settings(), scheduled=False) == (True, "started by the user")


def test_paused_tick_starts_no_job(db):
    db.set_settings({"automation.paused": True})
    a = automation.Automation(start=False)
    rec = a.tick("odds_watch")
    assert rec["decision"] == "not started" and rec["reason"] == "automation paused"
    assert db.one("SELECT COUNT(*) n FROM jobs")["n"] == 0


def test_a_time_slot_runs_once(db):
    a = automation.Automation(start=False)
    first = a.tick("odds_watch")
    assert first["decision"] == "started"
    automation.wait_all(10)
    second = a.tick("odds_watch")                                  # same 15-minute slot
    assert second["decision"] == "deduplicated" and second["job_id"] == first["job_id"]
    assert db.one("SELECT COUNT(*) n FROM jobs WHERE kind='odds_watch'")["n"] == 1
    s = db.get_settings()
    t0 = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    assert automation.slot_key("odds_watch", s, t0) == automation.slot_key("odds_watch", s, t0 + timedelta(minutes=14))
    assert automation.slot_key("odds_watch", s, t0) != automation.slot_key("odds_watch", s, t0 + timedelta(minutes=15))


def test_schedule_respects_minimum_intervals_and_off(db):
    s = dict(db.get_settings())
    s.update({"automation.refresh_minutes": 0, "automation.odds_watch_minutes": 15,
              "automation.settlement_hours": 6, "automation.health_hours": 0})
    assert automation.interval_s("analysis", s) is None and automation.schedule_text("analysis", s) == "off"
    assert automation.interval_s("odds_watch", s) == 900 and automation.schedule_text("settlement", s) == "every 6 h"
    assert not automation.enabled("provider_health", s)
    from app.config import validate_settings
    with pytest.raises(ValueError):
        validate_settings({"automation.odds_watch_minutes": 2})


# ------------------------------------------------------------------------------------------- api usage
def test_external_call_ledger_and_cap(db):
    api_usage.charge(db, "football_data_uk", 3)
    api_usage.charge(db, "football_data_uk", 2)
    api_usage.charge(db, "the_odds_api", 1)
    api_usage.charge(db, "the_odds_api", 0)
    assert api_usage.used(db) == 6 and api_usage.by_source(db) == {"football_data_uk": 5, "the_odds_api": 1}
    s = {"automation.max_api_calls_per_day": 7}
    assert api_usage.allows(db, s, 1)[0] is True
    assert api_usage.allows(db, s, 2)[0] is False
    assert api_usage.allows(db, s, 0)[0] is True                   # a job without external calls always passes
    # the ledger is per local day (Europe/Belgrade): 23:30 UTC on 31 Dec is already 1 Jan there
    assert api_usage.today(datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc)) == "2027-01-01"


def test_provider_check_makes_no_call_when_nothing_is_configured(db):
    out = tasks.provider_health_fn(_Log(last=True))
    assert out["external_calls"] == 0 and api_usage.used(db) == 0
    assert all(v["status"] == "not configured or disabled" for k, v in out["providers"].items()
               if k != "football_data_uk")


# ------------------------------------------------------------------------------------------- notifications
def test_notifications_are_deduplicated_and_shown_on_the_desktop_once(db):
    assert notifications.notify(db, "x", "warning", "T", "m", dedup_key="k1") is not None
    assert notifications.notify(db, "x", "warning", "T", "m", dedup_key="k1") is None
    notifications.notify(db, "x", "info", "for the record", "m", dedup_key="k2")
    notifications.notify(db, "x", "critical", "limit", "m", dedup_key="k3")
    lst = notifications.listing(db)
    assert lst["unread"] == 3 and lst["unread_by_level"] == {"warning": 1, "info": 1, "critical": 1}
    s = {"notifications.desktop": True, "notifications.min_level": "warning"}
    shown = notifications.take_for_desktop(db, s)
    assert [n["title"] for n in shown] == ["T", "limit"]            # info is below the level
    assert notifications.take_for_desktop(db, s) == []               # each pop-up once
    assert notifications.mark_read(db, [shown[0]["id"]]) == 1 and notifications.listing(db)["unread"] == 2
    assert notifications.mark_read(db) == 2
    with pytest.raises(ValueError):
        notifications.notify(db, "x", "urgent", "T", "m")


def test_desktop_pop_ups_are_capped_and_can_be_turned_off(db):
    for i in range(8):
        notifications.notify(db, "x", "warning", f"n{i}", "m")
    assert notifications.take_for_desktop(db, {"notifications.desktop": False}) == []
    notifications.notify(db, "x", "warning", "n8", "m")
    shown = notifications.take_for_desktop(db, {"notifications.desktop": True, "notifications.min_level": "info"},
                                           limit=5)
    assert len(shown) == 5 and shown[-1]["title"] == "More notifications" and "5 more" in shown[-1]["message"]


# ------------------------------------------------------------------------------------------- odds watch
def _upcoming_with_stale_price(db, minutes=30):
    """A SIMULATED match starting soon, with a qualified selection and a price last seen 5 hours ago."""
    start = now() + timedelta(minutes=minutes)
    eid = db.upsert_event("football", "SIM", iso(start), "C", "D", "test", "u1")
    db.add_odds_snapshot(eid, "admiralbet_manual", "1X2", "1", None, 2.10, iso(now() - timedelta(hours=5)))
    db.insert("predictions", dict(event_id=eid, created_at=utcnow(), sport="football", league="SIM",
                                  event_label="C - D", start_time=iso(start), market="1X2", selection="1", line=None,
                                  odds=2.10, implied_prob=0.47, fair_market_prob=0.46, model_prob=0.52,
                                  adjusted_prob=0.50, ev=0.05, confidence=80, data_quality=80, risk_score=30,
                                  value_score=50, qualified=1, model_version="sim"))
    return eid


def test_odds_watch_reminds_about_closing_capture_once_and_makes_no_external_call(db):
    eid = _upcoming_with_stale_price(db)
    a = tasks.odds_watch_fn(quiet)
    b = tasks.odds_watch_fn(quiet)
    assert a["closing_capture"] == 1 and b["closing_capture"] == 0
    rows = db.query("SELECT * FROM alerts WHERE kind='closing_capture'")
    assert len(rows) == 1 and rows[0]["event_id"] == eid and rows[0]["level"] == "warning"
    assert api_usage.used(db) == 0


def test_odds_watch_reports_a_value_change_once(db):
    eid = _upcoming_with_stale_price(db, minutes=600)
    db.add_odds_snapshot(eid, "admiralbet_manual", "1X2", "1", None, 1.90, iso(now()))
    a = tasks.odds_watch_fn(quiet)
    tasks.odds_watch_fn(quiet)
    assert a["value_changes"] == 1
    assert db.one("SELECT COUNT(*) n FROM alerts WHERE kind='value_gone'")["n"] == 1


# ------------------------------------------------------------------------------------------- daily report
def test_daily_report_once_per_day_append_only_and_separated(db):
    out = tasks.daily_report_fn("2026-12-21")(quiet)
    assert out["created"] is True
    assert "skipped" in tasks.daily_report_fn("2026-12-21")(quiet)
    r = daily_report.get(db, "2026-12-21")
    assert r["integrity_ok"] is True
    rep = r["report"]
    assert rep["tracked"]["label"].startswith("TRACKED") and rep["paper"]["label"].startswith("PAPER")
    assert rep["real"]["label"].startswith("REAL") and "never added together" in rep["never_mixed"]
    assert rep["paper"]["validation"] == "NOT VALIDATED"
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("UPDATE daily_reports SET report_json='{}' WHERE day='2026-12-21'")
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("DELETE FROM daily_reports WHERE day='2026-12-21'")
    md = daily_report.to_markdown(rep)
    assert "# AdmiralBet Analyst - daily report 2026-12-21" in md
    assert "TRACKED" in md and "PAPER" in md and "REAL" in md
    assert db.one("SELECT COUNT(*) n FROM alerts WHERE dedup_key='report:2026-12-21'")["n"] == 1


def test_daily_report_lists_failed_jobs_as_needing_attention(db):
    _orphan(db, "f1", "settlement")
    db.execute("UPDATE jobs SET status='failed', error='boom', finished_at=? WHERE id='f1'", (utcnow(),))
    rep = daily_report.build(db, "2026-12-21")
    assert any("failed" in a for a in rep["attention"])
    assert rep["automation"]["failures"][0]["kind"] == "settlement"


# ------------------------------------------------------------------------------------------- tickets
def _ticket(db, run_id, legs, status="proposed"):
    if run_id is not None and not db.one("SELECT 1 FROM analysis_runs WHERE id=?", (run_id,)):
        db.insert("analysis_runs", dict(id=run_id, started_at=utcnow(), status="ok"))
    return db.insert("tickets", dict(run_id=run_id, created_at=utcnow(), category="balanced",
                                     legs_json=json.dumps(legs), total_odds=3.0, est_prob=0.36, est_ev=0.08,
                                     status=status))


def test_a_newer_analysis_supersedes_older_proposals_only_when_it_re_evaluated_every_leg(db):
    t0 = now()
    soon, later = iso(t0 + timedelta(minutes=5)), iso(t0 + timedelta(hours=20))
    leg = lambda e, st=later: {"event_id": e, "market": "1X2", "selection": "1", "line": None, "start_time": st}  # noqa
    a = _ticket(db, 1, [leg(1), leg(2)])                       # both re-evaluated -> superseded
    b = _ticket(db, 1, [leg(1), leg(3)])                       # match 3 not re-evaluated -> kept
    c = _ticket(db, 1, [leg(1, soon), leg(2)])                 # a leg starts in 5 minutes -> kept
    d = _ticket(db, 1, [leg(1), leg(2)], "accepted_by_user")   # the user's decision -> kept
    e = _ticket(db, 2, [leg(1), leg(2)])                       # this run's own ticket -> kept
    assert supersede_open_proposals(db, 2, {1, 2}, now=t0) == 1
    st = {r["id"]: r["status"] for r in db.query("SELECT id, status FROM tickets")}
    assert st == {a: "superseded", b: "proposed", c: "proposed", d: "accepted_by_user", e: "proposed"}
    assert supersede_open_proposals(db, 3, set(), now=t0) == 0


def test_settlement_and_statistics_ignore_superseded_tickets(db):
    eid, tid, results = _finished_event(db)
    old = _ticket(db, 1, [{"event_id": eid, "market": "OU", "selection": "O", "line": 2.5,
                           "start_time": iso(now() - timedelta(hours=26))}])
    # superseded while it was still upcoming (simulated clock two days earlier)
    assert supersede_open_proposals(db, 2, {eid}, now=now() - timedelta(days=2)) == 2   # also the fixture's ticket
    db.execute("UPDATE tickets SET status='proposed' WHERE id=?", (tid,))               # keep one live proposal
    settlement.settle(db, results, None, log=quiet)
    assert db.one("SELECT result FROM tickets WHERE id=?", (old,))["result"] is None
    assert db.one("SELECT result FROM tickets WHERE id=?", (tid,))["result"] == "won"
    from app.learning.reports import performance
    assert sum(r["n"] for r in performance(db)["tickets"]) == 1


# ------------------------------------------------------------------------------------------- API
@pytest.fixture
def client(db):
    from app.api.main import app
    with TestClient(app) as c:
        yield c


def test_automation_endpoints(client, db):
    st = client.get("/api/automation").json()
    assert st["state"] == "active" and {t["key"] for t in st["tasks"]} == set(automation.TASKS)
    assert "never places a bet" in st["note"]
    assert client.post("/api/automation/pause").json()["state"] == "paused"
    assert db.one("SELECT COUNT(*) n FROM audit_log WHERE action='automation.pause'")["n"] == 1
    assert client.post("/api/automation/resume").json()["state"] == "active"
    j = client.post("/api/automation/run/odds_watch").json()
    assert j["kind"] == "odds_watch" and j["trigger"] == "manual"
    automation.wait_all(10)
    listed = client.get("/api/jobs", params={"kind": "odds_watch"}).json()
    assert listed[0]["id"] == j["id"] and listed[0]["status"] == "done"
    assert client.post(f"/api/jobs/{j['id']}/cancel").json()["status"] == "done"   # a finished job stays as it was
    assert client.post("/api/jobs/nope/cancel").status_code == 404
    assert client.post("/api/automation/run/nope").status_code == 404
    assert client.post("/api/system/stop").json()["system_stopped"] is True
    assert client.post("/api/automation/run/odds_watch").status_code == 409
    assert client.get("/api/automation").json()["state"] == "stopped"


def test_notification_report_and_usage_endpoints(client, db):
    notifications.notify(db, "x", "warning", "Review needed", "m", dedup_key="api1")
    n = client.get("/api/notifications").json()
    assert n["unread"] == 1 and n["items"][0]["title"] == "Review needed"
    assert [x["title"] for x in client.post("/api/notifications/desktop").json()] == ["Review needed"]
    assert client.post("/api/notifications/desktop").json() == []
    assert client.post("/api/notifications/read", json={"ids": "all"}).status_code == 400
    assert client.post("/api/notifications/read", json={}).json() == {"marked": 1}
    j = client.post("/api/automation/run/daily_report").json()
    automation.wait_all(10)
    day = api_usage.today()
    assert client.get("/api/reports/daily").json()[0]["day"] == day
    assert client.get(f"/api/reports/daily/{day}").json()["integrity_ok"] is True
    md = client.get(f"/api/reports/daily/{day}.md")
    assert md.status_code == 200 and "attachment" in md.headers["content-disposition"]
    assert client.get("/api/reports/daily/1999-01-01").status_code == 404
    again = client.post("/api/automation/run/daily_report").json()
    assert again["id"] == j["id"] and again["deduplicated"]
    u = client.get("/api/api-usage").json()
    assert u["used"] == 0 and u["day_basis"].startswith("local day")


def test_ticket_decision_only_on_open_tickets(client, db):
    t = _ticket(db, 1, [{"event_id": 1, "market": "1X2", "selection": "1", "line": None}])
    s = _ticket(db, 1, [{"event_id": 1, "market": "1X2", "selection": "1", "line": None}], "superseded")
    assert client.post(f"/api/tickets/{t}/decision", json={"decision": "accepted_by_user"}).status_code == 200
    assert client.post(f"/api/tickets/{s}/decision", json={"decision": "accepted_by_user"}).status_code == 409
    assert client.post("/api/tickets/9999/decision", json={"decision": "accepted_by_user"}).status_code == 404
