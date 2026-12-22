"""Background runs while the app is closed (phase 10): one owner per data folder, no double work, pause and stop respected,
the Task Scheduler entry, and the notifications a user must get. Providers are SIMULATED; nothing here uses the network."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.config import DEFAULT_SETTINGS, validate_settings
from app.core import instance_lock as lock
from app.core import windows_task as wt
from app.db import Database, get_db, set_db, utcnow
from app.pipeline import automation as au
from app.pipeline import cycle, jobs, tasks

BACKEND = Path(__file__).resolve().parents[1]
ONLY = ("settlement", "odds_watch", "daily_report")


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "analyst.sqlite3")
    set_db(d)
    d.set_settings({"automation.report_hour": 0})
    yield d
    lock._held.clear()


@pytest.fixture
def fake_jobs(monkeypatch):
    """Every task counts its runs instead of working."""
    ran: list[str] = []

    def job_fn(key, trigger, day=None):
        def fn(log):
            ran.append(f"{key}/{trigger}")
            return {"ok": True}
        return fn
    monkeypatch.setattr(au, "job_fn", job_fn)
    monkeypatch.setattr(au, "has_work", lambda key, db, s: (True, "test"))
    return ran


def _child(tmp_path, code: str, **env) -> subprocess.Popen:
    e = {**os.environ, "ABA_DATA_DIR": str(tmp_path), "ABA_DB_PATH": str(tmp_path / "analyst.sqlite3"), "PYTHONPATH": str(BACKEND), **env}
    return subprocess.Popen([sys.executable, "-c", code], env=e, cwd=BACKEND, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)


# ------------------------------------------------------------------ one owner
def test_a_background_run_does_nothing_while_the_app_is_open(db, tmp_path):
    p = _child(tmp_path, "from app.core import instance_lock as l; import sys\nprint(l.acquire('app'), flush=True); sys.stdin.read()")
    try:
        assert p.stdout.readline().strip() == "True"
        out = cycle.run()
        assert "app is open" in out["result"] and out["tasks"] == []
        assert db.one("SELECT COUNT(*) n FROM jobs")["n"] == 0
    finally:
        p.kill()
        p.wait()
    for _ in range(50):                                   # the lock ends with the killed process, nothing to clean up
        if lock.acquire("background"):
            break
        time.sleep(0.1)
    assert lock.owner()["role"] == "background"


def test_the_app_takes_the_folder_from_a_running_background_run(tmp_path, db):
    code = ("import time\nfrom app.pipeline import cycle, automation as au\n"
            "def job_fn(key, trigger, day=None):\n"
            "    def fn(log):\n"
            "        print('working', flush=True)\n"
            "        while True:\n"
            "            time.sleep(0.1); log('step')\n"
            "    return fn\n"
            "au.job_fn = job_fn\nau.has_work = lambda *a: (True, 't')\n"
            "print(cycle.run(order=('odds_watch', 'settlement'))['result'], flush=True)")
    p = _child(tmp_path, code)
    assert p.stdout.readline().strip() == "working"
    t0 = time.monotonic()
    assert lock.take_over(30) == "background"
    assert time.monotonic() - t0 < 15
    assert p.wait(20) == 0
    assert "the app was opened" in p.stdout.read()
    assert not lock.stop_requested()
    r = db.query("SELECT kind, status, trigger, error FROM jobs")
    assert [tuple(x.values()) for x in r] == [("odds_watch", "cancelled", "background", "the app was opened")]
    again = jobs.RUNNER.start("odds_watch", lambda log: {"ok": True}, key=au.slot_key("odds_watch", db.get_settings()))
    assert "deduplicated" not in again                    # the cancelled slot is not lost: the app runs it
    assert jobs.RUNNER.wait(again["id"], 10)["status"] == "done"


def test_a_background_run_that_hangs_cannot_keep_the_app_closed(tmp_path, db, monkeypatch):
    p = _child(tmp_path, "from app.core import instance_lock as l; import sys\nprint(l.acquire('background'), flush=True); sys.stdin.read()")
    try:
        assert p.stdout.readline().strip() == "True"
        monkeypatch.setattr(lock, "GRACE_S", 1.0)
        assert lock.take_over(20) == "background"
        assert p.wait(10) != 0
        assert lock.owner()["role"] == "app"
    finally:
        p.kill()
        p.wait()


def test_a_second_app_on_the_same_folder_is_refused(tmp_path, db):
    p = _child(tmp_path, "from app.core import instance_lock as l; import sys\nprint(l.acquire('app'), flush=True); sys.stdin.read()")
    try:
        p.stdout.readline()
        with pytest.raises(lock.DataFolderBusy, match="Another copy"):
            lock.take_over(1.0)
        assert p.poll() is None                           # an open app is never ended by another one
    finally:
        p.kill()
        p.wait()


# ------------------------------------------------------------------ what a run does
def test_each_time_slot_runs_once_also_across_background_runs(db, fake_jobs):
    out = cycle.run(order=ONLY)
    assert out["result"] == "finished" and [t["status"] for t in out["tasks"]] == ["done"] * 3
    assert fake_jobs == [f"{k}/scheduled" for k in ONLY]
    again = cycle.run(order=ONLY)
    assert len(fake_jobs) == 3 and all("already ran" in t["note"] for t in again["tasks"])
    assert {r["trigger"] for r in db.query("SELECT trigger FROM jobs")} == {"background"}
    h = cycle.history()
    assert len(h) == 2 and h[0]["result"] == "finished" and h[0]["finished"]


@pytest.mark.parametrize("key,text", [("automation.paused", "paused"), ("risk.system_stopped", "kill switch")])
def test_pause_and_kill_switch_stop_background_runs(db, fake_jobs, key, text):
    db.set_settings({key: True})
    out = cycle.run(order=ONLY)
    assert text in out["result"] and fake_jobs == [] and db.one("SELECT COUNT(*) n FROM jobs")["n"] == 0


def test_a_task_that_is_off_or_too_early_does_not_run(db, fake_jobs, monkeypatch):
    db.set_settings({"automation.settlement_hours": 0, "automation.report_hour": 23})
    monkeypatch.setattr(au, "_local_hour", lambda now: 9)
    out = cycle.run(order=ONLY)
    assert {t["task"]: t.get("note") for t in out["tasks"]} == {"settlement": "off", "odds_watch": None,
                                                                "daily_report": "before the report hour"}
    assert fake_jobs == ["odds_watch/scheduled"]


def test_work_interrupted_by_a_crash_is_picked_up_by_the_next_run(db, fake_jobs):
    now = utcnow()
    db.insert("jobs", dict(id="dead1", kind="settlement", trigger="scheduled", status="running", attempt=1, max_attempts=3,
                           created_at=now, started_at=now, heartbeat_at=now, timeout_s=60, log=""))
    out = cycle.run(order=("settlement",))
    assert db.one("SELECT status, attempt FROM jobs WHERE id='dead1'") == {"status": "done", "attempt": 2}
    assert out["result"] == "finished" and fake_jobs[0] == "settlement/scheduled"


def test_one_failing_task_does_not_stop_the_others(db, monkeypatch, fake_jobs):
    good = au.job_fn

    def job_fn(key, trigger, day=None):
        def bad(log):
            raise ValueError("broken provider")
        return bad if key == "settlement" else good(key, trigger, day)
    monkeypatch.setattr(au, "job_fn", job_fn)
    out = cycle.run(order=ONLY)
    assert [t["status"] for t in out["tasks"]] == ["failed", "done", "done"]
    a = db.one("SELECT level, title, message FROM alerts WHERE kind='job'")
    assert a["level"] == "warning" and "settlement" in a["title"] and "broken provider" in a["message"]
    assert [t["title"] for t in out["toasts"]] == ["Scheduled task failed: settlement"]
    assert cycle.run(order=())["toasts"] == []            # shown once


def test_the_packaged_entry_point_runs_without_a_web_server(tmp_path):
    e = {**os.environ, "ABA_DATA_DIR": "", "ABA_DB_PATH": ""}
    Database(tmp_path / "analyst.sqlite3").set_settings({"automation.paused": True})
    r = subprocess.run([sys.executable, "aba_backend.py", "--background-cycle", "--data-dir", str(tmp_path), "--no-stdin-watch"],
                       cwd=BACKEND, env=e, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    line = json.loads(next(x for x in r.stdout.splitlines() if x.startswith("ABA_BACKGROUND ")).split(" ", 1)[1])
    assert line["result"] == "automation paused"
    r = subprocess.run([sys.executable, "aba_backend.py", "--data-dir", str(tmp_path)], cwd=BACKEND, env=e, capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and "--port is required" in r.stderr


def test_the_packaged_entry_point_works_while_the_shell_holds_its_input(tmp_path):
    """The way the shell starts it: stdin is a pipe that stays open. On Windows a waiting read on that pipe blocked the
    import of compiled packages, so this runs every task for real (no downloads)."""
    Database(tmp_path / "analyst.sqlite3").set_settings({"automation.fixtures_hours": 0, "automation.report_hour": 0})
    e = {**os.environ, "ABA_DATA_DIR": "", "ABA_DB_PATH": ""}
    cmd = [sys.executable, "aba_backend.py", "--background-cycle", "--data-dir", str(tmp_path)]
    p = subprocess.Popen(cmd, cwd=BACKEND, env=e, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        line = next(x for x in p.stdout if x.startswith("ABA_BACKGROUND "))
        assert json.loads(line.split(" ", 1)[1])["result"] == "finished" and p.wait(20) == 0
    finally:
        p.kill()
        p.wait()
    runs = json.loads((tmp_path / "background-runs.json").read_text(encoding="utf-8"))
    assert {t["task"] for t in runs[0]["tasks"]} == set(cycle.ORDER)
    assert not [t for t in runs[0]["tasks"] if t["status"] in ("failed", "timeout")]


def test_the_engine_ends_when_the_shell_is_gone(tmp_path):
    code = ("from app.core.process import when_shell_ends, hard_exit\nimport time\n"
            "when_shell_ends(lambda: hard_exit(4))\nimport numpy, pandas, sklearn\nprint('loaded', flush=True)\ntime.sleep(60)")
    p = _child(tmp_path, code)
    try:
        assert p.stdout.readline().strip() == "loaded"
        p.stdin.close()
        assert p.wait(15) == 4
    finally:
        p.kill()
        p.wait()


# ------------------------------------------------------------------ Task Scheduler entry
NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


def test_the_entry_has_no_password_no_admin_rights_and_never_overlaps():
    x = wt.task_xml(r"C:\Users\Ana & Co\app.exe", r"C:\Users\Ana & Co\data", 30, r"PC\Ana & Co", datetime(2026, 12, 22, 9, 0))
    root = ET.fromstring(x.encode("utf-16"))

    def text(path):
        return root.find(path, NS).text
    assert text(".//t:LogonType") == "InteractiveToken" and text(".//t:RunLevel") == "LeastPrivilege"
    assert text(".//t:MultipleInstancesPolicy") == "IgnoreNew" and text(".//t:StartWhenAvailable") == "true"
    assert text(".//t:WakeToRun") == "false" and text(".//t:ExecutionTimeLimit") == "PT2H"
    assert text(".//t:Interval") == "PT30M" and text(".//t:Command") == r"C:\Users\Ana & Co\app.exe"
    assert text(".//t:Arguments") == r'--background-cycle --data-dir "C:\Users\Ana & Co\data"'
    with pytest.raises(ValueError):
        wt.task_xml('C:\\a".exe', "C:\\d", 30, "u", datetime(2026, 1, 1))


def test_the_entry_follows_the_setting(monkeypatch, tmp_path):
    exe = tmp_path / "app.exe"
    exe.write_text("x")
    store: dict = {}
    calls = []

    def schtasks(*a):
        calls.append(a[0])
        if a[0] == "/Query":
            return (0, store["xml"]) if "xml" in store else (1, "not found")
        if a[0] == "/Create":
            store["xml"] = Path(a[4]).read_bytes().decode("utf-16")
            return 0, ""
        store.pop("xml", None)
        return 0, ""
    monkeypatch.setattr(wt, "supported", lambda: (True, ""))
    monkeypatch.setattr(wt, "exe_path", lambda: exe)
    monkeypatch.setattr(wt, "_schtasks", schtasks)
    assert wt.sync(True, 30)["installed"] is True and calls.count("/Create") == 1
    wt.sync(True, 30)
    assert calls.count("/Create") == 1                    # nothing changed, nothing written
    wt.sync(True, 60)
    assert calls.count("/Create") == 2 and "PT60M" in store["xml"]
    assert wt.sync(False, 60)["installed"] is False and store == {}
    monkeypatch.setattr(wt, "_schtasks", lambda *a: (1, "Access is denied."))
    r = wt.sync(True, 30)
    assert r["installed"] is False and "Access is denied" in r["error"]


def test_background_runs_are_off_until_the_user_turns_them_on(db):
    s = get_db().get_settings()
    assert s["automation.background"] is False
    st = au.Automation(db, start=False).status()["background"]
    assert st["enabled"] is False and "computer is on" in st["limits"]
    if os.name != "nt":
        assert st["supported"] is False and "Windows" in st["reason"]
    with pytest.raises(Exception):
        validate_settings({"automation.background_minutes": 1}, s)


# ------------------------------------------------------------------ retries and notifications
def test_a_failed_download_is_tried_again():
    for k in ("fixtures", "data_refresh", "settlement"):
        assert jobs.policy_for(k).max_attempts == 3
    assert jobs.policy_for("admiralbet_feed").max_attempts == 1       # an attempt costs quota


def test_stale_prices_lost_feed_and_full_exposure_are_reported(db, monkeypatch):
    now = datetime.now(timezone.utc)
    e = db.insert("events", dict(sport="football", start_time=(now + timedelta(hours=20)).isoformat(), home="A", away="B",
                                 status="scheduled", source="test", source_event_id="1", created_at=utcnow()))
    db.insert("odds_snapshots", dict(event_id=e, source="test", market="1X2", selection="1", odds=2.0,
                                     captured_at=(now - timedelta(hours=30)).isoformat()))
    legs = [{"event_id": e, "event": "A - B", "start_time": (now + timedelta(hours=20)).isoformat(), "league": "E0", "market": "1X2",
             "selection": "1", "line": None}]
    db.insert("tickets", dict(created_at=utcnow(), category="balanced", legs_json=json.dumps(legs), total_odds=2.0, est_prob=.5,
                              est_ev=.02, risks_json=json.dumps({"stake_fraction": 0.10}), status="proposed"))
    from app.providers import admiralbet_feed
    monkeypatch.setattr(admiralbet_feed, "status", lambda *a, **k: {"state": "DEGRADED", "text": "x", "reason": "the last refresh failed: 500"})
    out = tasks.odds_watch_fn(lambda m: None)
    kinds = {r["kind"]: r for r in db.query("SELECT kind, level, title, message FROM alerts")}
    assert out["stale"] == 2 and kinds["feed"]["level"] == "critical" and "500" in kinds["feed"]["message"]
    assert "A - B" in kinds["odds_stale"]["message"] and "10.0%" in kinds["risk"]["message"]
    tasks.odds_watch_fn(lambda m: None)
    assert db.one("SELECT COUNT(*) n FROM alerts WHERE kind IN ('feed','odds_stale','risk')")["n"] == 3     # once a day


def test_an_analysis_without_tickets_is_reported_as_such(db, monkeypatch):
    from app.pipeline import daily
    monkeypatch.setattr(daily, "run_daily_analysis", lambda *a, **k: {"events_analysed": 7, "qualified_bets": 0, "agent_run_id": None})
    tasks.analysis_fn(72, "scheduled")(lambda m: None)
    a = db.one("SELECT level, title, message FROM alerts WHERE kind='analysis'")
    assert a["level"] == "info" and "no qualified tickets" in a["title"] and "7 match" in a["message"]
    monkeypatch.setattr(daily, "run_daily_analysis", lambda *a, **k: {"events_analysed": 0, "qualified_bets": 0, "agent_run_id": 2})
    tasks.analysis_fn(72, "scheduled")(lambda m: None)
    assert "could be checked for value" in db.one("SELECT message FROM alerts WHERE dedup_key='analysis:2'")["message"]


def test_every_default_setting_is_valid():
    validate_settings(dict(DEFAULT_SETTINGS), dict(DEFAULT_SETTINGS))


def test_a_key_in_an_error_reaches_neither_the_job_nor_the_notification(db):
    from app.core.logging_setup import _SECRET_VALUES, register_secret
    register_secret("simulated-key-123456")
    try:
        def fn(log):
            log("calling https://example.invalid/?k=simulated-key-123456")
            raise RuntimeError("no answer from https://example.invalid/?k=simulated-key-123456")
        j = jobs.RUNNER.wait(jobs.RUNNER.start("provider_health", fn, trigger="scheduled")["id"], 10)
        stored = db.one("SELECT error, log FROM jobs WHERE id=?", (j["id"],))
        a = db.one("SELECT message FROM alerts WHERE kind='job'")
        assert j["status"] == "failed" and "***" in stored["error"]
        assert "simulated-key" not in json.dumps([stored, a])
    finally:
        _SECRET_VALUES.discard("simulated-key-123456")


def test_a_download_waiting_for_its_next_attempt_is_continued_by_the_next_run(db, fake_jobs):
    now = utcnow()
    db.insert("jobs", dict(id="wait1", kind="fixtures", trigger="background", status="retry_wait", attempt=1, max_attempts=3,
                           created_at=now, started_at=now, next_retry_at=now, heartbeat_at=now, timeout_s=60, log=""))
    out = cycle.run(order=())
    assert out["result"] == "finished" and fake_jobs == ["fixtures/scheduled"]
    assert db.one("SELECT status, attempt FROM jobs WHERE id='wait1'") == {"status": "done", "attempt": 2}
