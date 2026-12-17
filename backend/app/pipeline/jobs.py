"""Tiny background job runner (one job per kind at a time) + periodic scheduler."""
from __future__ import annotations

import threading
import traceback
import uuid
from datetime import datetime, timezone
from typing import Callable

from apscheduler.schedulers.background import BackgroundScheduler

from ..db import Database

_jobs: dict[str, dict] = {}
_running_kind: dict[str, str] = {}
_lock = threading.Lock()


def start_job(kind: str, fn: Callable[[Callable[[str], None]], dict]) -> dict:
    with _lock:
        if kind in _running_kind:
            return _jobs[_running_kind[kind]]
        jid = uuid.uuid4().hex[:12]
        job = {"id": jid, "kind": kind, "status": "running", "log": [], "result": None,
               "started_at": datetime.now(timezone.utc).isoformat(), "finished_at": None}
        _jobs[jid] = job
        _running_kind[kind] = jid

    def log(msg: str) -> None:
        job["log"].append(f"{datetime.now(timezone.utc).strftime('%H:%M:%S')} {msg}")

    def run():
        try:
            job["result"] = fn(log)
            job["status"] = "failed" if isinstance(job["result"], dict) and job["result"].get("error") else "done"
        except Exception as e:  # noqa: BLE001
            job["status"] = "failed"
            job["result"] = {"error": str(e)}
            log("ERROR: " + str(e))
            log(traceback.format_exc()[-2000:])
        finally:
            job["finished_at"] = datetime.now(timezone.utc).isoformat()
            with _lock:
                _running_kind.pop(kind, None)

    threading.Thread(target=run, daemon=True).start()
    return job


def get_job(jid: str) -> dict | None:
    return _jobs.get(jid)


def list_jobs() -> list[dict]:
    return sorted(_jobs.values(), key=lambda j: j["started_at"], reverse=True)[:30]


class Automation:
    """Periodic refresh (within allowed source access) + periodic settlement."""

    def __init__(self, db: Database, refresh_fn: Callable, settle_fn: Callable):
        self.db = db
        self.scheduler = BackgroundScheduler(timezone="UTC")
        self.refresh_fn = refresh_fn
        self.settle_fn = settle_fn
        self.scheduler.start()
        self.reconfigure()

    def reconfigure(self) -> dict:
        s = self.db.get_settings()
        minutes = int(s["automation.refresh_minutes"])
        for j in self.scheduler.get_jobs():
            j.remove()
        if minutes > 0 and not s["risk.system_stopped"]:
            # never more often than every 15 minutes: polite to sources, odds don't need more for pre-match
            minutes = max(15, minutes)
            self.scheduler.add_job(lambda: start_job("analysis", self.refresh_fn), "interval", minutes=minutes,
                                   id="refresh")
            self.scheduler.add_job(lambda: start_job("settlement", self.settle_fn), "interval", hours=6, id="settle")
        return self.status()

    def status(self) -> dict:
        return {"jobs": [{"id": j.id, "next_run": j.next_run_time.isoformat() if j.next_run_time else None}
                         for j in self.scheduler.get_jobs()]}

    def shutdown(self) -> None:
        self.scheduler.shutdown(wait=False)
