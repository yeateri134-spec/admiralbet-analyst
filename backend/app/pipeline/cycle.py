"""One background run: every scheduled task that is due, one after the other, without a window.

Windows Task Scheduler starts it (core/windows_task.py) while the app is closed. It uses the same checks, time slots and
job records as the open app: kill switch, pause, the daily cap on external calls, whether there is anything to do. A slot
that already ran, here or in the open app, does not run again. If the app is open, nothing happens here.

It cannot run while the computer is off, asleep or without a signed-in user; the next run after that does what is due."""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from ..core import instance_lock as lock
from ..core.process import hard_exit
from ..db import get_db

# results before settlement, settlement before the analysis, the analysis before the report, research last
ORDER = ("provider_health", "fixtures", "admiralbet_feed", "data_refresh", "settlement", "analysis", "odds_watch",
         "daily_report", "holdout", "research")
MAX_SECONDS = 110 * 60            # Task Scheduler ends the process after two hours
STOP_GRACE_S = 10.0
KEEP_RUNS = 30


def history_path() -> Path:
    return lock.folder() / "background-runs.json"


def history() -> list[dict]:
    try:
        rows = json.loads(history_path().read_text(encoding="utf-8"))
        return rows if isinstance(rows, list) else []
    except (OSError, ValueError):
        return []


def _remember(rec: dict) -> None:
    p = history_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps([rec, *history()][:KEEP_RUNS], indent=1, default=str), encoding="utf-8")
    for left in (2, 1, 0):
        try:
            os.replace(tmp, p)
            return
        except PermissionError:             # Windows: the app that is just opening may be reading the file
            if not left:
                raise
            time.sleep(0.2)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _due_now(key: str, s: dict) -> tuple[bool, str]:
    from .automation import _local_hour, enabled
    if not enabled(key, s):
        return False, "off"
    if key == "daily_report" and _local_hour(datetime.now(timezone.utc)) < int(s["automation.report_hour"]):
        return False, "before the report hour"
    return True, ""


def _wait(runner, jid: str, until: float) -> dict | None:
    """Ends when the job is no longer running (a job waiting for its next attempt counts: a later run takes it over)."""
    while True:
        j = runner.get(jid)
        if j is None or j["status"] != "running":
            return j
        if lock.stop_requested() or time.monotonic() > until:
            runner.cancel(jid, "the app was opened" if lock.stop_requested() else "the background run reached its time limit")
            end = time.monotonic() + STOP_GRACE_S
            while time.monotonic() < end and (runner.get(jid) or {}).get("status") == "running":
                time.sleep(0.1)
            return runner.get(jid)
        time.sleep(0.2)


def run(order: tuple = ORDER, max_seconds: float = MAX_SECONDS) -> dict:
    """Runs what is due. Returns {"started", "finished", "result", "tasks": [...], "toasts": [...]}."""
    rec = {"started": _now(), "finished": None, "result": "", "tasks": []}
    if not lock.acquire("background"):
        return {**rec, "finished": _now(), "result": "the app is open and does this itself", "toasts": []}
    from ..core.logging_setup import get_logger, setup_logging
    setup_logging()
    log = get_logger("background")
    toasts: list = []
    try:
        lock.clear_stop_request()
        from ..agents.orchestrator import mark_interrupted
        from ..notifications import take_for_desktop
        from . import automation as au
        from .jobs import RUNNER
        db = get_db()
        s = db.get_settings()
        if s["risk.system_stopped"] or s["automation.paused"]:
            rec["result"] = "system stopped (kill switch)" if s["risk.system_stopped"] else "automation paused"
            return {**rec, "toasts": toasts}
        until = time.monotonic() + max_seconds
        mark_interrupted(db)
        au.register_jobs()
        back = RUNNER.recover()
        log.info(f"background run started, jobs recovered: {back}")
        time.sleep(1.5 if back["resumed"] or back["retries_rearmed"] else 0)      # re-armed attempts start after a second
        for key in order:
            if lock.stop_requested():
                break
            s = db.get_settings()
            ok, why = _due_now(key, s)
            if ok:
                active = db.one("SELECT id FROM jobs WHERE kind=? AND status='running'", (key,))
                if active:                                  # an earlier attempt that was resumed above
                    _wait(RUNNER, active["id"], until)
                ok, why = au.gate(key, db, s, scheduled=True)
            if not ok:
                rec["tasks"].append({"task": key, "status": "not started", "note": why})
                continue
            job = RUNNER.start(key, au.job_fn(key, "scheduled"), trigger="background", key=au.slot_key(key, s),
                               timeout_s=au.Automation._timeout(key, s))
            if job.get("deduplicated"):
                rec["tasks"].append({"task": key, "status": "not started", "note": job["deduplicated"]})
                continue
            j = _wait(RUNNER, job["id"], until) or {}
            note = j.get("error") or (j.get("result") or {}).get("skipped")
            rec["tasks"].append({"task": key, "status": j.get("status"), "job_id": job["id"],
                                 "note": note if isinstance(note, str) else None})
            log.info(f"background {key}: {j.get('status')} {note if isinstance(note, str) else ''}")
        for j in db.query("SELECT id FROM jobs WHERE status='running'"):      # a second attempt that started meanwhile
            _wait(RUNNER, j["id"], until)
        rec["result"] = "stopped: the app was opened" if lock.stop_requested() else "finished"
        toasts = take_for_desktop(db, db.get_settings())
    except Exception as e:  # noqa: BLE001 - the next run starts fresh; the reason must stay visible
        rec["result"] = f"failed: {type(e).__name__}: {e}"[:400]
        log.error(rec["result"])
    finally:
        rec["finished"] = _now()
        try:
            _remember(rec)
        finally:
            lock.release()
    return {**rec, "toasts": toasts}


def main() -> int:
    """Entry point of `aba-backend --background-cycle`. The shell shows the lines that start with ABA_TOAST."""
    def watch() -> None:                 # a job that does not react to a cancel must not keep the app waiting
        while not lock.stop_requested():
            time.sleep(0.5)
        time.sleep(STOP_GRACE_S + 5)
        hard_exit(3)

    threading.Thread(target=watch, daemon=True).start()
    out = run()
    for t in out["toasts"]:
        print("ABA_TOAST " + json.dumps({"title": t["title"], "body": t["message"]}), flush=True)
    print("ABA_BACKGROUND " + json.dumps({k: out[k] for k in ("started", "finished", "result")}), flush=True)
    return 1 if out["result"].startswith("failed") else 0
