"""Persistent background jobs (audit phase 5, finding M7).

Every job is a row in `jobs`: kind, trigger, status, attempt, log, result, error, timestamps. The database itself
enforces one active job per kind and one job per idempotency key (partial unique indexes), so a second start of
the same kind returns the job that is already active, and a scheduled slot never runs twice.

Statuses: running -> done | skipped | failed | timeout | cancelled; running -> retry_wait -> running (next attempt);
running -> interrupted when the app closed during the job. At startup `recover` marks those and resumes the kinds
whose policy allows it (settlement, daily report): their work is idempotent, so a second attempt cannot settle a
bet twice or write a second report.

* Retry: only for errors that can pass (network, source temporarily unavailable), with exponential backoff, up to
  the kind's max attempts. A refused request (HTTP 401/403/429, robots.txt) or a logic error is not retried.
* Timeout: per kind. Python threads cannot be killed: the job is asked to stop (its next log line raises
  JobCancelled), its row is closed as `timeout`, and anything it returns later is discarded.
* Cancellation: the same mechanism; analysis runs are stopped through the orchestrator's own stop request.
* Logs: the last lines are stored with the job (and flushed at most once a second, with a heartbeat).

Nothing here places a bet: jobs end at prepared tickets and reports at most.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import traceback
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

import requests

from ..data_collection.http import SourceBlocked, SourceError
from ..db import get_db, utcnow

LOG_LINES = 300
FLUSH_EVERY_S = 1.0
CANCEL_GRACE_S = 30.0
MAX_BACKOFF_S = 3600.0
ACTIVE = ("running", "retry_wait")


class JobCancelled(Exception):
    """Raised inside a job (at its next log line) once it was cancelled or timed out."""


class RetryableError(Exception):
    """A job raises this to ask for another attempt (e.g. a download that can succeed later)."""


@dataclass(frozen=True)
class Policy:
    max_attempts: int = 1
    backoff_s: float = 60.0         # delay before the 2nd attempt; doubles each attempt, capped at MAX_BACKOFF_S
    timeout_s: float = 3600.0
    resume: bool = False            # run again after the app was closed during the job
    raise_on_cancel: bool = True    # False: the job stops through its own mechanism (analysis orchestrator)


POLICIES = {
    "analysis": Policy(1, 0, 1800, False, False),
    "settlement": Policy(3, 300, 900, True),
    "fixtures": Policy(3, 300, 300),
    "data_refresh": Policy(3, 600, 1800),
    "admiralbet_feed": Policy(1, 0, 900),            # every attempt costs quota: the next slot tries again
    "odds_watch": Policy(1, 0, 120),
    "provider_health": Policy(2, 600, 180),
    "daily_report": Policy(3, 300, 300, True),
    "research-studies": Policy(1, 0, 3600),
    "research": Policy(1, 0, 7200),
    "holdout": Policy(2, 1800, 3600),
}


def policy_for(kind: str) -> Policy:
    if kind in POLICIES:
        return POLICIES[kind]
    if kind.startswith("training-"):
        return Policy(3, 60, 7200)              # only a lost connection is tried again; files already downloaded are kept
    if kind.startswith("download-"):
        return Policy(3, 120, 1800)
    return Policy()


def is_retryable(e: BaseException) -> bool:
    if isinstance(e, RetryableError):
        return True
    if isinstance(e, SourceBlocked):
        return False
    return isinstance(e, (SourceError, requests.ConnectionError, requests.Timeout, ConnectionError, TimeoutError))


class JobLog:
    """The `log` callable passed to a job function. Also tells the job its attempt and whether it was cancelled."""

    def __init__(self, runner: "JobRunner", jid: str, kind: str, trigger: str, attempt: int, max_attempts: int,
                 cancel: threading.Event, raise_on_cancel: bool, lines: list[str] | None = None):
        self.runner, self.jid, self.kind, self.trigger = runner, jid, kind, trigger
        self.attempt, self.max_attempts = attempt, max_attempts
        self.cancel, self.raise_on_cancel = cancel, raise_on_cancel
        self.lines: list[str] = list(lines or [])
        self._last_flush = 0.0
        self._lock = threading.Lock()

    @property
    def is_last_attempt(self) -> bool:
        return self.attempt >= self.max_attempts

    @property
    def cancelled(self) -> bool:
        return self.cancel.is_set()

    def check(self) -> None:
        if self.cancel.is_set() and self.raise_on_cancel:
            raise JobCancelled("job cancelled")

    def __call__(self, msg: str) -> None:
        with self._lock:
            self.lines.append(f"{datetime.now(timezone.utc).strftime('%H:%M:%S')} {msg}")
            if len(self.lines) > LOG_LINES:
                del self.lines[: len(self.lines) - LOG_LINES]
            due = time.monotonic() - self._last_flush >= FLUSH_EVERY_S
        if due:
            self.flush()
        self.check()

    def flush(self) -> None:
        with self._lock:
            text = "\n".join(self.lines)
            self._last_flush = time.monotonic()
        get_db().execute("UPDATE jobs SET log=?, heartbeat_at=? WHERE id=?", (text, utcnow(), self.jid))


def _view(row: dict | None, full_log: bool = True) -> dict | None:
    if row is None:
        return None
    r = dict(row)
    r["result"] = json.loads(r.pop("result_json") or "null")
    lines = (r.pop("log") or "").split("\n") if row.get("log") else []
    r["log"] = lines if full_log else lines[-20:]
    if r["result"] is None and r.get("error"):
        r["result"] = {"error": r["error"]}
    r["cancel_requested"] = bool(r.get("cancel_requested"))
    return r


class JobRunner:
    def __init__(self):
        self._lock = threading.RLock()
        self._cancel: dict[str, threading.Event] = {}
        self._fn: dict[str, Callable] = {}               # job id -> function (for retries in this process)
        self._factories: dict[str, Callable] = {}        # kind -> (job row) -> function, for resume after restart
        self._cancel_hooks: dict[str, Callable] = {}     # kind -> called when a job of that kind is cancelled

    # ------------------------------------------------------------------ registration
    def register(self, kind: str, factory: Callable[[dict], Callable], cancel_hook: Callable | None = None) -> None:
        self._factories[kind] = factory
        if cancel_hook is not None:
            self._cancel_hooks[kind] = cancel_hook

    def set_cancel_hook(self, kind: str, hook: Callable) -> None:
        self._cancel_hooks[kind] = hook

    # ------------------------------------------------------------------ start
    def start(self, kind: str, fn: Callable[[JobLog], dict], *, trigger: str = "manual", key: str | None = None,
              timeout_s: float | None = None, policy: Policy | None = None) -> dict:
        db = get_db()
        pol = policy or policy_for(kind)
        timeout = float(timeout_s or pol.timeout_s)
        jid = uuid.uuid4().hex[:12]
        now = utcnow()
        row = dict(id=jid, kind=kind, trigger=trigger, status="running", attempt=1, max_attempts=pol.max_attempts,
                   idempotency_key=key, created_at=now, started_at=now, heartbeat_at=now, timeout_s=timeout, log="")
        with self._lock:
            for _ in range(2):
                try:
                    db.insert("jobs", row)
                    break
                except sqlite3.IntegrityError:
                    active = db.one("SELECT * FROM jobs WHERE kind=? AND status IN ('running','retry_wait')",
                                    (kind,))
                    if active:
                        return {**_view(active), "deduplicated": "a job of this kind is already active"}
                    ex = db.one("SELECT * FROM jobs WHERE idempotency_key=?", (key,)) if key else None
                    if not ex:
                        raise
                    if ex["status"] in ("done", "skipped"):
                        return {**_view(ex), "deduplicated": f"already ran for {key}"}
                    # the earlier job for this key ended without its result (failed, timed out, interrupted,
                    # cancelled): it keeps its record under a suffixed key and the work may be tried again
                    db.execute("UPDATE jobs SET idempotency_key=? WHERE id=? AND status NOT IN "
                               "('running','retry_wait','done','skipped')", (f"{key}#{ex['id']}", ex["id"]))
            else:
                raise RuntimeError(f"could not start a {kind} job")
            self._fn[jid] = fn
        self._launch(jid, kind, trigger, fn, 1, pol, timeout)
        return _view(db.one("SELECT * FROM jobs WHERE id=?", (jid,)))

    def _launch(self, jid: str, kind: str, trigger: str, fn: Callable, attempt: int, pol: Policy, timeout: float,
                lines: list[str] | None = None) -> None:
        cancel = threading.Event()
        with self._lock:
            self._cancel[jid] = cancel
        log = JobLog(self, jid, kind, trigger, attempt, pol.max_attempts, cancel, pol.raise_on_cancel, lines)
        if attempt > 1:
            log(f"attempt {attempt} of {pol.max_attempts}")
        box: dict = {}

        def target():
            try:
                box["result"] = fn(log)
            except BaseException as e:  # noqa: BLE001 - every failure is recorded on the job
                box["error"] = e
                box["tb"] = traceback.format_exc()[-2000:]

        th = threading.Thread(target=target, daemon=True, name=f"job-{kind}-{jid}")

        def watch():
            th.start()
            deadline = time.monotonic() + timeout
            while th.is_alive():
                left = deadline - time.monotonic()
                if left <= 0:
                    cancel.set()
                    self._hook(kind)
                    log.lines.append(f"timeout after {timeout:.0f}s: the job was asked to stop; its output is "
                                     "discarded")
                    self._close(jid, "timeout", log, error=f"exceeded the time limit of {timeout:.0f}s")
                    th.join(CANCEL_GRACE_S)
                    return
                if cancel.is_set():
                    th.join(CANCEL_GRACE_S)
                    break
                th.join(min(0.5, left))
            if cancel.is_set():
                self._close(jid, "cancelled", log, error=getattr(cancel, "reason", "cancelled by the user or the kill switch"))
                return
            if "error" in box:
                e = box["error"]
                if isinstance(e, JobCancelled):
                    self._close(jid, "cancelled", log, error="cancelled")
                elif is_retryable(e) and attempt < pol.max_attempts:
                    self._schedule_retry(jid, kind, trigger, fn, attempt, pol, timeout, log, e)
                else:
                    log.lines.append(f"ERROR: {type(e).__name__}: {e}")
                    if box.get("tb"):
                        log.lines.append(box["tb"])
                    self._close(jid, "failed", log, error=f"{type(e).__name__}: {e}"[:500])
                return
            res = box.get("result")
            if isinstance(res, dict) and res.get("error"):
                status = "failed"
            elif isinstance(res, dict) and isinstance(res.get("skipped"), str):   # {"skipped": reason}
                status = "skipped"
            else:
                status = "done"
            self._close(jid, status, log, result=res, error=(res or {}).get("error") if isinstance(res, dict) else None)

        threading.Thread(target=watch, daemon=True, name=f"job-watch-{jid}").start()

    def _close(self, jid: str, status: str, log: JobLog, result=None, error: str | None = None) -> bool:
        """Ends the job unless it was already ended (a late result after a timeout or a cancel is discarded)."""
        from ..core.logging_setup import redact
        from .training import to_jsonable
        error = redact(error) if error else error          # shown in the app and kept in the database: never a key
        with self._lock:
            n = get_db().execute(
                "UPDATE jobs SET status=?, finished_at=?, result_json=?, error=?, log=?, heartbeat_at=? "
                "WHERE id=? AND status='running'",
                (status, utcnow(), json.dumps(to_jsonable(result)) if result is not None else None, error,
                 redact("\n".join(log.lines)), utcnow(), jid)).rowcount
            if status != "retry_wait":
                self._cancel.pop(jid, None)
                self._fn.pop(jid, None)
        if n == 1 and status in ("failed", "timeout") and log.trigger != "manual":
            self._notify_failure(log.kind, status, error)
        return n == 1

    @staticmethod
    def _notify_failure(kind: str, status: str, error: str | None) -> None:
        """At most one message per kind and day; every failure stays in the job history."""
        from ..core import api_usage
        from ..notifications import notify
        name = kind.replace("_", " ")
        notify(get_db(), "job", "warning", f"Scheduled task {'timed out' if status == 'timeout' else 'failed'}: {name}",
               (error or "no reason recorded")[:400], dedup_key=f"job:{kind}:{api_usage.today()}", link="/automation")

    def _schedule_retry(self, jid, kind, trigger, fn, attempt, pol: Policy, timeout, log: JobLog, e) -> None:
        delay = min(MAX_BACKOFF_S, pol.backoff_s * (2 ** (attempt - 1)))
        when = datetime.now(timezone.utc) + timedelta(seconds=delay)
        from ..core.logging_setup import redact
        why = redact(f"{type(e).__name__}: {e}")
        log.lines.append(f"attempt {attempt} failed ({why}); retry in {delay:.0f}s")
        with self._lock:
            get_db().execute("UPDATE jobs SET status='retry_wait', next_retry_at=?, error=?, log=? "
                             "WHERE id=? AND status='running'",
                             (when.isoformat(), why[:500], redact("\n".join(log.lines)), jid))
        t = threading.Timer(delay, self._retry, args=(jid, fn, pol, timeout))
        t.daemon = True
        t.start()

    def _retry(self, jid: str, fn: Callable | None, pol: Policy, timeout: float) -> None:
        db = get_db()
        row = db.one("SELECT * FROM jobs WHERE id=?", (jid,))
        if not row or row["status"] != "retry_wait":
            return                                    # cancelled while waiting
        if db.get_settings().get("risk.system_stopped"):
            db.execute("UPDATE jobs SET status='cancelled', finished_at=?, error=? WHERE id=? AND "
                       "status='retry_wait'", (utcnow(), "system stopped (kill switch) before the retry", jid))
            return
        if fn is None:
            f = self._factories.get(row["kind"])
            fn = f(row) if f else None
        if fn is None:
            db.execute("UPDATE jobs SET status='failed', finished_at=?, error=? WHERE id=? AND status='retry_wait'",
                       (utcnow(), "cannot retry: no function registered for this kind after a restart", jid))
            return
        n = db.execute("UPDATE jobs SET status='running', attempt=attempt+1, started_at=?, heartbeat_at=?, "
                       "next_retry_at=NULL WHERE id=? AND status='retry_wait'", (utcnow(), utcnow(), jid)).rowcount
        if n != 1:
            return
        # Audit phase 7: the kill switch may have been written between the check above and this transition (the
        # UPDATE can wait on the write lock held by the very write that stops the system). SQLite serialises
        # writes, so a read after our UPDATE sees any stop committed before it; a stop committed later finds
        # the job 'running' and is handled by cancel_all. Either way no attempt starts after the stop.
        if db.get_settings().get("risk.system_stopped"):
            db.execute("UPDATE jobs SET status='cancelled', finished_at=?, error=? WHERE id=? AND status='running'",
                       (utcnow(), "system stopped (kill switch) before the retry", jid))
            return
        with self._lock:
            self._fn[jid] = fn
        lines = (row["log"] or "").split("\n") if row["log"] else []
        self._launch(jid, row["kind"], row["trigger"], fn, int(row["attempt"]) + 1, pol, timeout, lines)

    # ------------------------------------------------------------------ cancel
    def _hook(self, kind: str) -> None:
        h = self._cancel_hooks.get(kind)
        if h:
            try:
                h()
            except Exception:  # noqa: BLE001
                pass

    def cancel(self, jid: str, reason: str = "cancelled by the user") -> dict | None:
        db = get_db()
        row = db.one("SELECT * FROM jobs WHERE id=?", (jid,))
        if not row:
            return None
        if row["status"] == "retry_wait":
            db.execute("UPDATE jobs SET status='cancelled', finished_at=?, error=? WHERE id=? AND status='retry_wait'",
                       (utcnow(), reason, jid))
        elif row["status"] == "running":
            db.execute("UPDATE jobs SET cancel_requested=1 WHERE id=?", (jid,))
            with self._lock:
                ev = self._cancel.get(jid)
            self._hook(row["kind"])
            if ev is not None:
                ev.reason = reason
                ev.set()
            else:   # not running in this process (should not happen after recover): close it
                db.execute("UPDATE jobs SET status='cancelled', finished_at=?, error=? WHERE id=? AND "
                           "status='running'", (utcnow(), reason, jid))
        return self.get(jid)

    def cancel_all(self, reason: str) -> int:
        rows = get_db().query("SELECT id FROM jobs WHERE status IN ('running','retry_wait')")
        for r in rows:
            self.cancel(r["id"], reason)
        return len(rows)

    # ------------------------------------------------------------------ restart
    @staticmethod
    def interrupt_left_over(why: str) -> list[dict]:
        """Closes the jobs the database calls `running` although nobody works on them. Only for a moment when no job of
        this process can be running: at startup, and inside the lock of a restore. Returns them as they were."""
        db = get_db()
        rows = db.query("SELECT * FROM jobs WHERE status='running'")
        db.execute("UPDATE jobs SET status='interrupted', finished_at=?, error=? WHERE status='running'", (utcnow(), why))
        return rows

    def recover(self, left_over: list[dict] | None = None) -> dict:
        """At startup: jobs left `running` by a process that ended are `interrupted`; resumable kinds with
        attempts left run again (same row, next attempt). Jobs waiting for a retry are re-armed.
        After a restore: the same, for the jobs that were running when that backup was made (`left_over`, already closed)."""
        db = get_db()
        now = utcnow()
        rows = self.interrupt_left_over("the app was closed while the job was running") if left_over is None else left_over
        resumed = []
        for r in rows:
            pol = policy_for(r["kind"])
            factory = self._factories.get(r["kind"])
            if not (pol.resume and factory and int(r["attempt"]) < int(r["max_attempts"])):
                continue
            if db.get_settings().get("risk.system_stopped"):
                continue
            try:
                n = db.execute("UPDATE jobs SET status='running', attempt=attempt+1, trigger='resume', started_at=?, "
                               "heartbeat_at=?, finished_at=NULL, error=NULL WHERE id=? AND status='interrupted'",
                               (now, now, r["id"])).rowcount
            except sqlite3.IntegrityError:
                continue                            # another job of this kind is already active
            if n != 1:
                continue
            fn = factory(r)
            lines = ((r["log"] or "").split("\n") if r["log"] else []) + [
                f"{datetime.now(timezone.utc).strftime('%H:%M:%S')} resumed after the app restarted"]
            with self._lock:
                self._fn[r["id"]] = fn
            self._launch(r["id"], r["kind"], "resume", fn, int(r["attempt"]) + 1, pol,
                         float(r["timeout_s"] or pol.timeout_s), lines)
            resumed.append(r["id"])
        rearmed = 0
        for r in db.query("SELECT * FROM jobs WHERE status='retry_wait'"):
            pol = policy_for(r["kind"])
            due = datetime.fromisoformat(r["next_retry_at"]) if r["next_retry_at"] else datetime.now(timezone.utc)
            delay = max(1.0, (due - datetime.now(timezone.utc)).total_seconds())
            t = threading.Timer(delay, self._retry, args=(r["id"], None, pol, float(r["timeout_s"] or pol.timeout_s)))
            t.daemon = True
            t.start()
            rearmed += 1
        return {"interrupted": len(rows), "resumed": resumed, "retries_rearmed": rearmed}

    # ------------------------------------------------------------------ read
    def get(self, jid: str) -> dict | None:
        return _view(get_db().one("SELECT * FROM jobs WHERE id=?", (jid,)))

    def list(self, limit: int = 50, kind: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM jobs", []
        if kind:
            sql += " WHERE kind=?"
            args.append(kind)
        rows = get_db().query(sql + " ORDER BY created_at DESC, rowid DESC LIMIT ?", (*args, max(1, min(limit, 500))))
        return [_view(r, full_log=False) for r in rows]

    def wait(self, jid: str, timeout_s: float = 30.0) -> dict | None:
        """For tests and the CLI: waits until the job is no longer running."""
        end = time.monotonic() + timeout_s
        while time.monotonic() < end:
            j = self.get(jid)
            if j is None or j["status"] not in ACTIVE:
                return j
            time.sleep(0.05)
        return self.get(jid)

    def prune(self, keep_days: int = 30) -> int:
        cut = (datetime.now(timezone.utc) - timedelta(days=keep_days)).isoformat()
        return get_db().execute("DELETE FROM jobs WHERE created_at < ? AND status IN ('done','skipped','cancelled')",
                                (cut,)).rowcount


RUNNER = JobRunner()


# Compatibility with the earlier in-memory API (used by the endpoints).
def start_job(kind: str, fn: Callable, **kw) -> dict:
    return RUNNER.start(kind, fn, **kw)


def get_job(jid: str) -> dict | None:
    return RUNNER.get(jid)


def list_jobs(limit: int = 50, kind: str | None = None) -> list[dict]:
    return RUNNER.list(limit, kind)
