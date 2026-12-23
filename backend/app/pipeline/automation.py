"""Scheduler of the automation (audit phase 5).

Each scheduled task is checked before it starts, in this order: the kill switch, the pause switch, the daily cap
on external calls (with the most calls the job could make), and whether there is anything to do. A task that does
not pass is not started (the reason is shown on the Automation page). A task that passes starts a persistent job
with an idempotency key for its time slot, so a slot never runs twice, also across a restart.

Automation ends with prepared tickets and reports. The user reviews and places any bet on the official site.
"""
from __future__ import annotations

import json
import math
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from ..config import MIN_AUTOMATION_MINUTES, MIN_ODDS_WATCH_MINUTES
from ..core import api_usage, windows_task
from ..db import Database, get_db
from ..risk_management.risk import LOCAL_TZ_NAME, local_date
from . import tasks
from .jobs import RUNNER


@dataclass(frozen=True)
class Task:
    key: str
    title: str
    what: str
    network: str
    first_delay_s: float          # first run after start-up (interval tasks)


TASKS = {
    "fixtures": Task("fixtures", "Match discovery",
                     "Finds the coming football round and stores other bookmakers' prices as a reference.",
                     "football-data.co.uk (one public file)", 15),
    "admiralbet_feed": Task("admiralbet_feed", "AdmiralBet prices",
                            "Refreshes AdmiralBet prices of the chosen leagues and reads the last price before kick-off "
                            "of matches with an open paper bet. Runs only after the contract test passed.",
                            "OddsPapi (your key, within the monthly quota)", 45),
    "data_refresh": Task("data_refresh", "Results and statistics",
                         "Keeps the results the football model learns from up to date.",
                         "football-data.co.uk (missing seasons once, then the current season)", 90),
    "analysis": Task("analysis", "Analysis",
                     "Upcoming matches, model inference, value detection, final decision, tickets and paper bets. "
                     "Runs when prices, matches or data changed. Ends at prepared tickets.",
                     "only enabled providers (reference odds, injuries), within the per-run cap", 240),
    "settlement": Task("settlement", "Results and settlement",
                       "Downloads results when a finished match is waiting, then settles predictions, tickets and "
                       "paper bets and measures CLV.", "football-data.co.uk (current-season files, at most every 6 h)",
                       120),
    "odds_watch": Task("odds_watch", "Odds and event monitoring",
                       "Matches that need fresh prices before kick-off (closing capture), value that disappeared, "
                       "significant price moves, the daily loss limit.", "none (local data only)", 60),
    "provider_health": Task("provider_health", "Provider checks",
                            "One request per enabled provider with a key; local freshness of the result files.",
                            "one request per configured provider", 300),
    "research": Task("research", "Research Lab",
                     "Drift check of the active model, repeat of the market study on new matches, a candidate model for "
                     "comparison. Stores every result; never activates a model.", "none (local data only)", 1800),
    "holdout": Task("holdout", "Locked test on future matches",
                    "Collects finished matches of the 22 locked leagues once a week. On a checkpoint day it evaluates the locked models "
                    "once and stores the result. Before that it shows only the number of matches.",
                    "football-data.co.uk (22 season files a week; older seasons once, before the first checkpoint)", 2400),
    "daily_report": Task("daily_report", "Daily report",
                         "One report per day: analysis, TRACKED, PAPER and REAL kept separate, jobs, external calls.",
                         "none", 90),
}


FEED_CHECK_S = 20 * 60          # how often the feed task looks whether a refresh or a closing price is due
DATA_REFRESH_S = 24 * 3600
HOLDOUT_CHECK_S = 12 * 3600
RESEARCH_CHECK_S = 6 * 3600     # how often the Research Lab looks whether an experiment is due


def interval_s(key: str, s: dict) -> float | None:
    """Seconds between runs, None when the task is off (or a daily task)."""
    if key == "fixtures":
        h = int(s["automation.fixtures_hours"])
        return h * 3600 if h > 0 else None
    if key == "admiralbet_feed":
        return FEED_CHECK_S if int(s["automation.feed_hours"]) > 0 else None
    if key == "data_refresh":
        return DATA_REFRESH_S if int(s["automation.fixtures_hours"]) > 0 else None
    if key == "analysis":
        m = int(s["automation.refresh_minutes"])
        return max(MIN_AUTOMATION_MINUTES, m) * 60 if m > 0 else None
    if key == "settlement":
        h = int(s["automation.settlement_hours"])
        return h * 3600 if h > 0 else None
    if key == "odds_watch":
        m = int(s["automation.odds_watch_minutes"])
        return max(MIN_ODDS_WATCH_MINUTES, m) * 60 if m > 0 else None
    if key == "research":
        return RESEARCH_CHECK_S if int(s["automation.research_days"]) or int(s["automation.candidate_days"]) else None
    if key == "holdout":
        return HOLDOUT_CHECK_S if s["automation.holdout"] else None
    if key == "provider_health":
        h = int(s["automation.health_hours"])
        return h * 3600 if h > 0 else None
    return None


def enabled(key: str, s: dict) -> bool:
    if key == "daily_report":
        return bool(s["automation.daily_report"])
    return interval_s(key, s) is not None


def schedule_text(key: str, s: dict) -> str:
    if key == "daily_report":
        return f"daily at {int(s['automation.report_hour']):02d}:05 ({LOCAL_TZ_NAME})" if enabled(key, s) else "off"
    iv = interval_s(key, s)
    if iv is None:
        return "off"
    if key == "admiralbet_feed":
        return f"every {int(s['automation.feed_hours'])} h, plus closing prices"
    if key == "holdout":
        return "once a week"
    if key == "research":
        r, c = int(s["automation.research_days"]), int(s["automation.candidate_days"])
        return ", ".join(([f"every {r} days with new matches"] if r else []) + ([f"candidate model every {c} days"] if c else []))
    return f"every {iv / 3600:g} h" if iv >= 3600 else f"every {iv / 60:g} min"


def needed_calls(key: str, db: Database, s: dict) -> int:
    if key == "analysis":
        return tasks.analysis_external_calls(s)
    if key == "settlement":
        return len(s["sources.football_leagues"]) if tasks.settlement_due(db)["football_events"] else 0
    if key == "fixtures":
        return 1
    if key == "admiralbet_feed":
        from ..providers import admiralbet_feed
        return admiralbet_feed.refresh_cost(db, s) if admiralbet_feed.usable(db, s)[0] else 0
    if key == "holdout":
        from ..research.holdout import job
        return job.needed_calls(db)
    if key == "provider_health":
        from ..providers import registry
        return sum(1 for k in registry.CHECKABLE if registry.configured_and_enabled(db, k))
    return 0


def has_work(key: str, db: Database, s: dict) -> tuple[bool, str]:
    if key == "analysis":
        n, priced = tasks.upcoming_events_n(db), tasks.upcoming_priced_events(db)
        if not n:
            return False, "no upcoming match in the next 72 h"
        last = db.one("SELECT result_json FROM jobs WHERE kind='analysis' AND status='done' ORDER BY finished_at DESC "
                      "LIMIT 1")
        prev = (json.loads(last["result_json"] or "{}") if last else {}).get("input_state")
        if prev and prev == tasks.input_state(db):
            return False, "nothing changed since the last analysis (prices, matches, results, model)"
        return True, f"{n} upcoming match(es), {priced} with AdmiralBet prices"
    if key == "admiralbet_feed":
        from ..providers import admiralbet_feed
        purpose, why = admiralbet_feed.due(db, s)
        return purpose is not None, why
    if key == "settlement":
        d = tasks.settlement_due(db)
        if d["events"] or d["open_paper_bets"]:
            return True, f"{d['events']} finished match(es) waiting for a result"
        return False, "nothing to settle"
    if key == "research":
        from ..research import lab
        exp, why = lab.due(db, s)
        return exp is not None, f"{lab.EXPERIMENTS[exp].title}: {why}" if exp else why
    if key == "holdout":
        from ..research.holdout import job
        return job.due(db)
    if key == "daily_report":
        from ..learning.daily_report import get
        day = api_usage.today()
        missing = get(db, day) is None
        return missing, "report not made yet" if missing else f"report for {day} exists"
    return True, "local check"


def job_fn(key: str, trigger: str, day: str | None = None) -> Callable:
    if key == "analysis":
        return tasks.analysis_fn(72, trigger)
    if key == "fixtures":
        return tasks.fixtures_fn
    if key == "admiralbet_feed":
        return tasks.feed_fn(None if trigger == "scheduled" else "manual")
    if key == "data_refresh":
        return tasks.data_refresh_fn
    if key == "settlement":
        return tasks.settlement_fn
    if key == "odds_watch":
        return tasks.odds_watch_fn
    if key == "provider_health":
        return tasks.provider_health_fn
    if key == "research":
        return tasks.research_fn(trigger)
    if key == "holdout":
        return tasks.holdout_fn
    if key == "daily_report":
        return tasks.daily_report_fn(day)
    raise KeyError(key)


def slot_key(key: str, s: dict, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    if key == "daily_report":
        return f"daily_report:{local_date(now).isoformat()}"
    iv = interval_s(key, s) or 3600
    return f"{key}:{int(now.timestamp() // iv)}x{int(iv)}"


def gate(key: str, db: Database, s: dict, scheduled: bool = True) -> tuple[bool, str]:
    if s.get("risk.system_stopped"):
        return False, "system stopped (kill switch)"
    if not scheduled:
        return True, "started by the user"
    if s.get("automation.paused"):
        return False, "automation paused"
    ok, why = api_usage.allows(db, s, needed_calls(key, db, s))
    if not ok:
        return False, why
    return has_work(key, db, s)


def register_jobs() -> None:
    """Lets the runner resume or retry these kinds after a restart (the function is rebuilt from the job row)."""
    for k in TASKS:
        def factory(row, k=k):
            day = None
            if k == "daily_report" and row.get("idempotency_key", "") and ":" in row["idempotency_key"]:
                day = row["idempotency_key"].split(":", 1)[1]
            return job_fn(k, "manual" if row.get("trigger") == "manual" else "scheduled", day)
        RUNNER.register(k, factory)
    RUNNER.set_cancel_hook("analysis", tasks.stop_active_analysis)


CURRENT: "Automation | None" = None     # the running scheduler (set by the API at start-up)


class Automation:
    def __init__(self, db: Database | None = None, start: bool = True):
        self.scheduler = BackgroundScheduler(timezone="UTC")
        self.last: dict[str, dict] = {}
        self._lock = threading.Lock()
        if start:
            self.scheduler.start()
            self.reconfigure()

    # ------------------------------------------------------------------ scheduling
    def reconfigure(self) -> dict:
        s = get_db().get_settings()
        with self._lock:
            for j in self.scheduler.get_jobs():
                j.remove()
            now = datetime.now(timezone.utc)
            for key, t in TASKS.items():
                if not enabled(key, s):
                    continue
                if key == "daily_report":
                    trig = CronTrigger(hour=int(s["automation.report_hour"]), minute=5, timezone=LOCAL_TZ_NAME)
                    self.scheduler.add_job(self.tick, trig, args=[key], id=key, coalesce=True, max_instances=1,
                                           misfire_grace_time=3600)
                    if _local_hour(now) >= int(s["automation.report_hour"]):     # catch up after a late start
                        self.scheduler.add_job(self.tick, "date", args=[key], id=f"{key}-catchup",
                                               run_date=now + timedelta(seconds=t.first_delay_s))
                    continue
                iv = interval_s(key, s)
                first = now + timedelta(seconds=iv if math.isinf(t.first_delay_s) else t.first_delay_s)
                self.scheduler.add_job(self.tick, "interval", seconds=iv, args=[key], id=key, next_run_time=first,
                                       coalesce=True, max_instances=1, misfire_grace_time=int(iv))
            windows_task.sync(bool(s["automation.background"]), int(s["automation.background_minutes"]))
        return self.status()

    def tick(self, key: str) -> dict:
        db = get_db()
        s = db.get_settings()
        ok, why = gate(key, db, s, scheduled=True)
        at = datetime.now(timezone.utc).isoformat()
        if not ok:
            rec = {"at": at, "decision": "not started", "reason": why}
        else:
            job = RUNNER.start(key, job_fn(key, "scheduled"), trigger="scheduled", key=slot_key(key, s),
                               timeout_s=self._timeout(key, s))
            rec = {"at": at, "decision": "deduplicated" if job.get("deduplicated") else "started",
                   "reason": job.get("deduplicated") or why, "job_id": job["id"]}
        self.last[key] = rec
        return rec

    def run_now(self, key: str) -> dict:
        if key not in TASKS:
            raise KeyError(key)
        db = get_db()
        s = db.get_settings()
        ok, why = gate(key, db, s, scheduled=False)
        if not ok:
            return {"started": False, "reason": why}
        day = api_usage.today() if key == "daily_report" else None
        job = RUNNER.start(key, job_fn(key, "manual", day), trigger="manual",
                           key=f"daily_report:{day}" if key == "daily_report" else None,
                           timeout_s=self._timeout(key, s))
        return {"started": not job.get("deduplicated"), "job": job, "reason": job.get("deduplicated") or why}

    @staticmethod
    def _timeout(key: str, s: dict) -> float | None:
        if key == "analysis":
            return float(s["agents.max_run_seconds"]) + 120
        return None

    # ------------------------------------------------------------------ status
    def status(self) -> dict:
        db = get_db()
        s = db.get_settings()
        sched = {j.id: j.next_run_time for j in self.scheduler.get_jobs()} if self.scheduler.running else {}
        out = []
        for key, t in TASKS.items():
            last_job = db.one("SELECT id, status, trigger, started_at, finished_at, error FROM jobs WHERE kind=? "
                              "ORDER BY created_at DESC, rowid DESC LIMIT 1", (key,))
            last_ok = db.one("SELECT finished_at FROM jobs WHERE kind=? AND status IN ('done','skipped') "
                             "ORDER BY finished_at DESC LIMIT 1", (key,))
            fails = db.one("SELECT COUNT(*) n FROM jobs WHERE kind=? AND status IN ('failed','timeout','interrupted') "
                           "AND created_at >= ?", (key, (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()))
            nxt = [v for k, v in sched.items() if k in (key, f"{key}-catchup") and v is not None]
            out.append({"key": key, "title": t.title, "what": t.what, "network": t.network,
                        "enabled": enabled(key, s), "schedule": schedule_text(key, s),
                        "next_run": min(nxt).isoformat() if nxt else None,
                        "last_check": self.last.get(key), "last_job": last_job,
                        "last_success_at": last_ok["finished_at"] if last_ok else None,
                        "failures_24h": fails["n"]})
        state = "stopped" if s["risk.system_stopped"] else "paused" if s["automation.paused"] else "active"
        return {"state": state, "paused": bool(s["automation.paused"]), "system_stopped": bool(s["risk.system_stopped"]),
                "tasks": out, "api_usage": api_usage.summary(db, s),
                "background": windows_task.status(s),
                "running": [j for j in RUNNER.list(20) if j["status"] in ("running", "retry_wait")],
                "note": "Automation ends with prepared tickets and reports. It never places a bet: you review and "
                        "place any bet yourself on the official site."}

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)


def _local_hour(now: datetime) -> int:
    try:
        from zoneinfo import ZoneInfo
        return now.astimezone(ZoneInfo(LOCAL_TZ_NAME)).hour
    except Exception:  # noqa: BLE001
        return (now + timedelta(hours=1)).hour


def wait_all(timeout_s: float = 30.0) -> None:
    """For tests: waits until no job is active."""
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if not get_db().one("SELECT 1 FROM jobs WHERE status IN ('running','retry_wait')"):
            return
        time.sleep(0.05)
